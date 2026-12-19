// Runs apps-script/Format.gs (with FormatStyle.gs and Code.gs) in a vm against an in-memory spreadsheet.
// stdin: JSON {"tabs": {"jobs": [[...row...]], "control": [[k, v]], "queue": [...], "answers": [...], "sent": [...]},
//             "runs": 2, "tz": -3}. A tab left out of `tabs` does not exist; `jobs` rows are full 29-column rows. The header
//             row of each tab is written the way Code.gs does it (COLUMNS, CONTROL_COLUMNS, ...).
// stdout: JSON {"runs": [state after each restyle()], "writes": [every value/formula/note write], "logs": [...],
//               "classes": FORMAT_CLASS, "style": {the FORMAT_*_CLASS maps}, "error": null | "message"}.
// The fake is strict on purpose: calling a method that is not in gs_api_surface.json (the real method names of each Apps
// Script object, captured from the live runtime) throws, so a typo cannot pass here and fail in the real sheet.
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');

const dir = path.join(__dirname, '..', '..', 'apps-script');
const surface = JSON.parse(fs.readFileSync(path.join(__dirname, 'gs_api_surface.json'), 'utf8'));
const input = JSON.parse(fs.readFileSync(0, 'utf8'));
const tzHours = input.tz === undefined ? -3 : input.tz;

const writes = [];
const logs = [];
let run = 0;

function colLetter(n) { let s = ''; while (n > 0) { const m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); } return s; }
function colNumber(s) { let n = 0; for (const ch of s) n = n * 26 + ch.charCodeAt(0) - 64; return n; }
function a1(r, c, nr, nc) { const one = colLetter(c) + r; return nr * nc === 1 ? one : one + ':' + colLetter(c + nc - 1) + (r + nr - 1); }
function parseA1(text) {
  const m = /^([A-Z]+)(\d+)(?::([A-Z]+)(\d+))?$/.exec(text);
  if (!m) throw new Error('bad A1 ' + text);
  const c1 = colNumber(m[1]), r1 = Number(m[2]);
  const c2 = m[3] ? colNumber(m[3]) : c1, r2 = m[4] ? Number(m[4]) : r1;
  return [r1, c1, r2 - r1 + 1, c2 - c1 + 1];
}

/** Wraps an object so any method of the real API that the fake does not implement is a recorded no-op, and anything else throws. */
function strict(obj, type) {
  const names = new Set(surface[type] || []);
  const proxy = new Proxy(obj, {
    get(target, prop, receiver) {
      if (prop in target || typeof prop === 'symbol') return Reflect.get(target, prop, receiver);
      if (prop === 'then' || prop === 'toJSON') return undefined;
      if (names.has(prop)) return function () { return receiver; };
      throw new TypeError(type + '.' + String(prop) + ' is not a method of the real Apps Script ' + type);
    },
  });
  obj.__proxy = proxy;
  return proxy;
}

function rangeText(rg) { return rg.__sheet.name + '!' + a1(rg.r, rg.c, rg.nr, rg.nc); }

