'use strict';
const $ = id => document.getElementById(id);
// Quick fields on the page mirror the title-block data kept by Stamp (stamp.js).
const quickFields = [...document.querySelectorAll('[data-stamp]')];
let files = [];
let project = {
  sections: [],
  pages: [],
  codes: []
};
let importJob = null;
let activeSection = 0;
let busy = false;
let undoRow = null;

function message(text, error = false) {
  const el = $(error ? 'error' : 'notice');
  el.replaceChildren(document.createTextNode(text));
  el.hidden = !text;
  if (error) el.scrollIntoView({
    behavior: 'smooth',
    block: 'nearest'
  });
}

function invalidate() {
  $('result').hidden = true;
}

function setBusy(value, title = '', detail = '') {
  busy = value;
  $('progress').hidden = !value;
  $('progress-title').textContent = title;
  $('progress-text').textContent = detail;
  $('import-button').disabled = value || !files.length;
  $('export-button').disabled = value;
  $('files').disabled = value;
  $('project-input').disabled = value;
  $('add-row').disabled = value;
  $('search').disabled = value;
  for (const input of quickFields) input.disabled = value;
  $('open-stamp').disabled = value;
  for (const element of document.querySelectorAll('#review-table textarea, #review-table select, #review-table button, #tabs button')) {
    element.disabled = value;
  }
}
async function api(url, options = {}) {
  return browserAPI(url, options);
}
async function waitJob(key, title) {
  for (;;) {
    const job = await api('/api/jobs/' + key);
    if (job.state === 'done') return job.result;
    if (job.state === 'error') throw Error(job.error || 'Не удалось обработать файл.');
    setBusy(true, title, job.progress);
    await new Promise(resolve => setTimeout(resolve, 450));
  }
}

function updateFiles() {
  const list = $('file-list');
  list.replaceChildren();
  files.forEach((file, index) => {
    const li = document.createElement('li');
    li.className = 'file-item';
    const name = document.createElement('span');
    name.className = 'filename';
    name.textContent = file.name;
    name.title = file.name;
    const size = document.createElement('span');
    size.className = 'file-size';
    size.textContent = (file.size / 1024 / 1024).toFixed(1) + ' МБ';
    li.append(name, size);
    for (const [label, delta, title] of [
        ['Выше', -1, 'Поднять файл'],
        ['Ниже', 1, 'Опустить файл'],
        ['×', 0, 'Удалить файл']
      ]) {
      const b = document.createElement('button');
      b.textContent = label;
      b.title = title;
      b.setAttribute('aria-label', title + ' ' + file.name);
      b.disabled = busy || delta < 0 && index === 0 || delta > 0 && index === files.length - 1;
      b.addEventListener('click', () => {
        if (busy) return;
        if (!delta) files.splice(index, 1);
        else [files[index], files[index + delta]] = [files[index + delta], files[index]];
        updateFiles();
      });
      li.append(b);
    }
    list.append(li);
  });
  $('file-count').textContent = files.length ? files.length + ' PDF' : '';
  $('import-button').disabled = busy || !files.length;
}

function addFiles(incoming) {
  if (busy) return;
  const next = [...files, ...incoming];
  if (next.some(file => !file.name.toLowerCase().endsWith('.pdf'))) return message('Выберите PDF, выгруженный из Revit.', true);
  if (next.length > 10) return message('Можно загрузить до 10 PDF за один раз.', true);
  if (next.reduce((sum, file) => sum + file.size, 0) > 120 * 1024 * 1024) return message('Суммарный размер файлов должен быть меньше 120 МБ.', true);
  files = next;
  message('', true);
  updateFiles();
}
$('files').addEventListener('change', event => {
  addFiles([...event.target.files]);
  event.target.value = '';
});
$('drop-zone').addEventListener('keydown', event => {
  if (event.key === 'Enter' || event.key === ' ') {
    event.preventDefault();
    $('files').click();
  }
});
for (const eventName of ['dragenter', 'dragover']) $('drop-zone').addEventListener(eventName, event => {
  event.preventDefault();
  $('drop-zone').classList.add('dragging');
});
for (const eventName of ['dragleave', 'drop']) $('drop-zone').addEventListener(eventName, event => {
  event.preventDefault();
  $('drop-zone').classList.remove('dragging');
});
$('drop-zone').addEventListener('drop', event => addFiles([...event.dataTransfer.files]));

