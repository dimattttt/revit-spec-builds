'use strict';

const runtimeURL = 'https://cdn.jsdelivr.net/pyodide/v0.27.7/full/';
let runtimePromise;
let ready = false;

function progress(id, message) {
  self.postMessage({ id, type: 'progress', message });
}

async function checkedFetch(path) {
  const response = await fetch(new URL(path, self.location.href), { cache: 'no-cache' });
  if (!response.ok) throw new Error('Не удалось загрузить компонент программы. HTTP ' + response.status);
  return response;
}

async function initialize(id) {
  if (runtimePromise) return runtimePromise;
  runtimePromise = (async () => {
    progress(id, 'Первый запуск · загрузка компонентов конвертера…');
    importScripts(runtimeURL + 'pyodide.js');
    const python = await loadPyodide({ indexURL: runtimeURL });
    progress(id, 'Подготовка чтения PDF и шрифтов…');
    await python.loadPackage(['micropip', 'Pillow', 'cryptography', 'charset-normalizer']);
    const wheels = [
      'pdfminer_six-20251230-py3-none-any.whl',
      'pdfplumber-0.11.9-py3-none-any.whl',
      'reportlab-4.4.9-py3-none-any.whl',
    ].map(name => new URL('vendor/' + name, self.location.href).href);
    python.globals.set('wheel_urls_json', JSON.stringify(wheels));
    await python.runPythonAsync(`
import json, micropip
await micropip.install(json.loads(wheel_urls_json), deps=False)
`);
    python.FS.mkdirTree('/app/assets/fonts');
    const resources = [
      ['python/parser.py', '/app/parser.py'],
      ['python/layout.py', '/app/layout.py'],
      ['python/exporters.py', '/app/exporters.py'],
      ['python/word_exporter.py', '/app/word_exporter.py'],
      ['python/bridge.py', '/app/bridge.py'],
      ['assets/template.xlsx', '/app/assets/template.xlsx'],
      ['assets/grid.json', '/app/assets/grid.json'],
      ['assets/fonts/RobotoCondensed-Regular.ttf', '/app/assets/fonts/RobotoCondensed-Regular.ttf'],
      ['assets/fonts/RobotoCondensed-Bold.ttf', '/app/assets/fonts/RobotoCondensed-Bold.ttf'],
    ];
    await Promise.all(resources.map(async ([url, path]) => {
      const response = await checkedFetch(url);
      python.FS.writeFile(path, new Uint8Array(await response.arrayBuffer()));
    }));
    await python.runPythonAsync(`
import sys
sys.path.insert(0, '/app')
from bridge import import_documents, export_document
`);
    ready = true;
    return python;
  })();
  return runtimePromise;
}

self.onmessage = async event => {
  const { id, action } = event.data;
  try {
    const python = await initialize(id);
    python.globals.set('report_progress', message => progress(id, message));
    if (action === 'import') {
      const files = event.data.files.map((file, index) => {
        const path = '/app/input-' + index + '.pdf';
        python.FS.writeFile(path, new Uint8Array(file.data));
        return { name: file.name, path };
      });
      python.globals.set('input_json', JSON.stringify(files));
      const result = JSON.parse(await python.runPythonAsync('import_documents(json.loads(input_json), report_progress)'));
      self.postMessage({ id, type: 'done', result });
    } else if (action === 'export') {
      python.globals.set('input_json', event.data.project);
      const result = JSON.parse(await python.runPythonAsync('export_document(json.loads(input_json), report_progress)'));
      const xlsx = python.FS.readFile('/app/result.xlsx').slice().buffer;
      const pdf = python.FS.readFile('/app/result.pdf').slice().buffer;
      const docx = python.FS.readFile('/app/result.docx').slice().buffer;
      python.FS.unlink('/app/result.xlsx');
      python.FS.unlink('/app/result.pdf');
      python.FS.unlink('/app/result.docx');
      self.postMessage({ id, type: 'done', result, outputs: { xlsx, pdf, docx } }, [xlsx, pdf, docx]);
    } else {
      throw new Error('Неизвестная команда обработки.');
    }
  } catch (error) {
    console.error('Conversion failed', error);
    const lines = String(error.message || error).split('\n').filter(Boolean);
    const detail = lines.at(-1) || 'Ошибка обработки';
    self.postMessage({ id, type: 'error', fatal: !ready,
      message: ready ? detail : 'Не удалось загрузить компоненты конвертера. Проверьте интернет и повторите. ' + detail });
  }
};