class Range {
  constructor(sheet, r, c, nr, nc) { this.__sheet = sheet; this.r = r; this.c = c; this.nr = nr; this.nc = nc; }
  getRow() { return this.r; }
  getColumn() { return this.c; }
  getNumRows() { return this.nr; }
  getNumColumns() { return this.nc; }
  getCell(i, j) { return strict(new Range(this.__sheet, this.r + i - 1, this.c + j - 1, 1, 1), 'Range'); }
  each(fn) { for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) fn(this.r + i, this.c + j); }
  log(op) { writes.push({ run, sheet: this.__sheet.name, op, r: this.r, c: this.c, nr: this.nr, nc: this.nc }); }
  getValues() {
    const out = [];
    for (let i = 0; i < this.nr; i++) { const row = []; for (let j = 0; j < this.nc; j++) row.push(this.__sheet.get(this.r + i, this.c + j)); out.push(row); }
    return out;
  }
  getValue() { return this.__sheet.get(this.r, this.c); }
  setValues(v) { this.log('setValues'); for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) this.__sheet.put(this.r + i, this.c + j, v[i][j]); return this.__proxy; }
  setValue(v) { this.log('setValue'); this.each((r, c) => this.__sheet.put(r, c, v)); return this.__proxy; }
  setFormula(f) { this.log('setFormula'); this.each((r, c) => this.__sheet.formulas.set(r + ',' + c, f)); return this.__proxy; }
  setRichTextValue(v) { this.log('setRichTextValue'); this.each((r, c) => this.__sheet.put(r, c, v.text)); return this.__proxy; }
  setRichTextValues(v) { this.log('setRichTextValues'); for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) this.__sheet.put(this.r + i, this.c + j, v[i][j].text); return this.__proxy; }
  setNotes(n) { this.log('setNotes'); for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) { const k = (this.r + i) + ',' + (this.c + j); if (n[i][j]) this.__sheet.notes.set(k, n[i][j]); else this.__sheet.notes.delete(k); } return this.__proxy; }
  setNote(n) { this.log('setNote'); this.each((r, c) => { const k = r + ',' + c; if (n) this.__sheet.notes.set(k, n); else this.__sheet.notes.delete(k); }); return this.__proxy; }
  setNumberFormat(f) { this.each((r, c) => this.__sheet.numberFormats.set(r + ',' + c, f)); return this.__proxy; }
  clearFormat() { this.each((r, c) => this.__sheet.numberFormats.delete(r + ',' + c)); return this.__proxy; }
  clearContent() { this.log('clearContent'); this.each((r, c) => { this.__sheet.cells.delete(r + ',' + c); this.__sheet.formulas.delete(r + ',' + c); }); return this.__proxy; }
  clear() { this.log('clear'); this.each((r, c) => { const k = r + ',' + c; this.__sheet.cells.delete(k); this.__sheet.formulas.delete(k); this.__sheet.numberFormats.delete(k); this.__sheet.notes.delete(k); }); return this.__proxy; }
  merge() { this.__sheet.merges.push(a1(this.r, this.c, this.nr, this.nc)); return this.__proxy; }
  breakApart() { this.__sheet.merges.length = 0; return this.__proxy; }
  setDataValidation(rule) { this.__sheet.validations.push({ range: a1(this.r, this.c, this.nr, this.nc), box: [this.r, this.c, this.nr, this.nc], ...rule }); return this.__proxy; }
  clearDataValidations() {
    this.__sheet.validations = this.__sheet.validations.filter((v) => {
      const [r, c, nr, nc] = v.box;
      return r + nr - 1 < this.r || r > this.r + this.nr - 1 || c + nc - 1 < this.c || c > this.c + this.nc - 1;
    });
    return this.__proxy;
  }
  createFilter() { this.__sheet.filterRange = a1(this.r, this.c, this.nr, this.nc); return this.__proxy; }
  shiftColumnGroupDepth(d) { for (let j = 0; j < this.nc; j++) this.__sheet.depth[this.c + j] = (this.__sheet.depth[this.c + j] || 0) + d; return this.__proxy; }
  sort(specs) {
    this.log('sort');
    const rows = this.getValues();
    const val = (row, col) => row[col - this.c];
    rows.sort((a, b) => {
      for (const s of specs) {
        const x = val(a, s.column), y = val(b, s.column);
        const bx = x === '' || x === undefined, by = y === '' || y === undefined;
        if (bx !== by) return bx ? 1 : -1;
        if (bx && by) continue;
        const d = Number(x) - Number(y);
        if (d !== 0) return s.ascending ? d : -d;
      }
      return 0;
    });
    for (let i = 0; i < this.nr; i++) for (let j = 0; j < this.nc; j++) this.__sheet.put(this.r + i, this.c + j, rows[i][j], true);
    return this.__proxy;
  }
}

function ruleBuilder() {
  const rule = { ranges: [] };
  const b = {
    whenTextEqualTo(v) { rule.kind = 'text'; rule.value = v; return b.__proxy; },
    whenFormulaSatisfied(f) { rule.kind = 'formula'; rule.value = f; return b.__proxy; },
    setBackground(c) { rule.bg = c; return b.__proxy; },
    setFontColor(c) { rule.fg = c; return b.__proxy; },
    setBold(v) { rule.bold = v; return b.__proxy; },
    setRanges(rs) { rule.ranges = rs.map((x) => x.__sheet.name + '!' + a1(x.r, x.c, x.nr, x.nc)); return b.__proxy; },
    setGradientMinpointWithValue(color, type, value) { rule.kind = 'gradient'; rule.min = [color, String(type), value]; return b.__proxy; },
    setGradientMaxpointWithValue(color, type, value) { rule.max = [color, String(type), value]; return b.__proxy; },
    build() { return JSON.parse(JSON.stringify(rule)); },
  };
  return strict(b, 'ConditionalFormatRuleBuilder');
}

