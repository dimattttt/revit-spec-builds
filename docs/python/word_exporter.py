"""Editable A3 Word tables with native headers, footers and page fields."""

import io
import json
import re
import uuid
from xml.etree import ElementTree as ET
from zipfile import ZipFile, ZIP_DEFLATED

from exporters import assets_dir, clean_text, grid_address, S, R, P, T
from layout import SIDE_GRAPHS, fit_lines, side_visible, stamp_tokens, wrap_text


W = 'http://schemas.openxmlformats.org/wordprocessingml/2006/main'
CP = 'http://schemas.openxmlformats.org/package/2006/metadata/core-properties'
DC = 'http://purl.org/dc/elements/1.1/'
APP = 'http://schemas.openxmlformats.org/officeDocument/2006/extended-properties'
V = 'urn:schemas-microsoft-com:vml'
WV = 'urn:schemas-microsoft-com:office:word'
ET.register_namespace('w', W)
ET.register_namespace('cp', CP)
ET.register_namespace('dc', DC)
ET.register_namespace('v', V)
ET.register_namespace('wv', WV)
FONT_NAME = 'Roboto Condensed'


def w(name):
    return '{' + W + '}' + name


def node(parent, local_name, **attrs):
    return ET.SubElement(parent, w(local_name), {w(key): str(value) for key, value in attrs.items()})


def twips(mm):
    return round(mm * 1440 / 25.4)


def serialize(root):
    data = ET.tostring(root, encoding='utf-8', xml_declaration=True)
    if root.tag.startswith(('{' + P + '}', '{' + T + '}')):
        # Office package readers expect the package namespace as the default.
        prefix = re.search(rb'<([A-Za-z0-9_]+):', data).group(1)
        data = data.replace(b'xmlns:' + prefix + b'=', b'xmlns=').replace(prefix + b':', b'')
    return data


def paragraph(text='', size=9, bold=False, align='left', line_mm=4, field=None, title=False):
    paragraph = ET.Element(w('p'))
    props = node(paragraph, 'pPr')
    if title:
        node(props, 'pStyle', val='Title')
    node(props, 'widowControl', val='0')
    node(props, 'spacing', before='0', after='0', line=twips(line_mm), lineRule='exact')
    node(props, 'jc', val=align)
    parent = paragraph
    if field:
        parent = node(paragraph, 'fldSimple', instr=' ' + field + ' ', dirty='true')
    run = node(parent, 'r')
    run_props = node(run, 'rPr')
    node(run_props, 'rFonts', ascii=FONT_NAME, hAnsi=FONT_NAME, eastAsia=FONT_NAME, cs=FONT_NAME)
    if bold:
        node(run_props, 'b')
    node(run_props, 'color', val='000000')
    node(run_props, 'sz', val=round(size * 2))
    node(run_props, 'szCs', val=round(size * 2))
    for index, line in enumerate(clean_text(text).split('\n')):
        if index:
            node(run, 'br')
        value = node(run, 't')
        value.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        value.text = line
    return paragraph