$('import-button').addEventListener('click', async () => {
  if (busy) return;
  message('', true);
  message('');
  invalidate();
  setBusy(true, 'Чтение таблиц', 'Подготовка файлов в браузере…');
  try {
    const form = new FormData();
    files.forEach(file => form.append('files', file, file.name));
    const response = await api('/api/import', {
      method: 'POST',
      body: form
    });
    const result = await waitJob(response.job, 'Чтение таблиц');
    project = result;
    importJob = response.job;
    activeSection = 0;
    if (!Stamp.get().code && result.codes.length) Stamp.update('code', result.codes[0]);
    if (result.codes.length > 1) message('В исходниках найдены разные шифры. Укажите общий шифр в настройках штампа.');
    renderReview();
  } catch (error) {
    message(error.message, true);
  } finally {
    setBusy(false);
    updateFiles();
  }
});

function sourceLink(fileIndex, page, label) {
  const a = document.createElement('a');
  a.className = 'source-button';
  a.textContent = label || 'PDF · ' + page;
  a.target = '_blank';
  a.rel = 'noopener';
  a.href = originalPDF(fileIndex, page);
  // Desktop program: open the source PDF in the system viewer.
  a.addEventListener('click', event => {
    if (typeof window.desktopOpenSource === 'function') {
      event.preventDefault();
      window.desktopOpenSource(fileIndex, page);
    }
  });
  return a;
}

function renderWarnings() {
  const pages = project.pages || [];
  const flagged = pages.filter(page => page.warnings && page.warnings.length);
  $('warnings').hidden = !pages.length;
  $('warnings').classList.toggle('clean', !flagged.length);
  $('warnings-title').textContent = flagged.length ? 'Проверить страницы · ' + flagged.length : 'Исходные страницы · ' + pages.length;
  $('warnings').open = flagged.length > 0;
  $('warnings-list').replaceChildren();
  for (const page of pages) {
    const li = document.createElement('li');
    li.append(document.createTextNode(page.file + (page.page ? ' · стр. ' + page.page : '') + ' · ' + page.rows + ' строк' + (page.warnings?.length ? ' — ' + page.warnings.join(' ') : '')));
    if (importJob) li.append(document.createTextNode(' '), sourceLink(page.fileIndex, page.page, 'Открыть PDF'));
    $('warnings-list').append(li);
  }
}

function renderReview() {
  $('review').hidden = false;
  const sections = project.sections;
  const rows = sections.reduce((sum, s) => sum + s.rows.length, 0);
  const flagged = sections.reduce((sum, s) => sum + s.rows.filter(row => row.flags && row.flags.length).length, 0);
  $('summary').textContent = rows + ' строк · ' + (project.pages || []).length + ' исходных страниц' + (flagged ? ' · ' + flagged + ' строк требуют проверки' : '');
  renderWarnings();
  const tabs = $('tabs');
  tabs.replaceChildren();
  sections.forEach((section, index) => {
    const button = document.createElement('button');
    button.textContent = (section.kind === 'rooms' ? 'Ведомость помещений' : 'Спецификация') + ' · ' + section.rows.length;
    button.setAttribute('role', 'tab');
    button.setAttribute('aria-selected', index === activeSection ? 'true' : 'false');
    button.addEventListener('click', () => {
      activeSection = index;
      $('search').value = '';
      renderReview();
    });
    tabs.append(button);
  });
  $('empty-note').hidden = rows > 0;
  renderTable();
}

