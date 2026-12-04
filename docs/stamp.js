'use strict';
// Title block (основная надпись) data: model, storage, dialog and preview.
const Stamp = (() => {
  const STORAGE_KEY = 'revitSpec.stamp.v2';
  const DEFAULT_TITLE = 'Спецификация оборудования, изделий и материалов';
  const DEFAULT_ROLES = ['Разработал', 'Проверил', '', 'Норм. контр.', 'ГИП'];
  const ROLE_OPTIONS = ['Разраб.', 'Разработал', 'Пров.', 'Проверил', 'Т.контр.', 'Н.контр.', 'Норм. контр.', 'ГИП', 'ГАП', 'Утв.', 'Нач. отд.', 'Гл. спец.', 'Исполн.'];
  const LEGACY = { author: 'name1', checker: 'name2', norm: 'name4', gip: 'name5', date: 'sdate1' };
  const CHANGE_FIELDS = ['izm', 'kol', 'list', 'doc', 'podp', 'date'];
  const CHANGE_LABELS = ['Изм.', 'Кол. уч.', 'Лист', '№ док.', 'Подп.', 'Дата'];
  const KEYS = ['code', 'object', 'title', 'stage', 'organization', 'pageStart', 'total', 'sideMode', 'inv', 'invSign', 'vzam', 'contSheets'];
  for (let i = 1; i <= 5; i++) KEYS.push('role' + i, 'name' + i, 'sdate' + i);
  for (const prefix of ['c', 'k']) for (const row of [1, 2]) for (const field of CHANGE_FIELDS) KEYS.push(`${prefix}${row}_${field}`);

  function defaults() {
    const data = Object.fromEntries(KEYS.map(key => [key, '']));
    data.title = DEFAULT_TITLE;
    data.stage = 'П';
    data.sideMode = 'off';
    DEFAULT_ROLES.forEach((role, i) => { data['role' + (i + 1)] = role; });
    return data;
  }

  // Accepts settings of any version (v1: author/checker/norm/gip/date) and returns a full v2 object.
  function migrate(raw) {
    const data = defaults();
    if (!raw || typeof raw !== 'object') return data;
    const source = { ...raw };
    for (const [old, key] of Object.entries(LEGACY)) if (source[key] === undefined && source[old] !== undefined) source[key] = source[old];
    for (const key of KEYS) {
      if (source[key] === undefined || source[key] === null) continue;
      data[key] = String(source[key]);
    }
    if (!['off', 'first', 'all'].includes(data.sideMode)) data.sideMode = 'off';
    if (data.pageStart === '1') data.pageStart = '';
    return data;
  }

  // Settings sent to the converter and saved in the project; legacy keys keep older versions readable.
  function exportable(data) {
    const result = {};
    for (const key of KEYS) result[key] = data[key] ?? '';
    for (const [old, key] of Object.entries(LEGACY)) result[old] = result[key];
    return result;
  }

  function load() {
    try {
      const saved = localStorage.getItem(STORAGE_KEY);
      if (saved) return migrate(JSON.parse(saved));
    } catch (error) { /* storage unavailable or damaged */ }
    return defaults();
  }

  function save(data) {
    try { localStorage.setItem(STORAGE_KEY, JSON.stringify(exportable(data))); } catch (error) { /* private mode */ }
  }

  function validate(data) {
    const start = String(data.pageStart || '').trim();
    if (start && !(/^\d+$/.test(start) && +start >= 1 && +start <= 9999)) return ['pageStart', 'Номер первого листа — целое число от 1 до 9999.'];
    const total = String(data.total || '').trim();
    if (total && !(/^\d+$/.test(total) && +total >= 1)) return ['total', '«Листов» — целое число или пусто для автоподсчёта.'];
    const sheets = String(data.contSheets || '').replace(/\s/g, '').replace(/[–—]/g, '-').replace(/;/g, ',');
    if (sheets && !/^(все|all|\*)$/i.test(sheets) && !/^\d+(-\d+)?(,\d+(-\d+)?)*,?$/.test(sheets)) return ['contSheets', 'Листы для изменений укажите так: 2, 4-6 — или оставьте пустым (все листы).'];
    for (const key of KEYS) if (String(data[key] ?? '').length > (['object', 'title', 'organization'].includes(key) ? 500 : 250)) return [key, 'Слишком длинное значение.'];
    return null;
  }

  function signedCount(data) {
    let n = 0;
    for (let i = 1; i <= 5; i++) if (data['name' + i]) n++;
    return n;
  }

  function summary(data) {
    const parts = [];
    const names = [];
    for (let i = 1; i <= 5; i++) if (data['name' + i]) names.push((data['role' + i] || '—') + ' ' + data['name' + i]);
    parts.push(names.length ? 'Подписи: ' + names.join(', ') : 'Подписи не заполнены');
    const changes = ['c1', 'c2'].filter(p => CHANGE_FIELDS.some(f => data[`${p}_${f}`])).length;
    const contChanges = ['k1', 'k2'].filter(p => CHANGE_FIELDS.some(f => data[`${p}_${f}`])).length;
    if (changes || contChanges) parts.push('изменений: ' + changes + (contChanges ? ' + ' + contChanges + ' на продолжениях' : ''));
    if (data.object) parts.push('объект указан');
    if (data.pageStart && data.pageStart !== '1') parts.push('первый лист № ' + data.pageStart);
    if (data.total) parts.push('листов: ' + data.total);
    if (data.sideMode !== 'off') parts.push('боковые графы: ' + (data.sideMode === 'all' ? 'все листы' : 'первый лист'));
    return parts.join(' · ');
  }

  // ---------- Dialog ----------
  let state = load();
  let draft = null;
  let previewMode = 'first';
  const listeners = [];
  const el = id => document.getElementById(id);

  function makeInput(field, label, attrs = {}) {
    const input = document.createElement('input');
    input.dataset.field = field;
    input.setAttribute('aria-label', label);
    input.maxLength = 250;
    input.autocomplete = 'off';
    for (const [k, v] of Object.entries(attrs)) input.setAttribute(k, v);
    return input;
  }

  function buildRows() {
    const signs = el('sign-rows');
    for (let i = 1; i <= 5; i++) {
      const tr = document.createElement('tr');
      const role = makeInput('role' + i, `Графа подписи, строка ${i}`, { list: 'role-options', placeholder: '—' });
      const name = makeInput('name' + i, `Фамилия, строка ${i}`);
      const date = makeInput('sdate' + i, `Дата подписи, строка ${i}`, { placeholder: 'ММ.ГГ', class: 'short' });
      for (const input of [role, name, date]) { const td = document.createElement('td'); td.append(input); tr.append(td); }
      signs.append(tr);
    }
    const options = document.createElement('datalist');
    options.id = 'role-options';
    for (const value of ROLE_OPTIONS) { const o = document.createElement('option'); o.value = value; options.append(o); }
    signs.closest('fieldset').append(options);
    for (const prefix of ['c', 'k']) {
      const body = el('change-rows-' + prefix);
      // Displayed in the same order as printed: the second change above the first.
      for (const row of [2, 1]) {
        const tr = document.createElement('tr');
        const th = document.createElement('th');
        th.scope = 'row';
        th.textContent = row === 1 ? '1-я (нижняя)' : '2-я (верхняя)';
        tr.append(th);
        CHANGE_FIELDS.forEach((field, i) => {
          const td = document.createElement('td');
          td.append(makeInput(`${prefix}${row}_${field}`, `${CHANGE_LABELS[i]}, ${row}-я строка изменений ${prefix === 'c' ? 'первого листа' : 'листов-продолжений'}`, field === 'date' ? { placeholder: 'ММ.ГГ' } : {}));
          tr.append(td);
        });
        body.append(tr);
      }
    }
  }

  function fields() {
    return el('stamp-form').querySelectorAll('[data-field]');
  }

  function fillForm(data) {
    for (const input of fields()) input.value = data[input.dataset.field] ?? '';
  }

  function readForm() {
    const data = { ...draft };
    for (const input of fields()) data[input.dataset.field] = input.value.trim ? input.value.trim() : input.value;
    if (!data.title) data.title = DEFAULT_TITLE;
    return data;
  }

  function showError(text, field) {
    el('stamp-error').textContent = text || '';
    el('stamp-error').hidden = !text;
    for (const input of fields()) input.removeAttribute('aria-invalid');
    if (field) {
      const input = el('stamp-form').querySelector(`[data-field="${field}"]`);
      if (input) { input.setAttribute('aria-invalid', 'true'); input.focus(); }
    }
  }

  let opener = null;
  function open() {
    draft = { ...state };
    fillForm(draft);
    showError('');
    renderPreview();
    opener = document.activeElement;
    el('stamp-dialog').showModal();
    el('stamp-form').querySelector('[data-field="code"]').focus();
  }

  function close() {
    el('stamp-dialog').close();
    if (opener && opener.focus) opener.focus();
  }

  function apply() {
    const data = readForm();
    const problem = validate(data);
    if (problem) return showError(problem[1], problem[0]);
    set(data);
    close();
  }

  function set(data) {
    state = migrate(data);
    save(state);
    for (const fn of listeners) fn(state);
  }

  // ---------- Preview (geometry in mm, origin at the stamp's top-left corner incl. side graphs) ----------
  const NS = 'http://www.w3.org/2000/svg';
  function renderPreview() {
    const svg = el('stamp-preview');
    if (!svg) return;
    const d = readForm();
    svg.replaceChildren();
    const first = previewMode === 'first';
    const top = first ? 0 : 25; // stamp occupies y 252..292 (first) or 277..292 (continuation)
    const ox = 16; // room for the side graphs on the left
    svg.setAttribute('viewBox', first ? '0 0 203 42' : '0 25 203 17');
    const line = (x0, y0, x1, y1, thick) => {
      const l = document.createElementNS(NS, 'line');
      l.setAttribute('x1', x0 + ox); l.setAttribute('y1', y0 + 1); l.setAttribute('x2', x1 + ox); l.setAttribute('y2', y1 + 1);
      l.setAttribute('stroke', '#1d302c'); l.setAttribute('stroke-width', thick ? 0.5 : 0.2);
      svg.append(l);
    };
    const text = (x0, y0, x1, y1, value, size, align = 'center', vertical = false) => {
      if (!value) return;
      const t = document.createElementNS(NS, 'text');
      const width = (vertical ? y1 - y0 : x1 - x0) - 1;
      const height = (vertical ? x1 - x0 : y1 - y0) - 0.6;
      // Rough fit like the exporters: wrap words, shrink until the block fits.
      const wrapAt = fs => {
        const out = [];
        for (const paragraph of String(value).split('\n')) {
          let line = '';
          for (const word of paragraph.split(/\s+/).filter(Boolean)) {
            const next = line ? line + ' ' + word : word;
            if (next.length * fs * 0.47 <= width || !line) line = next; else { out.push(line); line = word; }
          }
          out.push(line);
        }
        return out;
      };
      let fs = size, lines = wrapAt(fs);
      while (fs > 1 && (lines.length * fs * 1.2 > height || Math.max(...lines.map(l => l.length)) * fs * 0.47 > width)) {
        fs -= 0.1;
        lines = wrapAt(fs);
      }
      t.setAttribute('font-size', fs.toFixed(2));
      t.setAttribute('font-family', '"Roboto Condensed", "Arial Narrow", sans-serif');
      t.setAttribute('fill', '#1d302c');
      const cx = (x0 + x1) / 2 + ox, cy = (y0 + y1) / 2 + 1;
      if (vertical) t.setAttribute('transform', `rotate(-90 ${cx} ${cy})`);
      t.setAttribute('text-anchor', align === 'left' && !vertical ? 'start' : 'middle');
      const x = align === 'left' && !vertical ? x0 + ox + 0.6 : cx;
      lines.forEach((s, i) => {
        const span = document.createElementNS(NS, 'tspan');
        span.setAttribute('x', x);
        span.setAttribute('y', cy + (i - (lines.length - 1) / 2) * fs * 1.2 + fs * 0.35);
        span.textContent = s;
        t.append(span);
      });
      svg.append(t);
    };
    const X = x => x - 230; // template x in mm -> stamp-local x
    const Y = y => y - 252;
    const t0 = top;
    // outline
    line(X(230), Y(252) + t0, X(415), Y(252) + t0, true);
    line(X(230), Y(292), X(415), Y(292), true);
    line(X(230), Y(252) + t0, X(230), Y(292), true);
    line(X(415), Y(252) + t0, X(415), Y(292), true);
    line(X(295), Y(252) + t0, X(295), Y(292), true);
    const sx = [230, 240, 250, 260, 270, 285, 295];
    const prefix = first ? 'c' : 'k';
    const fieldsOf = ['izm', 'kol', 'list', 'doc', 'podp', 'date'];
    const yTop = 252 + t0;
    for (const x of sx.slice(1, -1)) line(X(x), Y(yTop), X(x), Y(yTop + 15));
    for (const y of [yTop + 5, yTop + 10, yTop + 15]) line(X(230), Y(y), X(295), Y(y));
    const sheets = parseSheets(d.contSheets);
    const showCont = first || sheets === null || sheets.size > 0;
    sx.slice(0, -1).forEach((x, i) => {
      text(X(x), Y(yTop + 10), X(sx[i + 1]), Y(yTop + 15), CHANGE_LABELS[i], 2.2);
      if (showCont) {
        text(X(x), Y(yTop + 5), X(sx[i + 1]), Y(yTop + 10), d[`${prefix}1_${fieldsOf[i]}`], 2.2);
        text(X(x), Y(yTop), X(sx[i + 1]), Y(yTop + 5), d[`${prefix}2_${fieldsOf[i]}`], 2.2);
      }
    });
    if (first) {
      text(X(295), Y(252), X(415), Y(267), d.code, 4.4);
      line(X(295), Y(267), X(415), Y(267), true);
      const cx = [230, 250, 270, 285, 295];
      for (const x of cx.slice(1, -1)) line(X(x), Y(267), X(x), Y(292));
      for (let i = 0; i < 5; i++) {
        if (i) line(X(230), Y(267 + i * 5), X(295), Y(267 + i * 5));
        text(X(230), Y(267 + i * 5), X(250), Y(272 + i * 5), d['role' + (i + 1)], 2.5, 'left');
        text(X(250), Y(267 + i * 5), X(270), Y(272 + i * 5), d['name' + (i + 1)], 2.5, 'left');
        text(X(285), Y(267 + i * 5), X(295), Y(272 + i * 5), d['sdate' + (i + 1)], 2.5);
      }
      line(X(365), Y(267), X(365), Y(292), true);
      text(X(295), Y(267), X(365), Y(292), [d.object, d.title].filter(Boolean).join('\n'), 3.4);
      for (const x of [380, 395]) line(X(x), Y(267), X(x), Y(277));
      for (const y of [272, 277]) line(X(365), Y(y), X(415), Y(y));
      const rx = [365, 380, 395, 415];
      ['Стадия', 'Лист', 'Листов'].forEach((label, i) => {
        text(X(rx[i]), Y(267), X(rx[i + 1]), Y(272), label, 2.8);
        text(X(rx[i]), Y(272), X(rx[i + 1]), Y(277), [d.stage, d.pageStart || '1', d.total || 'авто'][i], 3);
      });
      text(X(365), Y(277), X(415), Y(292), d.organization, 3.4);
    } else {
      line(X(405), Y(277), X(405), Y(292), true);
      line(X(405), Y(284), X(415), Y(284));
      text(X(295), Y(277), X(405), Y(292), d.code, 4.4);
      text(X(405), Y(277), X(415), Y(284), 'Лист', 2.8);
      text(X(405), Y(284), X(415), Y(292), String((+d.pageStart || 1) + 1), 3.4);
    }
    const sideOn = d.sideMode === 'all' || (d.sideMode === 'first' && first);
    if (sideOn) {
      // Graphs 19-21 sit on the binding margin at the left page edge (x 8..20 mm);
      // the preview shows their lower part next to the stamp, separated by a gap.
      const a = -ox, b = -ox + 5, c = -ox + 12;
      const yTopSide = first ? 252 : 277;
      line(a, Y(yTopSide), a, Y(292), true); line(b, Y(yTopSide), b, Y(292), true); line(c, Y(yTopSide), c, Y(292), true);
      line(a, Y(292), c, Y(292), true); line(a, Y(267), c, Y(267), true);
      text(a, Y(267), b, Y(292), 'Инв. № подл.', 2.2, 'center', true);
      text(b, Y(267), c, Y(292), d.inv, 2.6, 'center', true);
      if (first) {
        text(a, Y(252), b, Y(267), 'Подп. и дата', 2.2, 'center', true);
        text(b, Y(252), c, Y(267), d.invSign, 2.6, 'center', true);
      }
      text(c, Y(first ? 270 : 283), 0, Y(first ? 274 : 287), '…', 3);
    }
  }

  function parseSheets(text) {
    const value = String(text || '').replace(/\s/g, '').replace(/[–—]/g, '-');
    if (!value || /^(все|all|\*)$/i.test(value)) return null;
    const set = new Set();
    for (const part of value.split(/[,;]/).filter(Boolean)) {
      const [a, b] = part.split('-').map(Number);
      if (Number.isInteger(a)) for (let n = a; n <= (Number.isInteger(b) ? b : a) && n - a < 10000; n++) set.add(n);
    }
    return set;
  }

  function init() {
    buildRows();
    el('open-stamp').addEventListener('click', open);
    el('stamp-cancel').addEventListener('click', close);
    el('stamp-close').addEventListener('click', close);
    el('stamp-dialog').addEventListener('cancel', event => { event.preventDefault(); close(); }); // Esc
    el('stamp-form').addEventListener('submit', event => { event.preventDefault(); apply(); });
    el('stamp-form').addEventListener('input', () => { showError(''); renderPreview(); });
    el('stamp-form').addEventListener('change', renderPreview);
    el('stamp-reset').addEventListener('click', () => {
      if (!confirm('Очистить все графы штампа? Изменения применятся после «Сохранить».')) return;
      draft = defaults();
      fillForm(draft);
      renderPreview();
    });
    el('fill-dates').addEventListener('click', () => {
      const form = el('stamp-form');
      let date = '';
      for (let i = 1; i <= 5 && !date; i++) date = form.querySelector(`[data-field="sdate${i}"]`).value.trim();
      if (!date) {
        const now = new Date();
        date = String(now.getMonth() + 1).padStart(2, '0') + '.' + String(now.getFullYear()).slice(-2);
      }
      for (let i = 1; i <= 5; i++) {
        const name = form.querySelector(`[data-field="name${i}"]`).value.trim();
        if (name) form.querySelector(`[data-field="sdate${i}"]`).value = date;
      }
      renderPreview();
    });
    for (const button of document.querySelectorAll('[data-preview]')) button.addEventListener('click', () => {
      previewMode = button.dataset.preview;
      for (const b of document.querySelectorAll('[data-preview]')) b.setAttribute('aria-pressed', String(b === button));
      renderPreview();
    });
  }

  return {
    init, open, close, migrate, exportable, defaults, summary, validate,
    get: () => ({ ...state }),
    set,
    update(key, value) { state = { ...state, [key]: value }; save(state); for (const fn of listeners) fn(state, key); },
    onChange(fn) { listeners.push(fn); },
    signedCount,
  };
})();