function validationBuilder() {
  const rule = { criteria: null, values: [], allowInvalid: true, help: '' };
  const b = {
    requireValueInList(values, show) { rule.criteria = 'VALUE_IN_LIST'; rule.values = values.slice(); rule.dropdown = show !== false; return b.__proxy; },
    requireCheckbox() { rule.criteria = 'CHECKBOX'; return b.__proxy; },
    requireDate() { rule.criteria = 'DATE'; return b.__proxy; },
    requireFormulaSatisfied(f) { rule.criteria = 'FORMULA'; rule.values = [f]; return b.__proxy; },
    requireNumberBetween(a, z) { rule.criteria = 'NUMBER_BETWEEN'; rule.values = [a, z]; return b.__proxy; },
    setAllowInvalid(v) { rule.allowInvalid = v; return b.__proxy; },
    setHelpText(t) { rule.help = t; return b.__proxy; },
    build() { return JSON.parse(JSON.stringify(rule)); },
  };
  return strict(b, 'DataValidationBuilder');
}

function richBuilder() {
  const rtv = { text: '', runs: [] };
  const b = {
    setText(t) { rtv.text = t; return b.__proxy; },
    setTextStyle(s, e, st) { rtv.runs.push([s, e, st]); return b.__proxy; },
    build() { return { text: rtv.text, runs: rtv.runs }; },
  };
  return strict(b, 'RichTextValueBuilder');
}

function textStyleBuilder() {
  const st = {};
  const b = {};
  for (const [name, key] of [['setBold', 'bold'], ['setFontSize', 'size'], ['setForegroundColor', 'color'], ['setFontFamily', 'family']]) {
    b[name] = (v) => { st[key] = v; return b.__proxy; };
  }
  b.build = () => ({ ...st });
  return strict(b, 'TextStyleBuilder');
}

class Sheet {
  constructor(ss, name, columns) {
    this.ss = ss; this.name = name; this.columns = columns;
    this.cells = new Map(); this.formulas = new Map(); this.notes = new Map(); this.numberFormats = new Map();
    this.maxRows = 1000; this.maxCols = 26; this.validations = []; this.rules = []; this.merges = []; this.depth = {}; this.collapsed = {};
    this.frozenRows = 0; this.frozenCols = 0; this.tabColor = null; this.colWidths = {}; this.rowHeights = {}; this.hiddenGrid = false;
    this.filterRange = null;
  }
  get(r, c) { const v = this.cells.get(r + ',' + c); return v === undefined ? '' : v; }
  put(r, c, v, quiet) {
    if (r > this.maxRows) this.maxRows = r;
    if (c > this.maxCols) this.maxCols = c;
    if (v === '' || v === null || v === undefined) this.cells.delete(r + ',' + c); else this.cells.set(r + ',' + c, v);
    if (!quiet) this.formulas.delete(r + ',' + c);
  }
  lastRow() { let m = 0; for (const k of [...this.cells.keys(), ...this.formulas.keys()]) m = Math.max(m, Number(k.split(',')[0])); return m; }
  lastCol() { let m = 0; for (const k of [...this.cells.keys(), ...this.formulas.keys()]) m = Math.max(m, Number(k.split(',')[1])); return m; }
  getRange(a, b, c, d) {
    if (typeof a === 'string') { const [r, cc, nr, nc] = parseA1(a); return strict(new Range(this, r, cc, nr, nc), 'Range'); }
    return strict(new Range(this, a, b, c === undefined ? 1 : c, d === undefined ? 1 : d), 'Range');
  }
  getDataRange() { return strict(new Range(this, 1, 1, Math.max(1, this.lastRow()), Math.max(1, this.lastCol())), 'Range'); }
  getMaxRows() { return this.maxRows; }
  getMaxColumns() { return this.maxCols; }
  getLastRow() { return this.lastRow(); }
  getLastColumn() { return this.lastCol(); }
  insertRowsAfter(after, n) { this.maxRows += n; }
  getFilter() { const s = this; return s.filterRange ? strict({ remove() { s.filterRange = null; } }, 'Filter') : null; }
  setColumnWidth(c, w) { this.colWidths[c] = w; return this.__proxy; }
  setRowHeight(r, h) { this.rowHeights[r] = h; return this.__proxy; }
  setRowHeights(r, n, h) { this.rowHeights[r + '+' + n] = h; return this.__proxy; }
  setFrozenRows(n) { this.frozenRows = n; }
  setFrozenColumns(n) { this.frozenCols = n; }
  setTabColor(c) { this.tabColor = c; return this.__proxy; }
  setHiddenGridlines(v) { this.hiddenGrid = v; return this.__proxy; }
  getColumnGroupDepth(c) { return this.depth[c] || 0; }
  getColumnGroup(c, d) { const s = this; return (this.depth[c] || 0) >= d ? strict({ collapse() { s.collapsed[c] = true; } }, 'ColumnGroup') : null; }
  setConditionalFormatRules(rs) { this.rules = rs.slice(); }
  clearConditionalFormatRules() { this.rules = []; }
  clear() { this.cells.clear(); this.formulas.clear(); this.notes.clear(); this.numberFormats.clear(); this.merges = []; this.validations = []; return this.__proxy; }
}

