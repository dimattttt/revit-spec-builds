"""Populate the authored Excel template and draw a matching vector PDF."""

from __future__ import annotations

import copy
import io
import json
import re
import sys
from pathlib import Path
from zipfile import ZipFile, ZIP_DEFLATED
from xml.etree import ElementTree as ET

from reportlab.lib.pagesizes import A3, landscape
from reportlab.lib.units import mm
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics

from layout import (FONT, BOLD, FONT_SIZE, LINE_HEIGHT, SIDE_GRAPHS, register_fonts, wrap_text,
                    fit_lines, side_visible, stamp_tokens)


S = 'http://schemas.openxmlformats.org/spreadsheetml/2006/main'
R = 'http://schemas.openxmlformats.org/officeDocument/2006/relationships'
P = 'http://schemas.openxmlformats.org/package/2006/relationships'
T = 'http://schemas.openxmlformats.org/package/2006/content-types'
ET.register_namespace('x', S)
ET.register_namespace('r', R)


def assets_dir():
    return Path(getattr(sys, '_MEIPASS', Path(__file__).resolve().parent)) / 'assets'


def tag(name):
    return f'{{{S}}}{name}'


def col_name(index):
    result = ''
    while index:
        index, remainder = divmod(index - 1, 26)
        result = chr(65 + remainder) + result
    return result


def xml_bytes(root):
    return ET.tostring(root, encoding='utf-8', xml_declaration=True)


def clean_text(text):
    return re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', str(text))


def numeric_value(text):
    value = text.replace(' ', '').replace('\u202f', '').replace(',', '.')
    if re.fullmatch(r'-?(?:0|[1-9]\d*)(?:\.\d+)?', value):
        return value
    return None


def set_value(cell, value, numeric=False):
    for child in list(cell):
        cell.remove(child)
    number = numeric_value(value) if numeric else None
    if number is not None:
        cell.attrib.pop('t', None)
        ET.SubElement(cell, tag('v')).text = number
    else:
        cell.set('t', 'inlineStr')
        text = ET.SubElement(ET.SubElement(cell, tag('is')), tag('t'))
        text.set('{http://www.w3.org/XML/1998/namespace}space', 'preserve')
        text.text = clean_text(value)


