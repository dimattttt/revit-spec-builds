'use strict';

// Browser-only bridge. PDF contents are transferred to an isolated local worker.
const localJobs = new Map();
let converterWorker = null;
let sourceURLs = [];
let resultURLs = [];

function makeWorker() {
  const worker = new Worker('converter-worker.js?v=stamp-1');
  worker.onmessage = event => {
    const message = event.data;
    const job = localJobs.get(message.id);
    if (!job) return;
    if (message.type === 'progress') job.progress = message.message;
    if (message.type === 'error') {
      job.state = 'error';
      job.error = message.message;
      if (message.fatal) {
        worker.terminate();
        converterWorker = null;
      }
    }
    if (message.type === 'done') {
      job.result = message.result;
      if (message.outputs) {
        for (const url of resultURLs) URL.revokeObjectURL(url);
        resultURLs = [];
        job.downloads = {};
        for (const [extension, bytes] of Object.entries(message.outputs)) {
          const mime = { pdf: 'application/pdf', xlsx: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
            docx: 'application/vnd.openxmlformats-officedocument.wordprocessingml.document' }[extension];
          const url = URL.createObjectURL(new Blob([bytes], { type: mime }));
          resultURLs.push(url);
          job.downloads[extension] = url;
        }
      }
      job.state = 'done';
    }
  };
  worker.onerror = event => {
    for (const job of localJobs.values()) {
      if (job.state === 'working') {
        job.state = 'error';
        job.error = 'Обработчик был остановлен браузером. Попробуйте PDF меньшего размера или обновите страницу.';
      }
    }
    worker.terminate();
    converterWorker = null;
  };
  return worker;
}

function startJob(action, payload, transfer = []) {
  const id = crypto.randomUUID();
  for (const [key, job] of localJobs) {
    if (localJobs.size > 10 && job.state !== 'working') localJobs.delete(key);
  }
  localJobs.set(id, { state: 'working', progress: 'Подготовка…' });
  converterWorker ||= makeWorker();
  converterWorker.postMessage({ id, action, ...payload }, transfer);
  return { job: id };
}

async function browserAPI(url, options = {}) {
  if (url === '/api/import') {
    const files = options.body.getAll('files');
    const inputs = await Promise.all(files.map(async file => ({ name: file.name, data: await file.arrayBuffer() })));
    for (const old of sourceURLs) URL.revokeObjectURL(old);
    sourceURLs = files.map(file => URL.createObjectURL(file));
    return startJob('import', { files: inputs }, inputs.map(file => file.data));
  }
  if (url === '/api/export') return startJob('export', { project: options.body });
  if (url.startsWith('/api/jobs/')) {
    const job = localJobs.get(url.split('/').at(-1));
    if (!job) throw new Error('Задание не найдено. Повторите обработку.');
    return job;
  }
  throw new Error('Неизвестная команда.');
}

function browserDownload(job, extension) {
  return localJobs.get(job)?.downloads?.[extension];
}

function originalPDF(index, page) {
  return sourceURLs[index] ? sourceURLs[index] + '#page=' + Math.max(1, page) : '';
}
