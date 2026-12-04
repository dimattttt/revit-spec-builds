"""Shared pagination, wrapping and print coordinates for Excel and PDF."""

from __future__ import annotations

import math
import re
from pathlib import Path

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont


SPEC_COLUMNS = [20, 40, 170, 230, 265, 310, 330, 350, 375, 415]
ROOM_COLUMNS = [20, 35, 50, 70, 270, 290, 415]
FONT = "SpecArialNarrow"
BOLD = "SpecArialNarrowBold"
FONT_SIZE = 9
LINE_HEIGHT = 4.0
HEADER_BOTTOM = 25


def register_fonts():
    if FONT in pdfmetrics.getRegisteredFontNames():
        return
    roots = [Path(__file__).resolve().parent / 'assets/fonts']
    names = [('RobotoCondensed-Regular.ttf', 'RobotoCondensed-Bold.ttf')]
    for root, pair in zip(roots, names):
        if (root / pair[0]).exists() and (root / pair[1]).exists():
            pdfmetrics.registerFont(TTFont(FONT, str(root / pair[0])))
            pdfmetrics.registerFont(TTFont(BOLD, str(root / pair[1])))
            return
    raise ValueError('Не удалось загрузить шрифт документа. Обновите страницу и повторите.')


def wrap_text(text, width_mm, bold=False, size=FONT_SIZE):
    register_fonts()
    width = max(1, width_mm * 72 / 25.4)
    font = BOLD if bold else FONT
    result = []
    for paragraph in str(text).split('\n'):
        if not paragraph:
            result.append('')
            continue
        line = ''
        for word in paragraph.split():
            candidate = (line + ' ' + word).strip()
            if pdfmetrics.stringWidth(candidate, font, size) <= width:
                line = candidate
                continue
            if line:
                result.append(line)
                line = ''
            # Long catalogue identifiers must remain visible, including unspaced text.
            for char in word:
                if line and pdfmetrics.stringWidth(line + char, font, size) > width:
                    result.append(line)
                    line = ''
                line += char
        result.append(line)
    return result or ['']


def prepare_pages(sections):
    register_fonts()
    pages = []
    for section in sections:
        if not section['rows']:
            continue
        columns = ROOM_COLUMNS if section['kind'] == 'rooms' else SPEC_COLUMNS
        page = None
        for row_index, row in enumerate(section['rows']):
            texts = row['cells']
            if row.get('section') or row.get('span'):
                label = ' '.join(t for t in texts if t)
                lines = [wrap_text(label, columns[-1] - columns[0] - 3, row.get('section', False))]
            else:
                lines = [wrap_text(t, columns[i + 1] - columns[i] - 2) for i, t in enumerate(texts)]
            offset = 0
            total = max(len(c) for c in lines)
            while offset < total:
                if page is None:
                    first = not pages
                    page = {'kind': section['kind'], 'headers': section['headers'], 'columns': columns,
                            'rows': [], 'number': len(pages) + 1, 'bodyEnd': 249 if first else 274}
                    pages.append(page)
                    y = HEADER_BOTTOM
                capacity = math.floor((page['bodyEnd'] - y - 2) / LINE_HEIGHT)
                remaining = total - offset
                if row.get('section') and page['rows'] and row_index + 1 < len(section['rows']):
                    following = section['rows'][row_index + 1]
                    next_lines = max(len(wrap_text(value, columns[i + 1] - columns[i] - 2))
                                     for i, value in enumerate(following['cells']))
                    needed = max(7, math.ceil(remaining * LINE_HEIGHT + 2)) + max(7, math.ceil(next_lines * LINE_HEIGHT + 2))
                    if needed <= page['bodyEnd'] - HEADER_BOTTOM and y + needed > page['bodyEnd']:
                        page = None
                        continue
                # A normal row is kept intact. Very long rows continue on a new sheet.
                full_capacity = math.floor((page['bodyEnd'] - HEADER_BOTTOM - 2) / LINE_HEIGHT)
                if capacity < min(remaining, full_capacity):
                    page = None
                    continue
                take = min(remaining, capacity)
                height = max(7, math.ceil(take * LINE_HEIGHT + 2))
                if y + height > page['bodyEnd']:
                    page = None
                    continue
                chunk = ['\n'.join(c[offset:offset + take]) for c in lines]
                values = ([label] if row.get('section') or row.get('span') else texts) if offset == 0 and take == total else chunk
                page['rows'].append({'cells': chunk, 'section': row.get('section', False), 'span': row.get('span', False),
                                     'values': values,
                                     'top': y, 'bottom': y + height, 'source': row.get('source', ''),
                                     'sourcePage': row.get('page', 0)})
                y += height
                offset += take
                if offset < total:
                    page = None
        # A new kind of table starts with its own header and column widths.
    if not pages:
        raise ValueError('Нет строк для сохранения. Загрузите PDF или добавьте строки в таблицу.')
    return pages


