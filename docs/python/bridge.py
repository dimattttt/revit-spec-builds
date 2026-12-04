"""Browser-facing conversion entry points. Input PDFs remain in the worker."""

import json
from pathlib import Path

from parser import extract_document
from layout import prepare_pages, validate_project
from exporters import build_xlsx, build_pdf
from word_exporter import build_docx


def import_documents(files, progress):
    result = {'sections': [], 'pages': [], 'codes': [], 'files': [f['name'] for f in files]}
    for index, file in enumerate(files):
        name = file['name']
        try:
            def page_progress(current, total):
                progress(f'{name} · страница {current} из {total}')
            extracted = extract_document(Path(file['path']).read_bytes(), name, page_progress)
            for page in extracted['pages']:
                page['fileIndex'] = index
            for section in extracted['sections']:
                for row in section['rows']:
                    row['fileIndex'] = index
                if result['sections'] and result['sections'][-1]['kind'] == section['kind']:
                    result['sections'][-1]['rows'].extend(section['rows'])
                else:
                    result['sections'].append(section)
            result['pages'].extend(extracted['pages'])
            result['codes'].extend(code for code in extracted['codes'] if code not in result['codes'])
        except Exception as exc:
            result['pages'].append({'file': name, 'fileIndex': index, 'page': 0, 'rows': 0, 'warnings': [str(exc)]})
        finally:
            Path(file['path']).unlink(missing_ok=True)
    return json.dumps(result, ensure_ascii=False)


def export_document(project, progress, out_dir='/app'):
    out = Path(out_dir)
    sections, settings = validate_project(project)
    progress('Разбивка на листы А3…')
    pages = prepare_pages(sections)
    progress(f'Создание Excel · листов А3 — {len(pages)}…')
    (out / 'result.xlsx').write_bytes(build_xlsx(pages, settings))
    progress('Создание контрольного PDF…')
    (out / 'result.pdf').write_bytes(build_pdf(pages, settings))
    progress('Создание Word с колонтитулами…')
    (out / 'result.docx').write_bytes(build_docx(pages, settings))
    name = settings.get('code') or 'Спецификация'
    name = ''.join(c if c.isalnum() or c in '-_. ' else '-' for c in name).strip(' .')[:100]
    return json.dumps({'pages': len(pages), 'rows': sum(len(s['rows']) for s in sections),
                       'filename': name or 'Спецификация'}, ensure_ascii=False)