const ss = {
  sheets: [],
  getSheetByName(n) { return this.sheets.find((s) => s.name === n) || null; },
  insertSheet(n) { const s = strict(new Sheet(this, n, null), 'Sheet'); this.sheets.push(s); return s; },
  getSheets() { return this.sheets.slice(); },
  deleteSheet(s) { this.sheets = this.sheets.filter((x) => x !== s); },
  setActiveSheet(s) { this.active = s; return s; },
  moveActiveSheet(n) { const s = this.active; this.sheets = this.sheets.filter((x) => x !== s); this.sheets.splice(n - 1, 0, s); },
  getSpreadsheetTimeZone() { return 'America/Argentina/Buenos_Aires'; },
};
const spreadsheet = strict(ss, 'Spreadsheet');

const sandbox = {
  console: { log: (...a) => logs.push(a.join(' ')), error: (...a) => logs.push('ERR ' + a.join(' ')) },
  Utilities: {
    formatDate(date, tz, fmt) {
      if (fmt !== 'Z') throw new Error('harness formatDate only knows Z, got ' + fmt);
      const m = Math.abs(tzHours) * 60;
      return (tzHours < 0 ? '-' : '+') + String(Math.floor(m / 60)).padStart(2, '0') + String(m % 60).padStart(2, '0');
    },
  },
  SpreadsheetApp: {
    getActive: () => spreadsheet,
    newConditionalFormatRule: ruleBuilder,
    newDataValidation: validationBuilder,
    newRichTextValue: richBuilder,
    newTextStyle: textStyleBuilder,
    WrapStrategy: { CLIP: 'CLIP', WRAP: 'WRAP', OVERFLOW: 'OVERFLOW' },
    BorderStyle: { SOLID: 'SOLID', SOLID_MEDIUM: 'SOLID_MEDIUM', SOLID_THICK: 'SOLID_THICK' },
    InterpolationType: { NUMBER: 'NUMBER' },
  },
};
vm.createContext(sandbox);
for (const f of ['Code.gs', 'FormatStyle.gs', 'Format.gs']) vm.runInContext(fs.readFileSync(path.join(dir, f), 'utf8'), sandbox, { filename: f });
const get = (expr) => vm.runInContext(expr, sandbox);