def validate_project(data):
    if not isinstance(data, dict) or not isinstance(data.get('sections'), list):
        raise ValueError('Неверный формат проекта.')
    if len(data['sections']) > 200:
        raise ValueError('Слишком много таблиц в одном проекте.')
    sections = []
    count = 0
    for section in data['sections']:
        kind = section.get('kind')
        if kind not in ('spec', 'rooms'):
            raise ValueError('Неизвестный тип таблицы.')
        expected = 9 if kind == 'spec' else 6
        rows = []
        for row in section.get('rows', []):
            cells = row.get('cells', [])
            if len(cells) != expected or any(not isinstance(c, str) or len(c) > 32000 for c in cells):
                raise ValueError('Неверное число столбцов или слишком длинный текст в ячейке.')
            rows.append({'cells': cells, 'section': bool(row.get('section')), 'span': bool(row.get('span')),
                         'source': str(row.get('source', ''))[:255], 'page': row.get('page', 0)})
            count += 1
        from parser import SPEC_HEADERS, ROOM_HEADERS
        sections.append({'kind': kind, 'headers': SPEC_HEADERS if kind == 'spec' else ROOM_HEADERS, 'rows': rows})
    if count > 20000:
        raise ValueError('В одном проекте поддерживается до 20 000 строк.')
    return sections, normalize_settings(data.get('settings', {}))


SIGN_ROWS = 5
DEFAULT_ROLES = ['Разработал', 'Проверил', '', 'Норм. контр.', 'ГИП']
LEGACY_NAMES = {'author': 'name1', 'checker': 'name2', 'norm': 'name4', 'gip': 'name5', 'date': 'sdate1'}
CHANGE_FIELDS = ['izm', 'kol', 'list', 'doc', 'podp', 'date']
LONG_KEYS = ('object', 'title', 'organization')
TEXT_KEYS = (['code', 'object', 'title', 'stage', 'organization', 'inv', 'invSign', 'vzam', 'contSheets']
             + [f'{kind}{i}' for i in range(1, SIGN_ROWS + 1) for kind in ('role', 'name', 'sdate')]
             + [f'{prefix}{row}_{field}' for prefix in ('c', 'k') for row in (1, 2) for field in CHANGE_FIELDS])
DEFAULT_TITLE = 'Спецификация оборудования, изделий и материалов'


def normalize_settings(raw):
    """Validate the title-block data. Projects of the first version are converted."""
    if not isinstance(raw, dict):
        raw = {}
    raw = dict(raw)
    for old, new in LEGACY_NAMES.items():
        if new not in raw and old in raw:
            raw[new] = raw[old]
    settings = {}
    for key in TEXT_KEYS:
        value = raw.get(key, '')
        if value is None:
            value = ''
        if not isinstance(value, (str, int, float)):
            raise ValueError('Неверное значение в настройках штампа.')
        value = str(value)
        if len(value) > (500 if key in LONG_KEYS else 250):
            raise ValueError('Слишком длинное значение в настройках штампа.')
        settings[key] = value.strip()
    for i, role in enumerate(DEFAULT_ROLES, 1):
        if f'role{i}' not in raw:
            settings[f'role{i}'] = role
    if 'title' not in raw or not settings['title']:
        settings['title'] = DEFAULT_TITLE
    if not settings['stage'] and 'stage' not in raw:
        settings['stage'] = 'П'
    try:
        start = int(str(raw.get('pageStart', '') or 1).strip())
    except ValueError:
        raise ValueError('Номер первого листа должен быть целым числом.')
    if not 1 <= start <= 9999:
        raise ValueError('Номер первого листа должен быть от 1 до 9999.')
    settings['pageStart'] = start
    total = str(raw.get('total', '') or '').strip()
    if total and (not total.isdigit() or not 1 <= int(total) <= 99999):
        raise ValueError('«Листов» должно быть целым числом или пустым для автоподсчёта.')
    settings['total'] = total
    mode = raw.get('sideMode', 'off') or 'off'
    if mode not in ('off', 'first', 'all'):
        raise ValueError('Неизвестный режим боковых граф.')
    settings['sideMode'] = mode
    settings['contSheetSet'] = parse_sheets(settings['contSheets'])
    # Legacy keys remain available for any code that reads them.
    for old, new in LEGACY_NAMES.items():
        settings[old] = settings[new]
    return settings