def table(rectangles, fixed=False, align='left', header=False):
    """Convert the shared rectangular grid into horizontal and vertical Word merges."""
    xs = sorted({r[key] for r in rectangles for key in ('x0', 'x1')})
    ys = sorted({r[key] for r in rectangles for key in ('y0', 'y1')})
    root = ET.Element(w('tbl'))
    props = node(root, 'tblPr')
    node(props, 'tblW', w=twips(xs[-1] - xs[0]), type='dxa')
    node(props, 'jc', val=align)
    node(props, 'tblCellSpacing', w='0', type='dxa')
    node(props, 'tblInd', w='0', type='dxa')
    borders = node(props, 'tblBorders')
    for side in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        node(borders, side, val='nil')
    node(props, 'tblLayout', type='fixed')
    margins = node(props, 'tblCellMar')
    for side, value in [('top', 0), ('bottom', 0), ('left', 1), ('right', 1)]:
        node(margins, side, w=twips(value), type='dxa')
    grid = node(root, 'tblGrid')
    x_units = [twips(x - xs[0]) for x in xs]
    for first, last in zip(x_units, x_units[1:]):
        node(grid, 'gridCol', w=last - first)
    for top, bottom in zip(ys, ys[1:]):
        row = node(root, 'tr')
        row_props = node(row, 'trPr')
        node(row_props, 'cantSplit')
        if header:
            node(row_props, 'tblHeader')
        node(row_props, 'trHeight', val=twips(bottom - top - (0 if fixed else 0.13)),
             hRule='exact' if fixed else 'atLeast')
        index = 0
        while index < len(xs) - 1:
            left = xs[index]
            rect = next((r for r in rectangles if r['x0'] <= left < r['x1'] and r['y0'] <= top < r['y1']), None)
            if rect is None:
                raise ValueError('Не удалось построить таблицу Word: разрыв сетки.')
            end = xs.index(rect['x1'])
            cell = node(row, 'tc')
            cell_props = node(cell, 'tcPr')
            node(cell_props, 'tcW', w=x_units[end] - x_units[index], type='dxa')
            if end - index > 1:
                node(cell_props, 'gridSpan', val=end - index)
            if rect['y0'] < top:
                node(cell_props, 'vMerge')
            elif rect['y1'] > bottom:
                node(cell_props, 'vMerge', val='restart')
            cell_borders = node(cell_props, 'tcBorders')
            for side, visible, outside in [
                ('top', top == rect['y0'], top == ys[0]),
                ('left', True, left == xs[0]),
                ('bottom', bottom == rect['y1'], bottom == ys[-1]),
                ('right', True, rect['x1'] == xs[-1]),
            ]:
                node(cell_borders, side, val='single' if visible else 'nil', sz='6' if outside else '3', color='000000')
            node(cell_props, 'vAlign', val='center')
            if top == rect['y0']:
                size = rect.get('size', 9)
                if fixed and rect['text']:
                    size, _lines = fit_lines(rect['text'], rect['x1'] - rect['x0'] - 2, rect['y1'] - rect['y0'] - 0.7,
                                             size, rect.get('bold', False), step=0.5, leading=1.18, hyphens=True)
                cell.append(paragraph(rect['text'], size=size, bold=rect.get('bold', False),
                                      align=rect.get('align', 'center'),
                                      line_mm=size * 1.18 * 25.4 / 72 if fixed else 4,
                                      field=rect.get('field'), title=rect.get('title', False)))
            else:
                cell.append(paragraph(size=1, line_mm=0.02))
            index = end
    return root


def stamp_rectangles(first, settings, index, total):
    """Read the title block directly from the same template used by Excel."""
    ns = '{' + S + '}'
    with ZipFile(assets_dir() / 'template.xlsx') as archive:
        sheet = ET.fromstring(archive.read('xl/worksheets/sheet1.xml' if first else 'xl/worksheets/sheet2.xml'))
        styles = ET.fromstring(archive.read('xl/styles.xml'))
        shared = [''.join(item.itertext()) for item in ET.fromstring(archive.read('xl/sharedStrings.xml'))]
    grid = json.loads((assets_dir() / 'grid.json').read_text())['x']
    cells = {c.get('r'): c for c in sheet.iter(ns + 'c')}
    fonts = styles.find(ns + 'fonts')
    formats = styles.find(ns + 'cellXfs')
    top = 252 if first else 277
    tokens = stamp_tokens(settings, index, total)
    rectangles = []
    for merged in sheet.find(ns + 'mergeCells'):
        start, end = merged.get('ref').split(':')
        x0 = grid[grid_address(start) - 1]
        x1 = grid[grid_address(end)]
        y0 = 4 + int(re.search(r'\d+', start).group())
        y1 = 5 + int(re.search(r'\d+', end).group())
        if x0 < 230 or y0 < top or y1 > 292:
            continue
        source = cells[start]
        value = source.findtext(ns + 'v') or ''
        if source.get('t') == 's':
            value = shared[int(value)]
        fmt = formats[int(source.get('s', '0'))]
        font = fonts[int(fmt.get('fontId', '0'))]
        alignment = fmt.find(ns + 'alignment')
        size = float(font.find(ns + 'sz').get('val'))
        field = None
        title = value == '{{title}}'
        if value.startswith('{{') and value.endswith('}}'):
            key = value[2:-2]
            # Word fields keep numbering live after edits. With a custom first sheet
            # number the literal value is written: not every editor honours the
            # section start number (LibreOffice ignores it on the first section).
            field = {'page': 'PAGE' if settings.get('pageStart', 1) == 1 else None,
                     'total': None if settings.get('total') else 'NUMPAGES'}.get(key)
            value = tokens.get(key, '')
        rectangles.append({'x0': x0 - 230, 'x1': x1 - 230, 'y0': y0 - top, 'y1': y1 - top,
                           'text': str(value), 'field': field, 'title': title, 'size': size,
                           'bold': font.find(ns + 'b') is not None,
                           'align': alignment.get('horizontal', 'center') if alignment is not None else 'center'})
    return rectangles