// Seed the tabs the way Code.gs creates them.
const layout = {
  jobs: get('COLUMNS'), control: get('CONTROL_COLUMNS'), queue: get('QUEUE_COLUMNS'), answers: get('ANSWERS_COLUMNS'), sent: get('SENT_COLUMNS'),
};
const nameOf = { jobs: get('SHEET_NAME'), control: get('CONTROL_SHEET'), queue: get('QUEUE_SHEET'), answers: get('ANSWERS_SHEET'), sent: get('SENT_SHEET') };
const quietWrites = writes.length;
for (const key of Object.keys(layout)) {
  if (!(key in input.tabs)) continue;
  const target = spreadsheet.insertSheet(nameOf[key]);
  layout[key].forEach((h, i) => target.put(1, i + 1, h));
  input.tabs[key].forEach((row, i) => row.forEach((v, j) => target.put(i + 2, j + 1, v)));
  target.maxRows = Math.max(1000, input.tabs[key].length + 1);
}
writes.length = quietWrites;

function dump() {
  const out = {};
  for (const s of ss.sheets) {
    const values = {}, formulas = {};
    for (const [k, v] of s.cells) { const [r, c] = k.split(',').map(Number); values[colLetter(c) + r] = v; }
    for (const [k, v] of s.formulas) { const [r, c] = k.split(',').map(Number); formulas[colLetter(c) + r] = v; }
    const notes = {};
    for (const [k, v] of s.notes) { const [r, c] = k.split(',').map(Number); notes[colLetter(c) + r] = v; }
    const formats = {};
    for (const [k, v] of s.numberFormats) { const [r, c] = k.split(',').map(Number); const col = colLetter(c); (formats[col] = formats[col] || new Set()).add((r === 1 ? 'H:' : 'B:') + v); }
    for (const col of Object.keys(formats)) formats[col] = [...formats[col]].sort();
    out[s.name] = {
      lastRow: s.lastRow(), maxRows: s.maxRows, values, formulas, notes, numberFormats: formats,
      validations: s.validations.map(({ box, ...rest }) => rest), rules: s.rules, merges: s.merges.slice().sort(),
      frozenRows: s.frozenRows, frozenCols: s.frozenCols, tabColor: s.tabColor, colWidths: s.colWidths, depth: s.depth, collapsed: s.collapsed,
      hiddenGrid: s.hiddenGrid, filter: s.filterRange, rowHeights: s.rowHeights,
    };
  }
  out.__order = ss.sheets.map((s) => s.name);
  return out;
}

const result = { runs: [], writes, logs, error: null };
// input.probe is a list of Code.gs expressions (controlRaw_(), controlOf_(), readAll_(), ...) evaluated before and after the
// runs, so a test can prove the server reads exactly the same thing once the look has been applied.
function probe() {
  return (input.probe || []).map((expr) => {
    try { return JSON.parse(JSON.stringify(vm.runInContext('(' + expr + ')', sandbox) ?? null)); } catch (e) { return { error: String(e) }; }
  });
}
const before = dump();
result.before = before;
result.probesBefore = probe();
try {
  for (let i = 0; i < (input.runs || 1); i++) {
    run = i + 1;
    vm.runInContext('restyle()', sandbox);
    result.runs.push(dump());
  }
} catch (e) {
  result.error = String(e && e.stack || e);
}
result.probesAfter = probe();
result.classes = get('FORMAT_CLASS');
result.tabColors = get('FORMAT_TAB_COLORS');
result.style = {
  STATUS: get('FORMAT_STATUS_CLASS'), TIER: get('FORMAT_TIER_CLASS'), DECISION: get('FORMAT_DECISION_CLASS'), LEGIT: get('FORMAT_LEGIT_CLASS'),
  MODALITY: get('FORMAT_MODALITY_CLASS'), CONTRACT: get('FORMAT_CONTRACT_CLASS'), CONFIDENCE: get('FORMAT_CONFIDENCE_CLASS'),
  REASON: get('FORMAT_REASON_CLASS'), RESULT: get('FORMAT_RESULT_CLASS'), QUEUE_DECISION: get('FORMAT_QUEUE_DECISION_CLASS'),
  FUNNEL: get('FORMAT_FUNNEL'), JOBS_KEYS: Object.keys(get('FORMAT_JOBS')), JOBS_GROUPS: get('FORMAT_JOBS_GROUPS'),
  CONTROL_KEYS: Object.keys(get('FORMAT_CONTROL')), JOBS_DECISIONS: get('FORMAT_JOBS_DECISIONS'), QUEUE_DECISIONS: get('FORMAT_QUEUE_DECISIONS'),
};
process.stdout.write(JSON.stringify(result));