def parse_sheets(text):
    """'2, 4-6' -> {2, 4, 5, 6}; an empty value means every continuation sheet."""
    text = (text or '').replace(' ', '').replace('–', '-').replace('—', '-').replace(';', ',')
    if not text or text.lower() in ('все', 'all', '*'):
        return None
    result = set()
    for part in filter(None, text.split(',')):
        bounds = part.split('-')
        if len(bounds) > 2 or not all(b.isdigit() for b in bounds):
            raise ValueError('Листы для изменений укажите так: 2, 4-6 (или оставьте пустым — все листы).')
        first, last = int(bounds[0]), int(bounds[-1])
        if last < first or last - first > 10000:
            raise ValueError('Неверный диапазон листов для изменений.')
        result.update(range(first, last + 1))
    return result


def side_visible(settings, index):
    mode = settings.get('sideMode', 'off')
    return mode == 'all' or (mode == 'first' and index == 0)


def stamp_tokens(settings, index, count):
    """Values for every title-block cell of sheet `index` (0-based) of `count` sheets."""
    number = settings.get('pageStart', 1) + index
    tokens = {key: settings.get(key, '') for key in TEXT_KEYS}
    tokens['title'] = '\n'.join(v for v in (settings.get('object', ''), settings.get('title', '')) if v)
    tokens['page'] = str(number)
    tokens['total'] = settings.get('total') or str(count)
    if index == 0:
        source = 'c'
    else:
        sheets = settings.get('contSheetSet')
        source = 'k' if sheets is None or number in sheets else None
    for row in (1, 2):
        for field in CHANGE_FIELDS:
            tokens[f'ch{row}_{field}'] = settings.get(f'{source}{row}_{field}', '') if source else ''
    # Legacy template tokens.
    for old, new in LEGACY_NAMES.items():
        tokens[old] = tokens[new]
    return tokens


SIDE_GRAPHS = [  # (top, bottom, label, key) in mm on the binding margin, x 8..13..20
    (207, 232, 'Взам. инв. №', 'vzam'),
    (232, 267, 'Подп. и дата', 'invSign'),
    (267, 292, 'Инв. № подл.', 'inv'),
]


def wrap_hyphenated(text, width_mm, bold=False, size=FONT_SIZE):
    """Like wrap_text, but a line may also end after a hyphen or slash, as Excel and
    Word do. Used for title-block values such as long document codes."""
    register_fonts()
    width = max(1, width_mm * 72 / 25.4)
    font = BOLD if bold else FONT
    result = []
    for paragraph in str(text).split('\n'):
        # Tokens carry the separator that follows them: ' ' or '' after a hyphen.
        tokens = []
        for word in paragraph.split():
            parts = re.findall(r'[^-/–]*[-/–]+|[^-/–]+', word)
            tokens.extend((part, '') for part in parts[:-1])
            tokens.append((parts[-1], ' '))
        line, glue = '', ''
        for part, sep in tokens:
            candidate = line + glue + part if line else part
            if pdfmetrics.stringWidth(candidate, font, size) <= width:
                line, glue = candidate, sep
                continue
            if line:
                result.append(line)
                line = ''
            for char in part:
                if line and pdfmetrics.stringWidth(line + char, font, size) > width:
                    result.append(line)
                    line = ''
                line += char
            glue = sep
        result.append(line)
    return result or ['']


def fit_lines(text, width_mm, height_mm, size, bold=False, minimum=5, step=0.25, leading=1.22, hyphens=False):
    """Largest font size (<= size) at which the text fits into the cell.

    Wrapping is tried first. Only when the wrapped text has to be reduced anyway,
    a value without explicit line breaks may instead be kept on one line at a
    smaller size when that reads better (for example a long surname in a 20 mm
    signature cell)."""
    register_fonts()
    text = str(text)
    height_pt = height_mm * 72 / 25.4
    wrap = wrap_hyphenated if hyphens else wrap_text
    lines = wrap(text, width_mm, bold, size)
    wrapped = size
    while len(lines) * wrapped * leading > height_pt and wrapped > minimum:
        wrapped -= step
        lines = wrap(text, width_mm, bold, wrapped)
    if '\n' in text or not text.strip() or wrapped == size:
        return wrapped, lines
    width_pt = max(1, width_mm * 72 / 25.4)
    natural = pdfmetrics.stringWidth(text, BOLD if bold else FONT, 1)
    single = min(size, width_pt / natural, height_pt / leading)
    single = math.floor(single / step) * step
    one_line_fits = len(wrap_text(text, width_mm, bold, single)) == 1
    # Prefer one line unless wrapping keeps a clearly larger font; a single word
    # is split between lines only when that keeps a much larger font.
    single_word = ' ' not in text.strip()
    if one_line_fits and (single >= minimum or single_word and single >= 4) and (single >= wrapped * (0.7 if single_word else 0.85)):
        return single, [text]
    return wrapped, lines