def page_frame():
    """Page-anchored editable vector frame; Word limits page-border offsets."""
    anchor = paragraph(size=1, line_mm=0.02)
    drawing = node(node(anchor, 'r'), 'pict')
    shape = ET.SubElement(drawing, '{' + V + '}rect', {
        'id': 'SpecificationFrame',
        'style': 'position:absolute;left:20mm;top:5mm;width:395mm;height:287mm;'
                 'z-index:-251658240;mso-position-horizontal-relative:page;'
                 'mso-position-vertical-relative:page;mso-wrap-style:none',
        'filled': 'f', 'stroked': 't', 'strokecolor': '#000000', 'strokeweight': '0.75pt',
    })
    ET.SubElement(shape, '{' + WV + '}wrap', {'type': 'none', 'anchorx': 'page', 'anchory': 'page'})
    return anchor


def header_part(page):
    root = ET.Element(w('hdr'))
    columns = page['columns']
    cells = []
    start = 0
    if page['kind'] == 'rooms':
        cells.append({'x0': 0, 'x1': 395, 'y0': 0, 'y1': 7,
                      'text': 'Ведомость расстановки оборудования по помещениям', 'bold': True})
        start = 7
    for index, text in enumerate(page['headers']):
        cells.append({'x0': columns[index] - 20, 'x1': columns[index + 1] - 20,
                      'y0': start, 'y1': 20, 'text': text})
    root.append(table(cells, fixed=True, header=True))
    root.append(page_frame())
    return root


def side_table(tokens):
    """Graphs 19-21 as a page-anchored floating table on the binding margin."""
    root = ET.Element(w('tbl'))
    props = node(root, 'tblPr')
    ET.SubElement(props, w('tblpPr'), {w('leftFromText'): '0', w('rightFromText'): '0', w('vertAnchor'): 'page',
                                       w('horzAnchor'): 'page', w('tblpX'): str(twips(8)),
                                       w('tblpY'): str(twips(SIDE_GRAPHS[0][0]))})
    node(props, 'tblOverlap', val='overlap')
    node(props, 'tblW', w=twips(12), type='dxa')
    node(props, 'tblLayout', type='fixed')
    margins = node(props, 'tblCellMar')
    for side in ('top', 'left', 'bottom', 'right'):
        node(margins, side, w='0', type='dxa')
    grid = node(root, 'tblGrid')
    node(grid, 'gridCol', w=twips(5))
    node(grid, 'gridCol', w=twips(7))
    for top, bottom, label, key in SIDE_GRAPHS:
        row = node(root, 'tr')
        row_props = node(row, 'trPr')
        node(row_props, 'cantSplit')
        node(row_props, 'trHeight', val=twips(bottom - top), hRule='exact')
        for width, text, size in ((5, label, 7), (7, tokens.get(key, ''), 8)):
            cell = node(row, 'tc')
            cell_props = node(cell, 'tcPr')
            node(cell_props, 'tcW', w=twips(width), type='dxa')
            borders = node(cell_props, 'tcBorders')
            for side in ('top', 'left', 'bottom', 'right'):
                node(borders, side, val='single', sz='6', color='000000')
            node(cell_props, 'textDirection', val='btLr')
            node(cell_props, 'vAlign', val='center')
            fitted, _lines = fit_lines(text, bottom - top - 2, width - 1, size, step=0.5) if text else (size, [])
            cell.append(paragraph(text, size=fitted, align='center', line_mm=fitted * 1.18 * 25.4 / 72))
    return root


def footer_part(first, settings, index, total):
    root = ET.Element(w('ftr'))
    if side_visible(settings, index):
        root.append(side_table(stamp_tokens(settings, index, total)))
        root.append(paragraph(size=1, line_mm=0.02))
    root.append(table(stamp_rectangles(first, settings, index, total), fixed=True, align='right'))
    root.append(paragraph('Формат А3', size=7, align='right', line_mm=3))
    return root