class CellStyles:
    def __init__(self, root, prototypes):
        self.root = root
        self.borders = root.find(tag('borders'))
        self.xfs = root.find(tag('cellXfs'))
        self.prototypes = prototypes
        self.cache = {}
        self.row_border_cache = {}

    def for_edges(self, name, edges):
        key = (name, tuple(edges))
        if key in self.cache:
            return self.cache[key]
        border = ET.Element(tag('border'))
        for side, style in zip(('left', 'right', 'top', 'bottom'), edges):
            item = ET.SubElement(border, tag(side))
            if style:
                item.set('style', style)
                ET.SubElement(item, tag('color'), {'rgb': 'FF000000'})
        ET.SubElement(border, tag('diagonal'))
        border_id = len(self.borders)
        self.borders.append(border)
        xf = copy.deepcopy(self.xfs[self.prototypes[name]])
        xf.set('borderId', str(border_id))
        xf.set('applyBorder', '1')
        index = len(self.xfs)
        self.xfs.append(xf)
        self.borders.set('count', str(len(self.borders)))
        self.xfs.set('count', str(len(self.xfs)))
        self.cache[key] = index
        return index

    def with_font_size(self, style_index, size):
        """Same cell format with a smaller font, used to fit long title-block values."""
        key = ('font', style_index, size)
        if key in self.cache:
            return self.cache[key]
        fonts = self.root.find(tag('fonts'))
        xf = copy.deepcopy(self.xfs[style_index])
        font = copy.deepcopy(fonts[int(xf.get('fontId', '0'))])
        font.find(tag('sz')).set('val', f'{size:g}')
        xf.set('fontId', str(len(fonts)))
        xf.set('applyFont', '1')
        fonts.append(font)
        fonts.set('count', str(len(fonts)))
        index = len(self.xfs)
        self.xfs.append(xf)
        self.xfs.set('count', str(len(self.xfs)))
        self.cache[key] = index
        return index

    def with_decimals(self, style_index, decimals):
        """Keep trailing zeros of numbers such as 6.40 when they become numeric cells."""
        if decimals <= 0:
            return style_index
        key = ('decimals', style_index, decimals)
        if key in self.cache:
            return self.cache[key]
        formats = self.root.find(tag('numFmts'))
        if formats is None:
            formats = ET.Element(tag('numFmts'))
            self.root.insert(0, formats)
        code = '0.' + '0' * decimals
        existing = next((f for f in formats if f.get('formatCode') == code), None)
        if existing is None:
            ids = [int(f.get('numFmtId')) for f in formats] + [163]
            existing = ET.SubElement(formats, tag('numFmt'), {'numFmtId': str(max(ids) + 1), 'formatCode': code})
            formats.set('count', str(len(formats)))
        xf = copy.deepcopy(self.xfs[style_index])
        xf.set('numFmtId', existing.get('numFmtId'))
        xf.set('applyNumberFormat', '1')
        index = len(self.xfs)
        self.xfs.append(xf)
        self.xfs.set('count', str(len(self.xfs)))
        self.cache[key] = index
        return index

    def rotated(self, edges, size):
        """Vertical text read bottom-to-top for the side graphs on the binding margin."""
        key = ('rotated', tuple(edges), size)
        if key in self.cache:
            return self.cache[key]
        xf = copy.deepcopy(self.xfs[self.with_font_size(self.for_edges('bodyCenter', edges), size)])
        index = len(self.xfs)
        self.xfs.append(xf)
        self.xfs.set('count', str(len(self.xfs)))
        alignment = xf.find(tag('alignment'))
        if alignment is None:
            alignment = ET.SubElement(xf, tag('alignment'))
        alignment.attrib.update({'horizontal': 'center', 'vertical': 'center', 'textRotation': '90', 'wrapText': '1'})
        xf.set('applyAlignment', '1')
        self.cache[key] = index
        return index

    def combine_row_borders(self, top_style, bottom_style):
        if top_style == bottom_style:
            return top_style
        key = (top_style, bottom_style)
        if key in self.row_border_cache:
            return self.row_border_cache[key]
        top_xf = self.xfs[top_style]
        bottom_xf = self.xfs[bottom_style]
        border = copy.deepcopy(self.borders[int(top_xf.get('borderId', '0'))])
        previous = border.find(tag('bottom'))
        following = self.borders[int(bottom_xf.get('borderId', '0'))].find(tag('bottom'))
        if previous is not None:
            position = list(border).index(previous)
            border.remove(previous)
            border.insert(position, copy.deepcopy(following) if following is not None else ET.Element(tag('bottom')))
        border_id = len(self.borders)
        self.borders.append(border)
        xf = copy.deepcopy(top_xf)
        xf.set('borderId', str(border_id))
        xf.set('applyBorder', '1')
        index = len(self.xfs)
        self.xfs.append(xf)
        self.borders.set('count', str(len(self.borders)))
        self.xfs.set('count', str(len(self.xfs)))
        self.row_border_cache[key] = index
        return index


