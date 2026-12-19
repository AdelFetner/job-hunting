// Runs apps-script/Code.gs in a vm with in-memory stand-ins for the Apps Script services.
// stdin: JSON array of steps. {"call": "fnName", "args": [...]} calls a top-level function of Code.gs and returns its
// value; {"post": {...}} calls doPost with that JSON body and returns the parsed answer. State (the sheets, the
// tokens and the clock) lives across steps. stdout: JSON array of results, one per step.
// Other steps: {"seed": {header, rows}} replaces the `jobs` sheet with an older layout; {"clock": "<ISO time>"} sets
// "now" (default 2026-11-27T15:00:00Z); {"tz": -3} sets the hours the spreadsheet's time zone is away from UTC;
// {"sheet": "<tab>", "rows": [[...]]} replaces the rows under the header of a tab created by setupSender();
// {"call": "__rows"} / {"call": "__header"} / {"call": "__sheet", "args": ["<tab>"]} read the grid back (without the header).
'use strict';
const fs = require('fs');
const path = require('path');
const vm = require('vm');
const crypto = require('crypto');

const code = fs.readFileSync(path.join(__dirname, '..', '..', 'apps-script', 'Code.gs'), 'utf8');

let clock = Date.parse('2026-11-27T15:00:00Z');
let tzHours = 0;
const props = { TOKEN_PC: 'p'.repeat(48), TOKEN_AGENT: 'a'.repeat(48), TOKEN_SENDER: 's'.repeat(48) };

function makeSheet() {
  const grid = [];            // grid[r][c], row 0 is the header
  function range(row, col, nrows, ncols) {
    return {
      getValues() {
        const out = [];
        for (let r = 0; r < nrows; r++) {
          const line = [];
          for (let c = 0; c < ncols; c++) line.push((grid[row - 1 + r] || [])[col - 1 + c] ?? '');
          out.push(line);
        }
        return out;
      },
      setValues(values) {
        values.forEach((line, r) => line.forEach((v, c) => {
          grid[row - 1 + r] = grid[row - 1 + r] || [];
          grid[row - 1 + r][col - 1 + c] = v;
        }));
      },
      setValue(v) { grid[row - 1] = grid[row - 1] || []; grid[row - 1][col - 1] = v; },
      getValue() { return (grid[row - 1] || [])[col - 1] ?? ''; },
      setNumberFormat() {},
    };
  }
  const sheet = {
    grid,
    getLastRow() { return grid.length; },
    getLastColumn() { return Math.max(0, ...grid.map((r) => (r ? r.length : 0))); },
    insertColumnsAfter(after, count) {
      grid.forEach((row) => { if (row) row.splice(after, 0, ...Array(count).fill('')); });
    },
    getMaxRows() { return 1000; },
    getRange: range,
    setFrozenRows() {},
  };
  return sheet;
}

const sheets = { jobs: makeSheet() };
const jobs = sheets.jobs;

const sandbox = {
  console: { log: (...a) => console.error(...a), error: (...a) => console.error(...a) },
  Utilities: {
    DigestAlgorithm: { SHA_1: 'sha1' },
    Charset: { UTF_8: 'utf8' },
    computeDigest(alg, text) { return Array.from(crypto.createHash('sha1').update(text, 'utf8').digest()).map((b) => (b > 127 ? b - 256 : b)); },
    getUuid() { return crypto.randomUUID(); },
    formatDate(d, tz, fmt) {
      const iso = new Date(d.getTime() + tzHours * 3600e3).toISOString();   // yyyy-mm-ddTHH:MM:SS.sssZ
      return fmt.replace('yyyy-MM-dd', iso.slice(0, 10)).replace('HH:mm', iso.slice(11, 16));
    },
    parseDate(text) {
      const d = new Date(text + 'T00:00:00Z');
      if (isNaN(d.getTime())) throw new Error('bad date');
      return d;
    },
  },
  SpreadsheetApp: {
    getActive() {
      return {
        getSheetByName: (name) => sheets[name] || null,
        getSpreadsheetTimeZone: () => 'UTC',
        insertSheet: (name) => { sheets[name] = sheets[name] || makeSheet(); return sheets[name]; },
      };
    },
  },
  PropertiesService: { getScriptProperties: () => ({ getProperty: (k) => props[k], setProperty: (k, v) => { props[k] = v; } }) },
  LockService: { getScriptLock: () => ({ waitLock() {}, releaseLock() {} }) },
  ContentService: {
    MimeType: { JSON: 'json' },
    createTextOutput: (text) => ({ text, setMimeType() { return this; } }),
  },
  __clock: () => clock,
};
vm.createContext(sandbox);
vm.runInContext(code, sandbox, { filename: 'Code.gs' });
vm.runInContext('now_ = function () { return new Date(__clock()); };', sandbox);
jobs.grid.push(vm.runInContext('COLUMNS', sandbox).slice());

const steps = JSON.parse(fs.readFileSync(0, 'utf8'));
const results = steps.map((step) => {
  if (step.post !== undefined) {
    const answer = sandbox.doPost({ postData: { contents: typeof step.post === 'string' ? step.post : JSON.stringify(step.post) } });
    return JSON.parse(answer.text);
  }
  if (step.seed !== undefined) {   // replace the sheet with an older layout: {header: [...], rows: [[...]]}
    jobs.grid.length = 0;
    jobs.grid.push(step.seed.header.slice());
    step.seed.rows.forEach((r) => jobs.grid.push(r.slice()));
    return null;
  }
  if (step.clock !== undefined) { clock = Date.parse(step.clock); return null; }
  if (step.tz !== undefined) { tzHours = step.tz; return null; }
  if (step.sheet !== undefined) {
    const tab = sheets[step.sheet];
    if (!tab) throw new Error('no tab ' + step.sheet + ': call setupSender first');
    tab.grid.length = 1;
    step.rows.forEach((r) => tab.grid.push(r.slice()));
    return null;
  }
  if (step.call === '__header') return jobs.grid[0];
  if (step.call === '__rows') return jobs.grid.slice(1);
  if (step.call === '__sheet') return sheets[step.args[0]].grid.slice(1);
  return sandbox[step.call](...(step.args || []));
});
process.stdout.write(JSON.stringify(results));
