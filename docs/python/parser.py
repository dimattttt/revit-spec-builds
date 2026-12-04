"""Read vector PDF schedules without OCR or remote services."""

from __future__ import annotations

import io
import re
from dataclasses import dataclass

import pdfplumber


SPEC_HEADERS = [
    "Поз.", "Наименование и техническая характеристика",
    "Тип, марка, обозначение документа, опросного листа",
    "Код продукции", "Поставщик", "Ед. измерения", "Кол.",
    "Масса 1 ед., кг", "Примечание",
]
ROOM_HEADERS = ["Поз. по спец.", "Этаж", "№ помещения", "Наименование помещения", "Кол-во, шт.", "Примечание"]


def normalized(text):
    return re.sub(r"[^а-яa-z0-9]", "", text.lower().replace("ё", "е"))


def field_key(text, kind):
    text = normalized(text)
    if kind == "rooms":
        for key, terms in [
            (0, ("поз",)), (1, ("этаж",)), (3, ("наименован",)),
            (4, ("кол",)), (5, ("примеч",)), (2, ("номер", "пом", "ар")),
        ]:
            if any(t in text for t in terms):
                return key
        return None
    for key, terms in [
        (0, ("поз",)), (1, ("наименован", "характерист")), (7, ("масса", "вес")),
        (3, ("код", "артикул")), (4, ("поставщик", "производител", "завод")),
        (2, ("тип", "марка", "обозначен")), (5, ("измер", "едизм", "ед")),
        (6, ("кол",)), (8, ("примеч",)),
    ]:
        if any(t in text for t in terms):
            return key
    return None


def text_in_box(page, bbox):
    """pdfplumber's geometric crop preserves multiline cells and rotated PDF text."""
    x0, top, x1, bottom = bbox
    if bottom - top < 0.5 or x1 - x0 < 0.5:
        return ""
    cropped = page.crop((max(page.bbox[0], x0 + 0.25), max(page.bbox[1], top + 0.25),
                         min(page.bbox[2], x1 - 0.25), min(page.bbox[3], bottom - 0.25)))
    cropped = cropped.filter(lambda obj: obj.get('object_type') != 'char' or
                             x0 <= (obj['x0'] + obj['x1']) / 2 < x1 and
                             top <= (obj['top'] + obj['bottom']) / 2 < bottom)
    text = cropped.extract_text(x_tolerance=1.5, y_tolerance=2) or ""
    text = text.replace("\u00a0", " ")
    return "\n".join(re.sub(r"[ \t]+", " ", line).strip() for line in text.splitlines()).strip()


@dataclass
class Header:
    kind: str
    boxes: list
    keys: list
    top: float
    bottom: float
    left: float
    right: float


def detect_headers(page):
    found = []
    tables = page.find_tables({"snap_tolerance": 2, "join_tolerance": 3, "intersection_tolerance": 4})
    for table in tables:
        for row in table.rows:
            boxes = sorted(set(c for c in row.cells if c), key=lambda c: c[0])
            if len(boxes) < 4:
                continue
            texts = [text_in_box(page, box) for box in boxes]
            joined = normalized(" ".join(texts))
            kind = "rooms" if "этаж" in joined and "помещен" in joined else "spec"
            keys = [field_key(t, kind) for t in texts]
            expected = {1, 3, 4} if kind == "rooms" else {1, 5, 6}
            score = len(set(keys) & expected)
            if score < 3 or any(k is None for k in keys) or len(set(keys)) != len(keys):
                continue
            # A row containing the same merged header cell can occur more than once.
            header = Header(kind, boxes, keys, min(b[1] for b in boxes), max(b[3] for b in boxes),
                            boxes[0][0], boxes[-1][2])
            if header.bottom - header.top > page.height * 0.2:
                continue
            if not any(abs(h.top - header.top) < 3 and abs(h.left - header.left) < 3 for h in found):
                found.append(header)
    return sorted(found, key=lambda h: (h.top, h.left))


def is_number_row(texts):
    """Column-number row of GOST forms: 1 2 3 ... 9 (printed under the header, and alone on continuation sheets)."""
    values = [t.replace("\n", "").strip() for t in texts]
    return len(values) >= 5 and values == [str(i) for i in range(1, len(values) + 1)]


def detect_continuation_header(page, previous):
    """Continuation sheets (GOST form 6) have no header text, only the column-number row.
    Take the column geometry from that row and the field meaning from the previous sheet's header."""
    tables = page.find_tables({"snap_tolerance": 2, "join_tolerance": 3, "intersection_tolerance": 4})
    for table in tables:
        for row in table.rows:
            boxes = sorted(set(c for c in row.cells if c), key=lambda c: c[0])
            if len(boxes) < 5 or max(b[3] for b in boxes) - min(b[1] for b in boxes) > page.height * 0.2:
                continue
            texts = [text_in_box(page, box) for box in boxes]
            boxes = [b for b, t in zip(boxes, texts) if t]  # drop an empty spacer cell beside the form
            if not is_number_row([t for t in texts if t]):
                continue
            if previous is not None and len(previous.keys) == len(boxes):
                kind, keys = previous.kind, list(previous.keys)
            elif len(boxes) == 9:
                kind, keys = "spec", list(range(9))
            elif len(boxes) == 6:
                kind, keys = "rooms", list(range(6))
            else:
                continue
            return [Header(kind, boxes, keys, min(b[1] for b in boxes), max(b[3] for b in boxes),
                           boxes[0][0], boxes[-1][2])]
    return []