def prepare_excel_print_grid(root, grid, styles, side=None):
    """Use real table rows and reserve border thickness inside the print margins.

    `side` holds the graphs 19-21 drawn on the binding margin (x 8..20 mm); they add
    two columns in front of the frame and move the left print margin to 8 mm."""
    shift = 3 if side else 1
    data = root.find(tag('sheetData'))
    old_rows = {int(row.get('r')): row for row in data}
    old_cells = {row_no: {grid_address(cell.get('r')): cell for cell in row}
                 for row_no, row in old_rows.items()}
    merges = root.find(tag('mergeCells'))
    ranges = []
    boundaries = {1, 288}
    for merged in merges:
        start, end = merged.get('ref').split(':')
        first_row = int(re.search(r'\d+', start).group())
        last_row = int(re.search(r'\d+', end).group())
        ranges.append((grid_address(start), first_row, grid_address(end), last_row))
        boundaries.update((first_row, last_row + 1))
    for row_no, cells in old_cells.items():
        for col_no, cell in cells.items():
            if not ''.join(cell.itertext()).strip():
                continue
            if not any(c0 <= col_no <= c1 and r0 <= row_no <= r1 for c0, r0, c1, r1 in ranges):
                boundaries.update((row_no, row_no + 1))
    for top, bottom, _label, _value in side or []:
        boundaries.update((top - 4, bottom - 4))
    boundaries = sorted(boundaries)
    boundary_index = {value: index for index, value in enumerate(boundaries)}
    inset_mm = 0.35
    content_height_pt = (297 - 5 - 5 - 2 * inset_mm) * mm
    data.clear()
    ET.SubElement(data, tag('row'), {'r': '1', 'ht': f'{inset_mm * mm:.8f}', 'customHeight': '1'})
    new_rows = {}
    for index, (start, end) in enumerate(zip(boundaries, boundaries[1:]), 2):
        top = old_cells.get(start, {})
        bottom = old_cells.get(end - 1, {})
        height = (end - start) * content_height_pt / 287
        row = ET.SubElement(data, tag('row'), {'r': str(index), 'ht': f'{height:.8f}', 'customHeight': '1'})
        new_rows[index] = row
        for col_no in sorted(top.keys() | bottom.keys()):
            first = top.get(col_no)
            last = bottom.get(col_no)
            cell = copy.deepcopy(first if first is not None else last)
            cell.set('r', f'{col_name(col_no + shift)}{index}')
            if first is not None and last is not None:
                style = styles.combine_row_borders(int(first.get('s', '0')), int(last.get('s', '0')))
                cell.set('s', str(style))
            row.append(cell)
    merges.clear()
    for first_col, first_row, last_col, last_row in ranges:
        start = f'{col_name(first_col + shift)}{boundary_index[first_row] + 2}'
        end = f'{col_name(last_col + shift)}{boundary_index[last_row + 1] + 1}'
        if start != end:
            ET.SubElement(merges, tag('mergeCell'), {'ref': f'{start}:{end}'})
    for top, bottom, label, value in side or []:
        first_row = boundary_index[top - 4] + 2
        last_row = boundary_index[bottom - 4] + 1
        for offset, (text, size) in enumerate(((label, 7), (value, 8))):
            column = col_name(2 + offset)
            for row_no in range(first_row, last_row + 1):
                edges = ('medium', 'medium', 'medium' if row_no == first_row else '',
                         'medium' if row_no == last_row else '')
                cell = ET.Element(tag('c'), {'r': f'{column}{row_no}', 's': str(styles.rotated(edges, size))})
                if row_no == first_row and text:
                    fitted, _lines = fit_lines(text, bottom - top - 2, (5 if offset == 0 else 7) - 1, size)
                    cell.set('s', str(styles.rotated(edges, fitted)))
                    set_value(cell, text)
                new_rows[row_no].insert(offset, cell)
            ET.SubElement(merges, tag('mergeCell'), {'ref': f'{column}{first_row}:{column}{last_row}'})
    merges.set('count', str(len(merges)))
    columns = root.find(tag('cols'))
    columns.clear()
    # Courier New 8.75 pt has a seven-pixel digit at 96 dpi. This keeps the
    # OpenXML width unit stable without a renderer-specific width multiplier.
    units_per_mm = 96 / 25.4 / 7
    ET.SubElement(columns, tag('col'), {'min': '1', 'max': '1',
        'width': str(round(inset_mm * units_per_mm * 256) / 256), 'customWidth': '1'})
    if side:
        grid = [8, 13] + list(grid)
    content_width_mm = 420 - grid[0] - 5 - 2 * inset_mm
    for index, (start, end) in enumerate(zip(grid, grid[1:]), 2):
        first = round((start - grid[0]) / (grid[-1] - grid[0]) * content_width_mm * units_per_mm * 256)
        last = round((end - grid[0]) / (grid[-1] - grid[0]) * content_width_mm * units_per_mm * 256)
        ET.SubElement(columns, tag('col'), {'min': str(index), 'max': str(index),
            'width': str((last - first) / 256), 'customWidth': '1'})
    extent = f'A1:{col_name(len(grid))}{len(boundaries)}'
    dimension = root.find(tag('dimension'))
    if dimension is None:
        dimension = ET.Element(tag('dimension'))
        root.insert(0, dimension)
    dimension.set('ref', extent)
    return extent