def section_properties(page, header_id, footer_id, first_footer_id=None, page_start=1):
    section = ET.Element(w('sectPr'))
    ET.SubElement(section, w('headerReference'), {w('type'): 'default', '{' + R + '}id': header_id})
    ET.SubElement(section, w('footerReference'), {w('type'): 'default', '{' + R + '}id': footer_id})
    if first_footer_id:
        ET.SubElement(section, w('headerReference'), {w('type'): 'first', '{' + R + '}id': header_id})
        ET.SubElement(section, w('footerReference'), {w('type'): 'first', '{' + R + '}id': first_footer_id})
    node(section, 'type', val='nextPage')
    node(section, 'pgSz', w=twips(420), h=twips(297), orient='landscape')
    node(section, 'pgMar', top=twips(25), right=twips(5), bottom=twips(47 if page['number'] == 1 else 22),
         left=twips(20), header=twips(5), footer=twips(2), gutter='0')
    if page['number'] == 1:
        node(section, 'pgNumType', start=str(page_start))
    node(section, 'cols', space='0')
    node(section, 'titlePg', val='1' if first_footer_id else '0')
    return section


def document_styles():
    root = ET.Element(w('styles'))
    defaults = node(root, 'docDefaults')
    run = node(node(defaults, 'rPrDefault'), 'rPr')
    node(run, 'rFonts', ascii=FONT_NAME, hAnsi=FONT_NAME, cs=FONT_NAME, eastAsia=FONT_NAME)
    node(run, 'color', val='000000')
    node(run, 'sz', val='18')
    node(run, 'lang', val='ru-RU')
    p = node(node(defaults, 'pPrDefault'), 'pPr')
    node(p, 'spacing', before='0', after='0', line=twips(4), lineRule='exact')
    normal = node(root, 'style', type='paragraph', default='1', styleId='Normal')
    node(normal, 'name', val='Normal')
    title = node(root, 'style', type='paragraph', styleId='Title')
    node(title, 'name', val='Title')
    node(title, 'basedOn', val='Normal')
    props = node(title, 'rPr')
    node(props, 'color', val='000000')
    node(props, 'sz', val='20')
    return root