function renderTable() {
  const section = project.sections[activeSection];
  const head = $('review-table').tHead;
  const body = $('review-table').tBodies[0];
  head.replaceChildren();
  body.replaceChildren();
  if (!section) return;
  const widths = section.kind === 'rooms' ? [60, 60, 95, 430, 80, 300] : [55, 340, 230, 120, 170, 65, 70, 85, 165];
  const hr = document.createElement('tr');
  const control = document.createElement('th');
  control.textContent = 'Источник / тип';
  control.style.width = '115px';
  hr.append(control);
  section.headers.forEach((text, i) => {
    const th = document.createElement('th');
    th.textContent = text;
    th.style.width = widths[i] + 'px';
    hr.append(th);
  });
  head.append(hr);
  const query = $('search').value.toLocaleLowerCase('ru').trim();
  section.rows.forEach((row, index) => {
    if (query && !row.cells.join(' ').toLocaleLowerCase('ru').includes(query)) return;
    const tr = document.createElement('tr');
    tr.className = row.section ? 'section-row' : row.flags && row.flags.length ? 'flag-row' : '';
    const actions = document.createElement('td');
    const type = document.createElement('select');
    type.setAttribute('aria-label', 'Тип строки ' + (index + 1));
    const types = section.kind === 'rooms' ? [
      ['item', 'Позиция']
    ] : [
      ['item', 'Позиция'],
      ['section', 'Раздел'],
      ['span', 'Общая строка']
    ];
    types.forEach(([value, label]) => {
      const option = document.createElement('option');
      option.value = value;
      option.textContent = label;
      type.append(option);
    });
    type.value = row.section ? 'section' : row.span ? 'span' : 'item';
    type.addEventListener('change', () => {
      row.section = type.value === 'section';
      row.span = type.value !== 'item';
      invalidate();
      renderTable();
    });
    actions.append(type);
    const tools = document.createElement('div');
    tools.className = 'row-actions';
    if (importJob && row.page && Number.isInteger(row.fileIndex)) tools.append(sourceLink(row.fileIndex, row.page));
    else {
      const ref = document.createElement('span');
      ref.className = 'small muted';
      ref.textContent = 'Строка ' + (index + 1);
      tools.append(ref);
    }
    const remove = document.createElement('button');
    remove.className = 'delete-row';
    remove.textContent = '×';
    remove.title = 'Удалить строку';
    remove.setAttribute('aria-label', 'Удалить строку ' + (index + 1));
    remove.addEventListener('click', () => {
      undoRow = {
        section,
        index,
        row
      };
      section.rows.splice(index, 1);
      invalidate();
      renderReview();
      message('Строка удалена.');
      const undo = document.createElement('button');
      undo.className = 'text-button';
      undo.textContent = 'Вернуть';
      undo.onclick = () => {
        if (undoRow) {
          undoRow.section.rows.splice(undoRow.index, 0, undoRow.row);
          undoRow = null;
          renderReview();
          message('');
        }
      };
      $('notice').append(undo);
    });
    tools.append(remove);
    actions.append(tools);
    if (row.flags && row.flags.length) {
      const flag = document.createElement('button');
      flag.className = 'flag-button';
      flag.textContent = 'Проверить';
      flag.title = row.flags.join('. ') + ' · Нажмите после проверки';
      flag.onclick = () => {
        row.flags = [];
        renderReview();
      };
      actions.append(flag);
    }
    tr.append(actions);
    row.cells.forEach((value, col) => {
      const td = document.createElement('td');
      const input = document.createElement('textarea');
      input.value = value;
      input.rows = Math.min(9, Math.max(1, value.split('\n').length));
      input.maxLength = 32000;
      input.setAttribute('aria-label', section.headers[col] + ' · строка ' + (index + 1));
      input.addEventListener('input', () => {
        row.cells[col] = input.value;
        input.style.height = 'auto';
        input.style.height = Math.min(Math.max(input.scrollHeight, 29), 200) + 'px';
        invalidate();
      });
      td.append(input);
      tr.append(td);
    });
    body.append(tr);
  });
  for (const input of body.querySelectorAll('textarea')) {
    input.style.height = 'auto';
    input.style.height = Math.min(Math.max(input.scrollHeight, 29), 200) + 'px';
  }
}
$('search').addEventListener('input', renderTable);
$('add-row').addEventListener('click', () => {
  if (!project.sections.length) project.sections.push({
    kind: 'spec',
    headers: ['Поз.', 'Наименование и техническая характеристика', 'Тип, марка, обозначение документа, опросного листа', 'Код продукции', 'Поставщик', 'Ед. измерения', 'Кол.', 'Масса 1 ед., кг', 'Примечание'],
    rows: []
  });
  const section = project.sections[activeSection];
  section.rows.push({
    cells: Array(section.kind === 'rooms' ? 6 : 9).fill(''),
    section: false,
    span: false,
    source: '',
    page: 0,
    flags: []
  });
  invalidate();
  $('search').value = '';
  renderReview();
  $('table-scroll').scrollTop = $('table-scroll').scrollHeight;
});