def build_xlsx(pages, settings):
    with ZipFile(assets_dir() / 'template.xlsx') as archive:
        entries = {n: archive.read(n) for n in archive.namelist()}
    grid = json.loads((assets_dir() / 'grid.json').read_text())['x']
    styles_root = ET.fromstring(entries['xl/styles.xml'])
    # Match the seven-pixel Excel digit used by the existing print workflow.
    for font in styles_root.find(tag('fonts')):
        name = font.find(tag('name'))
        if name is not None and name.get('val') == 'Arial Narrow':
            name.set('val', 'Roboto Condensed')
    normal_font = styles_root.find(tag('fonts'))[0]
    normal_font.find(tag('name')).set('val', 'Courier New')
    normal_font.find(tag('sz')).set('val', '8.75')
    style_sheet = ET.fromstring(entries['xl/worksheets/sheet3.xml'])
    prototypes = {cell.find(tag('v')).text: int(cell.get('s')) for cell in style_sheet.iter(tag('c'))}
    styles = CellStyles(styles_root, prototypes)
    templates = [ET.fromstring(entries[f'xl/worksheets/sheet{i}.xml']) for i in (1, 2)]
    book = ET.fromstring(entries['xl/workbook.xml'])
    sheets = book.find(tag('sheets'))
    sheets.clear()
    views = book.find(tag('bookViews'))
    if views is None:
        views = ET.Element(tag('bookViews'))
        book.insert(list(book).index(sheets), views)
    views.clear()
    ET.SubElement(views, tag('workbookView'), {'activeTab': '0', 'firstSheet': '0'})
    for old in list(book):
        if old.tag == tag('definedNames'):
            book.remove(old)
    defined = ET.SubElement(book, tag('definedNames'))
    rels = ET.fromstring(entries['xl/_rels/workbook.xml.rels'])
    for rel in list(rels):
        if rel.get('Type', '').endswith('/worksheet'):
            rels.remove(rel)
    types = ET.fromstring(entries['[Content_Types].xml'])
    for item in list(types):
        if '/worksheets/' in item.get('PartName', ''):
            types.remove(item)
    entries = {k: v for k, v in entries.items() if not k.startswith('xl/worksheets/') and not k.endswith('calcChain.xml')}
    for index, page in enumerate(pages):
        root = copy.deepcopy(templates[0 if index == 0 else 1])
        data = root.find(tag('sheetData'))
        rows = {int(row.get('r')): row for row in data}
        cells = {cell.get('r'): cell for row in data for cell in row}
        merges = root.find(tag('mergeCells'))
        if merges is None:
            merges = ET.SubElement(root, tag('mergeCells'))
        tokens = stamp_tokens(settings, index, len(pages))
        spans = {}
        for merged in merges:
            start, end = merged.get('ref').split(':')
            spans[start] = (grid[grid_address(start) - 1], 4 + int(re.search(r'\d+', start).group()),
                            grid[grid_address(end)], 5 + int(re.search(r'\d+', end).group()))
        font_list = styles_root.find(tag('fonts'))
        for address, cell in cells.items():
            value = cell.find(tag('v'))
            if value is None or not value.text:
                continue
            if value.text.startswith('{{'):
                text = tokens.get(value.text[2:-2], '')
                set_value(cell, text)
                if text and address in spans:
                    # Long stamp values shrink like in the PDF instead of being clipped.
                    x0, y0, x1, y1 = spans[address]
                    xf = styles.xfs[int(cell.get('s', '0'))]
                    font = font_list[int(xf.get('fontId', '0'))]
                    size = float(font.find(tag('sz')).get('val'))
                    fitted, _lines = fit_lines(text, x1 - x0 - 2.5, y1 - y0 - 1.5, size,
                                               font.find(tag('b')) is not None, hyphens=True)
                    if fitted < size:
                        cell.set('s', str(styles.with_font_size(int(cell.get('s', '0')), fitted)))
            elif '\n' in value.text and cell.get('t') == 'str':
                # Line breaks inside <v> are not kept by every reader; inline text keeps them.
                set_value(cell, value.text)

        def box(x0, y0, x1, y1, value, style='bodyLeft', numeric=False, header=False):
            first_col = grid.index(x0) + 1
            last_col = grid.index(x1)
            first_row = y0 - 5 + 1
            last_row = y1 - 5
            for row_no in range(first_row, last_row + 1):
                row = rows.get(row_no)
                if row is None:
                    row = ET.SubElement(data, tag('row'), {'r': str(row_no), 'ht': str(mm), 'customHeight': '1'})
                    rows[row_no] = row
                for col_no in range(first_col, last_col + 1):
                    address = f'{col_name(col_no)}{row_no}'
                    cell = cells.get(address)
                    if cell is None:
                        cell = ET.SubElement(row, tag('c'), {'r': address})
                        cells[address] = cell
                    edges = (
                        ('medium' if x0 == 20 else 'thin') if col_no == first_col else '',
                        ('medium' if x1 == 415 else 'thin') if col_no == last_col else '',
                        ('medium' if header else 'thin') if row_no == first_row else '',
                        'thin' if row_no == last_row else '',
                    )
                    cell.set('s', str(styles.for_edges(style, edges)))
                    if row_no == first_row and col_no == first_col:
                        set_value(cell, value, numeric)
                        number = numeric_value(value) if numeric else None
                        if number is not None and '.' in number:
                            cell.set('s', str(styles.with_decimals(int(cell.get('s')), len(number.split('.')[1]))))
            ref = f'{col_name(first_col)}{first_row}:{col_name(last_col)}{last_row}'
            ET.SubElement(merges, tag('mergeCell'), {'ref': ref})

        if page['kind'] == 'rooms':
            # Replace only the nine-column header. The shared stamp remains intact.
            for merge in list(merges):
                ref = merge.get('ref', '')
                if re.fullmatch(r'[A-Z]+1:[A-Z]+20', ref):
                    merges.remove(merge)
            for row_no in range(1, 21):
                for cell in list(rows[row_no]):
                    rows[row_no].remove(cell)
                    cells.pop(cell.get('r'), None)
            box(20, 5, 415, 12, 'Ведомость расстановки оборудования по помещениям', 'section', header=True)
            for i, header in enumerate(page['headers']):
                box(page['columns'][i], 12, page['columns'][i + 1], 25, header, 'header')
        for row in page['rows']:
            values = row['values']
            if row['section'] or row['span']:
                box(20, row['top'], 415, row['bottom'], values[0], 'section' if row['section'] else 'bodyLeft')
            else:
                for i, value in enumerate(values):
                    left = i in ((2, 3, 5) if page['kind'] == 'rooms' else (1, 2, 3, 4, 8))
                    numeric = i in ((4,) if page['kind'] == 'rooms' else (6, 7))
                    box(page['columns'][i], row['top'], page['columns'][i + 1], row['bottom'], value,
                        'bodyLeft' if left else 'bodyCenter', numeric)
        merges.set('count', str(len(merges)))
        for row in data:
            row[:] = sorted(row, key=lambda c: grid_address(c.get('r')))
        data[:] = sorted(data, key=lambda r: int(r.get('r')))
        side = [(top, bottom, label, tokens.get(key, '')) for top, bottom, label, key in SIDE_GRAPHS] \
            if side_visible(settings, index) else None
        print_extent = prepare_excel_print_grid(root, grid, styles, side)
        view = root.find(f'{tag("sheetViews")}/{tag("sheetView")}')
        view.set('view', 'pageLayout')
        view.set('zoomScale', '75')
        view.set('zoomScalePageLayoutView', '75')
        view.set('tabSelected', '1' if index == 0 else '0')
        for selection in list(view.findall(tag('selection'))):
            view.remove(selection)
        ET.SubElement(view, tag('selection'), {'activeCell': 'B2', 'sqref': 'B2'})
        # Page controls unavailable in the authoring runtime are set in OpenXML.
        for name in ('pageMargins', 'pageSetup', 'headerFooter', 'printOptions', 'sheetPr'):
            for item in list(root.findall(tag(name))):
                root.remove(item)
        sheet_pr = ET.Element(tag('sheetPr'))
        ET.SubElement(sheet_pr, tag('pageSetUpPr'), {'fitToPage': '0', 'autoPageBreaks': '1'})
        root.insert(0, sheet_pr)
        ET.SubElement(root, tag('printOptions'), {'horizontalCentered': '0', 'verticalCentered': '0', 'gridLines': '0', 'headings': '0'})
        ET.SubElement(root, tag('pageMargins'), {'left': str((8 if side else 20)/25.4), 'right': str(5/25.4),
            'top': str(5/25.4), 'bottom': str(5/25.4), 'header': '0', 'footer': '0'})
        ET.SubElement(root, tag('pageSetup'), {'paperSize': '8', 'orientation': 'landscape',
            'scale': '100', 'usePrinterDefaults': '0', 'useFirstPageNumber': '1', 'firstPageNumber': tokens['page']})
        sheet_name = f'Лист {tokens["page"]}'
        ET.SubElement(sheets, tag('sheet'), {'name': sheet_name, 'sheetId': str(index + 1), f'{{{R}}}id': f'Page{index + 1}'})
        absolute_extent = re.sub(r'([A-Z]+)(\d+)', r'$\1$\2', print_extent)
        ET.SubElement(defined, tag('definedName'), {'name': '_xlnm.Print_Area', 'localSheetId': str(index)}).text = f"'{sheet_name}'!{absolute_extent}"
        ET.SubElement(rels, f'{{{P}}}Relationship', {'Type': R + '/worksheet', 'Target': f'/xl/worksheets/sheet{index + 1}.xml', 'Id': f'Page{index + 1}'})
        ET.SubElement(types, f'{{{T}}}Override', {'PartName': f'/xl/worksheets/sheet{index + 1}.xml',
            'ContentType': 'application/vnd.openxmlformats-officedocument.spreadsheetml.worksheet+xml'})
        entries[f'xl/worksheets/sheet{index + 1}.xml'] = xml_bytes(root)
    entries['xl/styles.xml'] = xml_bytes(styles_root)
    entries['xl/workbook.xml'] = xml_bytes(book)
    entries['xl/_rels/workbook.xml.rels'] = xml_bytes(rels)
    entries['[Content_Types].xml'] = xml_bytes(types)
    stream = io.BytesIO()
    with ZipFile(stream, 'w', ZIP_DEFLATED) as archive:
        for name, contents in entries.items():
            archive.writestr(name, contents)
    return stream.getvalue()