def build_docx(pages, settings):
    document = ET.Element(w('document'))
    body = node(document, 'body')
    relations = ET.Element('{' + P + '}Relationships')
    entries = {}

    def add_part(name, value, relation_id, kind):
        entries['word/' + name] = serialize(value)
        ET.SubElement(relations, '{' + P + '}Relationship', {'Id': relation_id, 'Type': R + '/' + kind, 'Target': name})

    add_part('styles.xml', document_styles(), 'Styles', 'styles')
    settings_xml = ET.Element(w('settings'))
    node(settings_xml, 'view', val='print')
    node(settings_xml, 'zoom', percent='75')
    node(settings_xml, 'embedTrueTypeFonts')
    node(settings_xml, 'saveSubsetFonts', val='0')
    node(settings_xml, 'updateFields', val='true')
    compat = node(settings_xml, 'compat')
    node(compat, 'compatSetting', name='compatibilityMode',
         uri='http://schemas.microsoft.com/office/word', val='15')
    add_part('settings.xml', settings_xml, 'Settings', 'settings')
    headers = {}
    for page in pages:
        if page['kind'] not in headers:
            index = len(headers) + 1
            headers[page['kind']] = f'Header{index}'
            add_part(f'header{index}.xml', header_part(page), f'Header{index}', 'header')
    add_part('footer1.xml', footer_part(True, settings, 0, len(pages)), 'Footer1', 'footer')
    for number in range(2, max(2, len(pages)) + 1):
        add_part(f'footer{number}.xml', footer_part(False, settings, number - 1, len(pages)), f'Footer{number}', 'footer')
    for index, page in enumerate(pages):
        cells = []
        columns = page['columns']
        for row in page['rows']:
            if row['section'] or row['span']:
                cells.append({'x0': 0, 'x1': 395, 'y0': row['top'] - 25, 'y1': row['bottom'] - 25,
                              'text': row['values'][0], 'align': 'left', 'bold': row['section']})
            else:
                for column, text in enumerate(row['values']):
                    left = column in ((2, 3, 5) if page['kind'] == 'rooms' else (1, 2, 3, 4, 8))
                    cells.append({'x0': columns[column] - 20, 'x1': columns[column + 1] - 20,
                                  'y0': row['top'] - 25, 'y1': row['bottom'] - 25,
                                  'text': text, 'align': 'left' if left else 'center'})
        body.append(table(cells))
        first = index == 0
        section = section_properties(page, headers[page['kind']], 'Footer2' if first else f'Footer{index + 1}',
                                     'Footer1' if first else None, settings.get('pageStart', 1))
        if index == len(pages) - 1:
            body.append(section)
        else:
            end = paragraph(size=1, line_mm=0.02)
            end.find(w('pPr')).append(section)
            body.append(end)
    entries['word/document.xml'] = serialize(document)
    font_table = ET.Element(w('fonts'))
    font = node(font_table, 'font', name=FONT_NAME)
    node(font, 'family', val='swiss')
    node(font, 'pitch', val='variable')
    font_relations = ET.Element('{' + P + '}Relationships')
    for style, file_name in [('Regular', 'RobotoCondensed-Regular.ttf'), ('Bold', 'RobotoCondensed-Bold.ttf')]:
        key = uuid.uuid4()
        data = bytearray((assets_dir() / 'fonts' / file_name).read_bytes())
        mask = key.bytes[::-1]
        for index in range(32):
            data[index] ^= mask[index % 16]
        part = f'fonts/RobotoCondensed-{style}.odttf'
        entries['word/' + part] = bytes(data)
        ET.SubElement(font, w('embed' + style), {'{' + R + '}id': 'Font' + style,
            w('fontKey'): '{' + str(key).upper() + '}', w('subsetted'): '0'})
        ET.SubElement(font_relations, '{' + P + '}Relationship', {'Id': 'Font' + style,
            'Type': R + '/font', 'Target': part})
    add_part('fontTable.xml', font_table, 'FontTable', 'fontTable')
    entries['word/_rels/fontTable.xml.rels'] = serialize(font_relations)
    entries['word/_rels/document.xml.rels'] = serialize(relations)
    core = ET.Element('{' + CP + '}coreProperties')
    ET.SubElement(core, '{' + DC + '}title').text = settings['title']
    ET.SubElement(core, '{' + DC + '}subject').text = settings['code']
    ET.SubElement(core, '{' + DC + '}creator').text = settings.get('organization', '')
    entries['docProps/core.xml'] = serialize(core)
    app = ET.Element('{' + APP + '}Properties')
    ET.SubElement(app, '{' + APP + '}Application').text = 'Спецификации Revit'
    ET.SubElement(app, '{' + APP + '}Pages').text = str(len(pages))
    entries['docProps/app.xml'] = serialize(app)
    root_relations = ET.Element('{' + P + '}Relationships')
    for name, target, relation in [('Document', 'word/document.xml', R + '/officeDocument'),
                                   ('Core', 'docProps/core.xml', P + '/metadata/core-properties'),
                                   ('App', 'docProps/app.xml', R + '/extended-properties')]:
        ET.SubElement(root_relations, '{' + P + '}Relationship', {'Id': name, 'Type': relation, 'Target': target})
    entries['_rels/.rels'] = serialize(root_relations)
    types = ET.Element('{' + T + '}Types')
    for extension, content in [('rels', 'application/vnd.openxmlformats-package.relationships+xml'),
                                ('xml', 'application/xml'),
                                ('odttf', 'application/vnd.openxmlformats-officedocument.obfuscatedFont')]:
        ET.SubElement(types, '{' + T + '}Default', {'Extension': extension, 'ContentType': content})
    kinds = {'document': 'document.main', 'styles': 'styles', 'settings': 'settings', 'fontTable': 'fontTable'}
    for name in entries:
        if not name.startswith('word/') or not name.endswith('.xml') or '/_rels/' in name:
            continue
        stem = name.removeprefix('word/').removesuffix('.xml')
        kind = 'header' if stem.startswith('header') else 'footer' if stem.startswith('footer') else kinds[stem]
        ET.SubElement(types, '{' + T + '}Override', {'PartName': '/' + name,
            'ContentType': 'application/vnd.openxmlformats-officedocument.wordprocessingml.' + kind + '+xml'})
    ET.SubElement(types, '{' + T + '}Override', {'PartName': '/docProps/core.xml',
        'ContentType': 'application/vnd.openxmlformats-package.core-properties+xml'})
    ET.SubElement(types, '{' + T + '}Override', {'PartName': '/docProps/app.xml',
        'ContentType': 'application/vnd.openxmlformats-officedocument.extended-properties+xml'})
    entries['[Content_Types].xml'] = serialize(types)
    result = io.BytesIO()
    with ZipFile(result, 'w', ZIP_DEFLATED) as archive:
        for name, data in entries.items():
            archive.writestr(name, data)
    return result.getvalue()