def row_boundaries(page, header, limit):
    """Use actual left-hand table dividers, excluding the right-hand title block."""
    first_width = header.boxes[0][2] - header.left
    boundaries = [header.bottom]
    for edge in page.edges:
        if edge.get("orientation") != "h":
            continue
        y = edge["top"]
        if not header.bottom - 2 <= y <= limit:
            continue
        if edge["x0"] <= header.left + 3 and edge["x1"] >= header.left + first_width * 0.9:
            boundaries.append(y)
    clustered = []
    for y in sorted(boundaries):
        if not clustered or y - clustered[-1] > 2:
            clustered.append(y)
    return clustered


def source_code(text):
    matches = re.findall(r"[А-ЯA-Z][А-Яа-яA-Za-z0-9_./–—-]{8,90}[-–—](?:СО|СП)(?![А-Яа-я])", text)
    return next((m.replace("–", "-").replace("—", "-") for m in matches if any(c.isdigit() for c in m)), "")


def extract_header_rows(page, header, next_top, source_name, page_number):
    limit = next_top - 1 if next_top is not None else page.bbox[3] - 3
    ys = row_boundaries(page, header, limit)
    rows = []
    warnings = []
    count = 6 if header.kind == "rooms" else 9
    for top, bottom in zip(ys, ys[1:]):
        if bottom - top < 2:
            continue
        cells = [""] * count
        for box, key in zip(header.boxes, header.keys):
            cells[key] = text_in_box(page, (box[0], top, box[2], bottom))
        if not any(cells):
            continue
        if is_number_row([c for c in cells if c]):
            continue  # printed column numbers are not data
        joined = normalized(" ".join(cells))
        if "листов" in joined or ("колуч" in joined and "подп" in joined) or "нормконтр" in joined:
            break
        # A divider below the body can bound a large blank region containing the stamp.
        # Never allow the stamp to become a schedule row.
        if bottom - top > page.height * 0.14 and ("формата3" in joined or "разработал" in joined or "спецификацияоборудования" in joined):
            break
        nonempty = [i for i, value in enumerate(cells) if value]
        section = header.kind == "spec" and len(nonempty) == 1 and nonempty[0] in (0, 1)
        middle = (top + bottom) / 2
        internal_edges = [edge for edge in page.edges if edge.get('orientation') == 'v'
                          and header.left + 3 < edge['x0'] < header.right - 3
                          and edge['top'] + 0.5 < middle < edge['bottom'] - 0.5]
        span = header.kind == 'spec' and not internal_edges
        if span:
            full_text = text_in_box(page, (header.left, top, header.right, bottom))
            cells = ['', full_text] + [''] * 7
            section = not normalized(full_text).startswith('примеч')
        if section:
            text = ' '.join(value for value in cells if value)
            cells = ["", text] + [""] * 7
        flags = []
        if any("\ufffd" in c or "(cid:" in c for c in cells):
            flags.append("Символы PDF требуют проверки")
        if not section and header.kind == "spec" and not cells[1] and (cells[5] or cells[6]):
            flags.append("Отсутствует наименование")
        numeric_keys = (4,) if header.kind == "rooms" else (6, 7)
        for key in numeric_keys:
            if cells[key] and not re.fullmatch(r"[+−-]?\d[\d \u202f]*(?:[.,]\d+)?", cells[key].replace("\n", "")):
                flags.append("Проверьте числовое поле")
        rows.append({"cells": cells, "section": section, "span": span, "flags": list(dict.fromkeys(flags)),
                     "source": source_name, "page": page_number, "top": round(top, 2)})
    return rows, warnings


def extract_document(data: bytes, name: str, progress=None):
    sections = []
    pages = []
    codes = []
    last_header = None
    try:
        pdf = pdfplumber.open(io.BytesIO(data))
    except Exception as exc:
        raise ValueError("Не удалось открыть PDF. Проверьте файл и пароль.") from exc
    with pdf:
        if len(pdf.pages) > 500:
            raise ValueError("В одном файле поддерживается до 500 страниц.")
        for page_number, page in enumerate(pdf.pages, 1):
            if progress:
                progress(page_number, len(pdf.pages))
            entry = {"file": name, "page": page_number, "rows": 0, "warnings": []}
            try:
                if not page.chars:
                    entry["warnings"].append("Нет текстового слоя. Выполните векторный экспорт из Revit.")
                    pages.append(entry)
                    continue
                code = source_code(page.extract_text() or "")
                if code and code not in codes:
                    codes.append(code)
                headers = detect_headers(page)
                if headers:
                    last_header = headers[-1]
                else:
                    headers = detect_continuation_header(page, last_header)
                if not headers:
                    entry["warnings"].append("Не найдена шапка спецификации. Страница требует ручной проверки.")
                for i, header in enumerate(headers):
                    # Tables alongside each other have independent vertical extents.
                    below = [h.top for h in headers[i + 1:] if h.top > header.bottom and h.left < header.right and h.right > header.left]
                    rows, warnings = extract_header_rows(page, header, min(below) if below else None, name, page_number)
                    entry["warnings"].extend(warnings)
                    entry["rows"] += len(rows)
                    if not rows:
                        continue
                    if sections and sections[-1]["kind"] == header.kind:
                        sections[-1]["rows"].extend(rows)
                    else:
                        sections.append({"kind": header.kind, "headers": SPEC_HEADERS if header.kind == "spec" else ROOM_HEADERS,
                                         "rows": rows, "title": "Спецификация" if header.kind == "spec" else "Ведомость по помещениям"})
                if headers and not entry["rows"]:
                    entry["warnings"].append("Шапка найдена, заполненные строки не обнаружены.")
            except Exception as exc:
                entry["warnings"].append("Ошибка чтения страницы. Проверьте её в исходном PDF.")
                entry["detail"] = str(exc)
            pages.append(entry)
            page.close()
    return {"sections": sections, "pages": pages, "codes": codes}