function projectData() {
  return {
    version: 1,
    sections: project.sections,
    pages: project.pages || [],
    codes: project.codes || [],
    stampVersion: 2,
    settings: Stamp.exportable(Stamp.get())
  };
}

function syncStamp(data, changedKey) {
  for (const input of quickFields) {
    const key = input.dataset.stamp;
    if (key !== changedKey && input.value !== (data[key] ?? '')) input.value = data[key] ?? '';
  }
  $('stamp-summary').textContent = Stamp.summary(data);
  invalidate();
}
Stamp.init();
Stamp.onChange(syncStamp);
syncStamp(Stamp.get());
$('result').hidden = true;
for (const input of quickFields) input.addEventListener('input', () => {
  let value = input.value;
  if (input.dataset.stamp === 'title' && !value.trim()) value = '';
  Stamp.update(input.dataset.stamp, value);
});
$('export-button').addEventListener('click', async () => {
  if (busy) return;
  const data = projectData();
  if (!data.sections.some(section => section.rows.length)) return message('Добавьте строки для сохранения.', true);
  message('', true);
  invalidate();
  setBusy(true, 'Создание файлов', 'Подготовка листов А3…');
  try {
    const response = await api('/api/export', {
      method: 'POST',
      headers: {
        'Content-Type': 'application/json'
      },
      body: JSON.stringify(data)
    });
    const result = await waitJob(response.job, 'Создание файлов');
    lastExport = { job: response.job, filename: result.filename };
    $('download-excel').href = browserDownload(response.job, 'xlsx');
    $('download-excel').download = result.filename + ' — А3.xlsx';
    $('download-pdf').href = browserDownload(response.job, 'pdf');
    $('download-pdf').download = result.filename + ' — А3.pdf';
    $('download-word').href = browserDownload(response.job, 'docx');
    $('download-word').download = result.filename + ' — А3.docx';
    $('result-description').textContent = result.pages + ' листов А3 · ' + result.rows + ' исходных строк · общий штамп и сквозная нумерация';
    $('result').hidden = false;
    $('result').scrollIntoView({
      behavior: 'smooth',
      block: 'nearest'
    });
  } catch (error) {
    message(error.message, true);
  } finally {
    setBusy(false);
  }
});
let lastExport = null;
// Desktop program: save results through the system «Сохранить как» dialog.
for (const [id, ext] of [['download-excel', 'xlsx'], ['download-word', 'docx'], ['download-pdf', 'pdf']]) {
  $(id).addEventListener('click', event => {
    if (typeof window.desktopSaveResult !== 'function' || !lastExport) return;
    event.preventDefault();
    window.desktopSaveResult(lastExport.job, ext, $(id).download);
  });
}
$('save-project').addEventListener('click', () => {
  if (typeof window.desktopSaveText === 'function') {
    window.desktopSaveText('Спецификация — проект.json', JSON.stringify(projectData(), null, 2));
    return;
  }
  const blob = new Blob([JSON.stringify(projectData(), null, 2)], {
    type: 'application/json'
  });
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  a.href = url;
  a.download = 'Спецификация — проект.json';
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
});
$('project-input').addEventListener('change', async event => {
  const file = event.target.files[0];
  if (!file) return;
  if (file.size > 20 * 1024 * 1024) return message('Файл проекта слишком большой.', true);
  try {
    const data = JSON.parse(await file.text());
    if (![1, 2].includes(data.version) || !Array.isArray(data.sections) || data.sections.some(section => !['spec', 'rooms'].includes(section.kind) || !Array.isArray(section.headers) || !Array.isArray(section.rows) || section.rows.some(row => !Array.isArray(row.cells) || row.cells.length !== (section.kind === 'spec' ? 9 : 6) || row.cells.some(value => typeof value !== 'string')))) throw Error('Неизвестный формат проекта.');
    project = data;
    importJob = null;
    activeSection = 0;
    invalidate();
    Stamp.set(Stamp.migrate(data.settings || {}));
    renderReview();
    message('Проект открыт. Для сверки исходных страниц загрузите PDF заново.');
  } catch (error) {
    message(error.message, true);
  }
  event.target.value = '';
});
$('help-button').addEventListener('click', () => $('help-dialog').showModal());
$('close-help').addEventListener('click', () => $('help-dialog').close());