def grid_address(address):
    column = re.match(r'[A-Z]+', address).group()
    result = 0
    for character in column:
        result = result * 26 + ord(character) - 64
    return result


def build_pdf(pages, settings):
    register_fonts()
    stream = io.BytesIO()
    pdf = canvas.Canvas(stream, pagesize=landscape(A3), pageCompression=1)
    pdf.setTitle(settings['title'])
    pdf.setAuthor(settings.get('organization', ''))
    pdf.setSubject(settings.get('code', ''))
    height = 297 * mm
    heavy = 0.7
    thin = 0.35

    def draw_line(x0, y0, x1, y1, thick=False):
        pdf.setLineWidth(heavy if thick else thin)
        pdf.setLineCap(0)
        pdf.line(x0 * mm, height - y0 * mm, x1 * mm, height - y1 * mm)

    def text_box(x0, y0, x1, y1, value, size=9, bold=False, align='center', stamp=False):
        font = BOLD if bold else FONT
        # Title-block fields can be longer than a cell. Fit within the printed cell.
        size, lines = fit_lines(value, x1-x0-2, y1-y0-1.5, size, bold, hyphens=stamp)
        pdf.setFont(font, size)
        leading = size * 1.22
        block_height = len(lines)*leading
        top = height - (y0+y1)/2*mm + block_height/2 - size
        for i, line in enumerate(lines):
            y = top - i * leading
            if align == 'left':
                pdf.drawString((x0+1)*mm, y, line)
            else:
                pdf.drawCentredString((x0+x1)/2*mm, y, line)

    def vertical_box(x0, y0, x1, y1, value, size=8):
        """Text rotated by 90 degrees (bottom-to-top) centred in the cell."""
        if not value:
            return
        size, lines = fit_lines(value, y1-y0-2, x1-x0-1, size)
        leading = size * 1.22
        pdf.saveState()
        pdf.translate((x0+x1)/2*mm, height - (y0+y1)/2*mm)
        pdf.rotate(90)
        pdf.setFont(FONT, size)
        block = len(lines) * leading
        for i, line in enumerate(lines):
            pdf.drawCentredString(0, block/2 - size*0.85 - i*leading, line)
        pdf.restoreState()

    def side_graphs(tokens):
        draw_line(8,207,8,292,True)
        draw_line(13,207,13,292,True)
        for top, bottom, label, key in SIDE_GRAPHS:
            draw_line(8,top,20,top,True)
            vertical_box(8,top,13,bottom,label,7)
            vertical_box(13,top,20,bottom,tokens.get(key,''),8)
        draw_line(8,292,20,292,True)

    def stamp(first, tokens):
        top = 252 if first else 277
        draw_line(230,top,415,top,True)
        draw_line(230,top,230,292,True)
        draw_line(295,top,295,292,True)
        sx = [230,240,250,260,270,285,295]
        labels = ['Изм.','Кол. уч.','Лист','№ док.','Подп.','Дата']
        fields = ['izm','kol','list','doc','podp','date']
        for x in sx[1:-1]:
            draw_line(x,top,x,top+15)
        for y in (top+5,top+10,top+15):
            draw_line(230,y,295,y)
        for i,label in enumerate(labels):
            text_box(sx[i],top+10,sx[i+1],top+15,label,size=7)
            # The first change is entered directly above the labels, the second above it.
            text_box(sx[i],top+5,sx[i+1],top+10,tokens[f'ch1_{fields[i]}'],size=7)
            text_box(sx[i],top,sx[i+1],top+5,tokens[f'ch2_{fields[i]}'],size=7)
        if first:
            text_box(295,252,415,267,tokens['code'],size=13,stamp=True)
            draw_line(295,267,415,267,True)
            sx = [230,250,270,285,295]
            for x in sx[1:-1]:
                draw_line(x,267,x,292)
            for i in range(5):
                if i:
                    draw_line(230,267+i*5,295,267+i*5)
                row = (tokens[f'role{i+1}'], tokens[f'name{i+1}'], '', tokens[f'sdate{i+1}'])
                for c,value in enumerate(row):
                    text_box(sx[c],267+i*5,sx[c+1],272+i*5,value,7.5,align='left' if c<2 else 'center',stamp=True)
            draw_line(365,267,365,292,True)
            text_box(295,267,365,292,tokens['title'],10,stamp=True)
            for x in (380,395):
                draw_line(x,267,x,277)
            for y in (272,277):
                draw_line(365,y,415,y)
            rx = [365,380,395,415]
            for i,label in enumerate(['Стадия','Лист','Листов']):
                text_box(rx[i],267,rx[i+1],272,label,8)
                text_box(rx[i],272,rx[i+1],277,[tokens['stage'],tokens['page'],tokens['total']][i],9)
            text_box(365,277,415,292,tokens['organization'],10,stamp=True)
        else:
            draw_line(405,277,405,292,True)
            draw_line(405,284,415,284)
            text_box(295,277,405,292,tokens['code'],13,stamp=True)
            text_box(405,277,415,284,'Лист',8)
            text_box(405,284,415,292,tokens['page'],10)

    for page in pages:
        # Outer visible lower edge lies precisely 5 mm above the A3 page edge.
        # Other geometry terminates at the inner edge so no stroke protrudes.
        inset = heavy / (2*mm)
        pdf.setLineWidth(heavy)
        pdf.setLineJoin(0)
        pdf.setLineCap(0)
        pdf.rect(20*mm+heavy/2,5*mm+heavy/2,395*mm-heavy,287*mm-heavy,stroke=1,fill=0)
        cols = page['columns']
        draw_line(20+inset,25,415-inset,25)
        header_top = 12 if page['kind'] == 'rooms' else 5
        if page['kind'] == 'rooms':
            draw_line(20+inset,12,415-inset,12)
            text_box(20,5,415,12,'Ведомость расстановки оборудования по помещениям',9,True)
        for i,label in enumerate(page['headers']):
            if i:
                draw_line(cols[i],header_top+inset,cols[i],25)
            text_box(cols[i],header_top,cols[i+1],25,label,9)
        for row in page['rows']:
            top,bottom=row['top'],row['bottom']
            if row['section'] or row['span']:
                text_box(20,top,415,bottom,row['cells'][0],FONT_SIZE,row['section'],'left')
            else:
                for i,value in enumerate(row['cells']):
                    if i:
                        draw_line(cols[i],top,cols[i],bottom)
                    left = i in ((2,3,5) if page['kind']=='rooms' else (1,2,3,4,8))
                    text_box(cols[i],top,cols[i+1],bottom,value,FONT_SIZE,align='left' if left else 'center')
            draw_line(20+inset,bottom,415-inset,bottom)
        tokens = stamp_tokens(settings, page['number']-1, len(pages))
        stamp(page['number']==1, tokens)
        if side_visible(settings, page['number']-1):
            side_graphs(tokens)
        pdf.setFont(FONT,7)
        pdf.drawRightString(414*mm,2*mm,'Формат А3')
        pdf.showPage()
    pdf.save()
    return stream.getvalue()
