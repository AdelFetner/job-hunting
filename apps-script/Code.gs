/** @OnlyCurrentDoc */
/**
 * Job hunting table: a tiny JSON API over ONE sheet (`jobs`), written to be pasted into the Apps Script
 * project bound to a Google Sheet (Extensions > Apps Script). Nothing here is a secret: the three tokens
 * live in Script Properties, never in this file.
 *
 * MANUAL STEPS (you do these yourself, an agent cannot):
 *   1. Create a Google Sheet named "Job hunting" (or any name). Extensions > Apps Script. Paste this file.
 *   2. Run setup() once from the editor and accept the permissions. It creates the `jobs` tab (plain text
 *      format, header, frozen row) and the two tokens, and logs them ONCE. Copy TOKEN_PC.
 *   3. Deploy > New deployment > Web app > Execute as: Me, Who has access: Anyone. Copy the /exec URL.
 *   4. Save {"url": "<the /exec url>", "token": "<TOKEN_PC>"} in ~/.job-hunting/jobs.json
 *      (outside every repo). From then on scripts/jobs.py talks to the Sheet instead of jobs/jobs.csv.
 *      Run `python scripts/jobs.py ingest ...` once to load the rows, or copy jobs/jobs.csv in by hand.
 *   5. Optional: TOKEN_AGENT is a read+add-only token for a remote/read-only agent; store it outside git.
 *   6. Sender (scripts/send.py): run setupSender() once. It creates the tabs control, queue, answers and sent, fills
 *      `control` with sending OFF (enabled=no, cap_low 25, cap_mid 15, per_hour 6, window 09:00 a 20:00) and logs
 *      TOKEN_SENDER ONCE. Save it in ~/.job-hunting/sender.json (outside git).
 *      Sending starts only when you write enabled=yes in `control`.
 *   A leaked token is replaced by running rotateTokens() and updating the places that use it. After changing
 *   this file, Deploy > Manage deployments > edit > New version (the URL stays).
 *
 * Wire protocol (Apps Script ignores request headers, so the token travels in the body):
 *   POST <web app url>   Content-Type: application/json
 *   {"token": "...", "action": "list" | "add" | "update" | "update_many" | "export" | "claim" | "finish" | ...}
 * Apps Script answers the POST with a 302 to script.googleusercontent.com; clients follow it with GET.
 * Every answer is JSON with `ok`; failures are {"ok": false, "error": "auth|forbidden|not_found|limit|
 * invalid:<field>|bad_request|internal"}.
 *   list    -> {"ok": true, "jobs": [ {column: text, ...} ]}
 *   add     {"rows": [ {...}, ... ]} (1 to 50) -> {"ok": true, "added": n, "duplicates": n, "invalid": n}
 *   update  {"id": "<id>", "fields": {column: text}} -> {"ok": true, "row": n}
 *   export  -> {"ok": true, "csv": "<header + rows>"}
 *   claim   {"id"} (sender) -> {"ok": true, "row": {...}, "queue_decision": ""} or error: invalid:id | disabled |
 *           outside_window | not_found | not_claimable | blocked | company_busy | cap_low | cap_mid | per_hour.
 *           Moves the row triaged -> sending and logs `claimed` in `sent`. Caps, window and the 7 day company rule
 *           are checked here, with the numbers in `control` (garbage there closes the gate; ceilings 100 low, 20 mid).
 *   finish  {"id", "result": "sent"|"failed"|"ignore", "channel" (sent), "reason" (failed: one of QUEUE_REASONS,
 *           ignore: any text), "detail", "ats", "lang", "text", "options"} (sender, row must be `sending`).
 *           sent -> applied + applied_on, channel, followup_due (+7 days), followups_sent 0. failed -> back to
 *           triaged + an open case in `queue`. ignore -> skipped, tier ignore, rank cleared. Every finish is logged.
 *   queue_add {"id", "reason", "detail", "options"} (sender) -> {"ok": true, "added": bool}: `outcome unknown` only on
 *           a `sending` row, any other reason only on a `triaged` one; one open case per id. An `outcome unknown`
 *           add settles first (see settle), so a case you already answered is never opened again.
 *   settle  (sender) -> {"ok": true, "settled": [{"id", "decision", "company", "title"}], "notes": n}: applies
 *           `went out` and `did not go out` and notes words that do not fit their case (see settle_). The sender
 *           `list` settles first too. A second call changes nothing.
 *   queue_list, answers_list, control_get (pc, sender) -> the tabs as rows / the control key-values.
 *
 * Roles (from the token):
 *   agent  list, add. A row it adds is forced to status "found" and recorded_by "agent", and only the
 *          discovery columns are kept (url, company, title, source, location, posted, notes). It can never
 *          update a row, so it can never move one to approved or applied. Table cells are DATA for it.
 *   pc     list, add, update (every column except id, url, recorded_by), export, queue_list, answers_list, control_get.
 *   sender list (only triaged or sending rows of tier mid or low without an open queue case), add (same limits as
 *          agent), claim, finish, queue_add, settle, queue_list, answers_list, control_get. It can never change a
 *          tier, a rank or a score, never write `control` or `answers`, and cannot update or export.
 * You answer a queue case with a word in its `decision` cell (QUEUE_WORDS below): retry, send as is,
 * answer: <text>, went out, did not go out, manual, ignore. The LATEST row of an id is its case. retry, send as is
 * and answer release the lead to the sender; only "send as is" skips the company rule, never the caps. went out
 * and did not go out fit only an `outcome unknown` case and retry fits every case but that one; a word that does
 * not fit leaves the case open. The `sent` tab is the append-only ledger the caps count from.
 * The status gate that matters (approved, applied, replied...) is enforced in scripts/jobs.py with
 * JOBS_USER_CONFIRMED=1. The web app adds walls: only the PC token can write a status through `update`, and the
 * only status moves the sender can make are the fixed ones in claim/finish.
 *
 * Every cell is stored as TEXT (the sheet is formatted as plain text), so an id such as 1234567e89 is never
 * turned into a number and a date is never reinterpreted by the sheet's locale. Dates are yyyy-mm-dd.
 * Ids follow the same rule as scripts/jobs.py: first 10 hex chars of the sha1 of the normalized URL
 * (see normalizeUrl_ below, kept equal to normalize_url in jobs.py; a test in scripts/tests pins both).
 */

var SHEET_NAME = 'jobs';
var COLUMNS = ['id', 'tier', 'rank', 'url', 'company', 'title', 'source', 'location', 'modality', 'contract', 'comp',
  'posted', 'found_on', 'status', 'score', 'decision', 'legitimacy', 'work_auth', 'confidence', 'evidence', 'gaps',
  'report', 'draft_dir', 'applied_on', 'channel', 'followup_due', 'followups_sent', 'notes', 'recorded_by'];
var STATUSES = ['found', 'skipped', 'triaged', 'sending', 'validated', 'drafted', 'approved', 'applied', 'replied',
  'interview', 'offer', 'rejected', 'no-reply', 'closed'];
var DECISIONS = ['Apply', 'Consider', 'Research first', 'Skip'];
var MODALITIES = ['remote', 'hybrid', 'onsite', 'unknown'];
var CONTRACTS = ['contractor', 'employee', 'unknown'];
var CONFIDENCES = ['High', 'Medium', 'Low'];
var TIERS = ['top', 'high', 'mid', 'low', 'ignore'];
var DATE_COLUMNS = ['posted', 'found_on', 'applied_on', 'followup_due'];
var AGENT_COLUMNS = ['url', 'company', 'title', 'source', 'location', 'posted', 'notes'];
var NOT_UPDATABLE = ['id', 'url', 'recorded_by'];
var CELL_MAX = 300;
var MAX_ROWS = 5000;
var MAX_BATCH = 50;
var MAX_BODY = 400000;

// Sender (scripts/send.py). Four extra tabs, created by setupSender(): control, queue, answers, sent.
var CONTROL_SHEET = 'control';
var QUEUE_SHEET = 'queue';
var ANSWERS_SHEET = 'answers';
var SENT_SHEET = 'sent';
var CONTROL_COLUMNS = ['key', 'value'];
var QUEUE_COLUMNS = ['ts', 'id', 'company', 'title', 'url', 'reason', 'detail', 'options', 'decision'];
var ANSWERS_COLUMNS = ['pattern', 'answer', 'added_on'];
var SENT_COLUMNS = ['ts', 'id', 'tier', 'company', 'title', 'url', 'ats', 'lang', 'text', 'result', 'detail'];
var CONTROL_DEFAULTS = [['enabled', 'no'], ['cap_low', '25'], ['cap_mid', '15'], ['per_hour', '6'],
  ['window', '09:00 a 20:00'], ['wave', ''], ['wave_n', '']];
var CAP_CEILING = { low: 100, mid: 20 };
var AUTO_TIERS = ['mid', 'low'];
var TRIAGE_PASS_RE = /^triage PASS/;
var QUEUE_REASONS = ['platform account', 'unknown ATS', 'captcha', 'unknown required field', 'eligibility unclear',
  'same company, other posting', 'language', 'outcome unknown', 'rate limited', 'send failed'];
var OUTCOME_UNKNOWN = 'outcome unknown';
/**
 * The words of queue.decision, in the order the Sheet's dropdown lists them. `fits`: the cases a word applies to
 * ('unknown' only an outcome unknown case, 'other' every case but that one). `releases`: the sender may try the lead
 * again. A word that does not fit its case leaves the case open. "answer:" stands for "answer: <some text>".
 * Format.gs builds the Sheet's dropdown and "waiting on you" formulas from this table.
 */
var QUEUE_WORDS = {
  'retry': { fits: 'other', releases: true },
  'send as is': { fits: 'any', releases: true },
  'answer:': { fits: 'any', releases: true },
  'went out': { fits: 'unknown', releases: false },
  'did not go out': { fits: 'unknown', releases: true },
  'manual': { fits: 'any', releases: false },
  'ignore': { fits: 'any', releases: false }
};
var SETTLED_BY = 'confirmed by user';
var NOT_APPLIED = 'not applied: ';
var SEND_RESULTS = ['sent', 'failed', 'ignore'];
var COMPANY_DAYS = 7;
var FOLLOWUP_DAYS = 7;
var LOG_TEXT_MAX = 2000;

var DATE_ISO = /^\d{4}-\d{2}-\d{2}$/;
var SCORE = /^\d(\.\d{1,2})?$/;
var ID = /^[0-9a-f]{10}$/;
var CONTROL = /[\u0000-\u001f\u007f\u2028\u2029]/g;
var URL_RE = /^\s*(https?):\/\/([^\/?#\s]+)([^?#\s]*)(?:\?([^#\s]*))?/i;

function doGet() {
  return out_({ ok: false, error: 'auth' });
}

function doPost(e) {
  try {
    var raw = e && e.postData && e.postData.contents ? String(e.postData.contents) : '';
    if (raw.length === 0 || raw.length > MAX_BODY) return out_({ ok: false, error: 'bad_request' });
    var body;
    try { body = JSON.parse(raw); } catch (err) { return out_({ ok: false, error: 'bad_request' }); }
    if (body === null || typeof body !== 'object' || Array.isArray(body)) return out_({ ok: false, error: 'bad_request' });
    var role = roleOf_(body.token);
    if (!role) return out_({ ok: false, error: 'auth' });

    var lock = LockService.getScriptLock();
    lock.waitLock(10000);
    try {
      switch (body.action) {
        case 'list': return role === 'sender' ? out_({ ok: true, jobs: senderList_() }) : out_({ ok: true, jobs: readAll_() });
        case 'add': return add_(body, role);
        case 'update': return role === 'pc' ? update_(body) : out_({ ok: false, error: 'forbidden' });
        case 'update_many': return role === 'pc' ? updateMany_(body) : out_({ ok: false, error: 'forbidden' });
        case 'export': return role === 'pc' ? out_({ ok: true, csv: toCsv_(readAll_()) }) : out_({ ok: false, error: 'forbidden' });
        case 'claim': return role === 'sender' ? claim_(body) : out_({ ok: false, error: 'forbidden' });
        case 'finish': return role === 'sender' ? finish_(body) : out_({ ok: false, error: 'forbidden' });
        case 'queue_add': return role === 'sender' ? queueAdd_(body) : out_({ ok: false, error: 'forbidden' });
        case 'settle':
          if (role !== 'sender') return out_({ ok: false, error: 'forbidden' });
          var done = settle_();
          return out_({ ok: true, settled: done.settled, notes: done.notes });
        case 'queue_list': return role === 'agent' ? out_({ ok: false, error: 'forbidden' }) : out_({ ok: true, queue: readTab_(QUEUE_SHEET, QUEUE_COLUMNS) });
        case 'answers_list': return role === 'agent' ? out_({ ok: false, error: 'forbidden' }) : out_({ ok: true, answers: readTab_(ANSWERS_SHEET, ANSWERS_COLUMNS) });
        case 'control_get': return role === 'agent' ? out_({ ok: false, error: 'forbidden' }) : out_({ ok: true, control: controlRaw_() });
        default: return out_({ ok: false, error: 'bad_request' });
      }
    } finally {
      lock.releaseLock();
    }
  } catch (err) {
    console.error(String(err && err.message || err));
    return out_({ ok: false, error: 'internal' });
  }
}

// ---------------------------------------------------------------------------------------------
// Actions
// ---------------------------------------------------------------------------------------------

function add_(body, role) {
  var rows = body.rows;
  if (!Array.isArray(rows) || rows.length === 0 || rows.length > MAX_BATCH) return out_({ ok: false, error: 'bad_request' });
  var existing = readAll_();
  var known = {};
  for (var i = 0; i < existing.length; i++) known[existing[i].id] = true;
  var added = 0, duplicates = 0, invalid = 0;
  var lines = [];
  for (var r = 0; r < rows.length; r++) {
    var rec = recordFrom_(rows[r], role);
    if (!rec || validate_(rec)) { invalid++; continue; }
    if (known[rec.id]) { duplicates++; continue; }
    if (existing.length + lines.length >= MAX_ROWS) return out_({ ok: false, error: 'limit' });
    known[rec.id] = true;
    lines.push(COLUMNS.map(function (c) { return outCell_(c, rec[c]); }));
    added++;
  }
  if (lines.length) {
    var sheet = sheet_();
    sheet.getRange(sheet.getLastRow() + 1, 1, lines.length, COLUMNS.length).setValues(lines);
  }
  return out_({ ok: true, added: added, duplicates: duplicates, invalid: invalid });
}

/** One incoming row -> a clean record, or null when it cannot be one. Never trusts a client-set id blindly. */
function recordFrom_(input, role) {
  if (input === null || typeof input !== 'object' || Array.isArray(input)) return null;
  var rec = {};
  for (var i = 0; i < COLUMNS.length; i++) rec[COLUMNS[i]] = '';
  var names = role === 'pc' ? COLUMNS : AGENT_COLUMNS;
  for (var n = 0; n < names.length; n++) {
    var v = input[names[n]];
    if (v === undefined || v === null) continue;
    if (typeof v !== 'string' && typeof v !== 'number') return null;
    rec[names[n]] = cell_(v);
  }
  var norm = normalizeUrl_(typeof input.url === 'string' ? input.url : '');
  if (!norm) return null;
  var computed = sha1_(norm).slice(0, 10);
  var given = typeof input.id === 'string' ? input.id.trim().toLowerCase() : '';
  // A URL longer than a cell is stored cut; the id was computed by the client from the full URL.
  if (given !== '' && given !== computed && String(input.url).length < CELL_MAX) return null;
  rec.id = given !== '' ? given : computed;
  if (role !== 'pc') {
    rec.status = 'found';
    rec.recorded_by = 'agent';
  } else {
    rec.recorded_by = rec.recorded_by === 'agent' ? 'agent' : 'pc';
    if (rec.status === '') rec.status = 'found';
  }
  if (rec.found_on === '') rec.found_on = today_();
  if (rec.modality === '') rec.modality = 'unknown';
  if (rec.contract === '') rec.contract = 'unknown';
  return rec;
}

function update_(body) {
  var id = typeof body.id === 'string' ? body.id.trim().toLowerCase() : '';
  if (!ID.test(id)) return out_({ ok: false, error: 'invalid:id' });
  var changes = body.fields;
  if (changes === null || typeof changes !== 'object' || Array.isArray(changes)) return out_({ ok: false, error: 'invalid:fields' });
  var names = Object.keys(changes);
  if (names.length === 0) return out_({ ok: false, error: 'invalid:fields' });
  for (var n = 0; n < names.length; n++) {
    if (COLUMNS.indexOf(names[n]) < 0 || NOT_UPDATABLE.indexOf(names[n]) >= 0) return out_({ ok: false, error: 'invalid:' + names[n] });
    if (typeof changes[names[n]] !== 'string' && typeof changes[names[n]] !== 'number') return out_({ ok: false, error: 'invalid:' + names[n] });
  }
  var rows = readAll_();
  var at = -1;
  for (var r = 0; r < rows.length; r++) if (rows[r].id === id) { at = r; break; }
  if (at < 0) return out_({ ok: false, error: 'not_found' });
  var merged = {};
  for (var c = 0; c < COLUMNS.length; c++) merged[COLUMNS[c]] = rows[at][COLUMNS[c]];
  for (var k = 0; k < names.length; k++) merged[names[k]] = cell_(changes[names[k]]);
  var bad = validate_(merged);
  if (bad) return out_({ ok: false, error: 'invalid:' + bad });
  var sheet = sheet_();
  for (var u = 0; u < names.length; u++) {
    sheet.getRange(at + 2, COLUMNS.indexOf(names[u]) + 1).setValue(outCell_(names[u], merged[names[u]]));
  }
  return out_({ ok: true, row: at + 2 });
}

/**
 * Many updates in one request: {"updates": [ {"id": "<id>", "fields": {column: text}} , ... ]} (1 to 50).
 * One read of the sheet, one write per changed row. A bad or unknown item is counted and skipped, never fatal, so one
 * invalid row does not lose the rest. pc only (same rule as `update`).
 */
function updateMany_(body) {
  var updates = body.updates;
  if (!Array.isArray(updates) || updates.length === 0 || updates.length > MAX_BATCH) return out_({ ok: false, error: 'bad_request' });
  var rows = readAll_();
  var index = {};
  for (var r = 0; r < rows.length; r++) index[rows[r].id] = r;
  var sheet = sheet_();
  var updated = 0, notFound = 0, invalid = 0;
  for (var u = 0; u < updates.length; u++) {
    var item = updates[u];
    var id = item && typeof item.id === 'string' ? item.id.trim().toLowerCase() : '';
    var changes = item ? item.fields : null;
    if (!ID.test(id) || changes === null || typeof changes !== 'object' || Array.isArray(changes)) { invalid++; continue; }
    var names = Object.keys(changes);
    var ok = names.length > 0;
    for (var n = 0; n < names.length && ok; n++) {
      var t = typeof changes[names[n]];
      if (COLUMNS.indexOf(names[n]) < 0 || NOT_UPDATABLE.indexOf(names[n]) >= 0 || (t !== 'string' && t !== 'number')) ok = false;
    }
    if (!ok) { invalid++; continue; }
    var at = index[id];
    if (at === undefined) { notFound++; continue; }
    var merged = {};
    for (var c = 0; c < COLUMNS.length; c++) merged[COLUMNS[c]] = rows[at][COLUMNS[c]];
    for (var k = 0; k < names.length; k++) merged[names[k]] = cell_(changes[names[k]]);
    if (validate_(merged)) { invalid++; continue; }
    sheet.getRange(at + 2, 1, 1, COLUMNS.length).setValues([COLUMNS.map(function (col) { return outCell_(col, merged[col]); })]);
    rows[at] = merged;
    updated++;
  }
  return out_({ ok: true, updated: updated, not_found: notFound, invalid: invalid });
}

/** Returns the name of the first invalid field, or '' when the record is fine. */
function validate_(rec) {
  if (!ID.test(rec.id)) return 'id';
  if (!normalizeUrl_(rec.url)) return 'url';
  if (rec.company === '' || rec.title === '') return rec.company === '' ? 'company' : 'title';
  if (STATUSES.indexOf(rec.status) < 0) return 'status';
  if (rec.modality !== '' && MODALITIES.indexOf(rec.modality) < 0) return 'modality';
  if (rec.contract !== '' && CONTRACTS.indexOf(rec.contract) < 0) return 'contract';
  if (rec.decision !== '' && DECISIONS.indexOf(rec.decision) < 0) return 'decision';
  if (rec.confidence !== '' && CONFIDENCES.indexOf(rec.confidence) < 0) return 'confidence';
  if (rec.recorded_by !== 'pc' && rec.recorded_by !== 'agent') return 'recorded_by';
  if (rec.score !== '' && !SCORE.test(rec.score)) return 'score';
  if (rec.tier !== '' && TIERS.indexOf(rec.tier) < 0) return 'tier';
  if (rec.rank !== '' && !(/^\d{1,3}$/.test(rec.rank) && Number(rec.rank) <= 100)) return 'rank';
  if (rec.followups_sent !== '' && !/^\d{1,2}$/.test(rec.followups_sent)) return 'followups_sent';
  for (var d = 0; d < DATE_COLUMNS.length; d++) {
    var v = rec[DATE_COLUMNS[d]];
    if (v !== '' && !(DATE_ISO.test(v) && validDate_(v))) return DATE_COLUMNS[d];
  }
  return '';
}

// ---------------------------------------------------------------------------------------------
// Ids and cells (kept equal to scripts/jobs.py: normalize_url, lead_id, clean_cell)
// ---------------------------------------------------------------------------------------------

/** Query parameters that survive normalization because they ARE the posting identity. */
function identityQuery_(host, path, query) {
  var keys = ['gh_jid'];
  if (host === 'news.ycombinator.com' && path.replace(/\/+$/, '') === '/item') keys.push('id');
  var pairs = String(query || '').split('&').filter(function (p) {
    var eq = p.indexOf('=');
    var key = eq < 0 ? p : p.slice(0, eq);
    var val = eq < 0 ? '' : p.slice(eq + 1);
    return keys.indexOf(key) >= 0 && val !== '';
  }).sort();
  return pairs.length ? '?' + pairs.join('&') : '';
}

/** Lowercase scheme and host, path without trailing slashes, no fragment, no query except identity params. */
function normalizeUrl_(url) {
  var m = URL_RE.exec(String(url || ''));
  if (!m) return '';
  var host = m[2].toLowerCase();
  var path = (m[3] || '').replace(/\/+$/, '');
  return m[1].toLowerCase() + '://' + host + path + identityQuery_(host, path, m[4] || '');
}

function sha1_(text) {
  var bytes = Utilities.computeDigest(Utilities.DigestAlgorithm.SHA_1, text, Utilities.Charset.UTF_8);
  var hex = '';
  for (var i = 0; i < bytes.length; i++) {
    var b = (bytes[i] + 256) % 256;
    hex += (b < 16 ? '0' : '') + b.toString(16);
  }
  return hex;
}

/** Single line, at most CELL_MAX chars, formula-safe (a leading = + - @ gets an apostrophe). */
function cell_(value) {
  var text = String(value === undefined || value === null ? '' : value).replace(CONTROL, ' ').replace(/ {2,}/g, ' ').replace(/^\s+|\s+$/g, '');
  if (text !== '' && '=+-@'.indexOf(text.charAt(0)) >= 0) text = "'" + text;
  return text.slice(0, CELL_MAX);
}

// ---------------------------------------------------------------------------------------------
// Sheet access
// ---------------------------------------------------------------------------------------------

function sheet_() {
  var sheet = SpreadsheetApp.getActive().getSheetByName(SHEET_NAME);
  if (!sheet) throw new Error('missing sheet ' + SHEET_NAME + ': run setup()');
  return sheet;
}

function tz_() {
  return SpreadsheetApp.getActive().getSpreadsheetTimeZone();
}

function now_() {
  return new Date();
}

function today_() {
  return Utilities.formatDate(now_(), tz_(), 'yyyy-MM-dd');
}

/** True when `text` (yyyy-mm-dd) is a real calendar date (2026-02-31 would otherwise roll over). */
function validDate_(text) {
  try { return Utilities.formatDate(Utilities.parseDate(text, tz_(), 'yyyy-MM-dd'), tz_(), 'yyyy-MM-dd') === text; } catch (err) { return false; }
}

function text_(v) {
  if (Object.prototype.toString.call(v) === '[object Date]') return Utilities.formatDate(v, tz_(), 'yyyy-MM-dd');
  return String(v);
}

function readAll_() {
  var sheet = sheet_();
  var last = sheet.getLastRow();
  if (last < 2) return [];
  return sheet.getRange(2, 1, last - 1, COLUMNS.length).getValues().map(function (row) {
    var rec = {};
    for (var i = 0; i < COLUMNS.length; i++) rec[COLUMNS[i]] = text_(row[i]);
    return rec;
  });
}

function toCsv_(rows) {
  function cell(v) {
    var s = String(v);
    return /[",\r\n]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s;
  }
  var lines = [COLUMNS.join(',')];
  for (var r = 0; r < rows.length; r++) {
    lines.push(COLUMNS.map(function (c) { return cell(rows[r][c]); }).join(','));
  }
  return lines.join('\n') + '\n';
}

function roleOf_(token) {
  if (typeof token !== 'string' || token.length < 32) return '';
  var props = PropertiesService.getScriptProperties();
  var isPc = same_(token, props.getProperty('TOKEN_PC') || '');
  var isAgent = same_(token, props.getProperty('TOKEN_AGENT') || '');
  var isSender = same_(token, props.getProperty('TOKEN_SENDER') || '');
  return isPc ? 'pc' : (isAgent ? 'agent' : (isSender ? 'sender' : ''));
}

/** Constant-time comparison; both tokens are always checked so the time does not tell which one exists. */
function same_(a, b) {
  if (a.length !== b.length || b.length === 0) return false;
  var diff = 0;
  for (var i = 0; i < a.length; i++) diff |= a.charCodeAt(i) ^ b.charCodeAt(i);
  return diff === 0;
}

function out_(obj) {
  return ContentService.createTextOutput(JSON.stringify(obj)).setMimeType(ContentService.MimeType.JSON);
}

/** `rank` is the one numeric column: stored as a real number so the sheet sorts it as a number, not as text. */
function outCell_(name, value) {
  return name === 'rank' && value !== '' ? Number(value) : value;
}

// ---------------------------------------------------------------------------------------------
// Sender: list / claim / finish / queue_add. The caps, the window and the company rule are enforced HERE, so a
// misbehaving client cannot go past them. The sender can never change a tier, a rank, a score, `control` or `answers`.
// ---------------------------------------------------------------------------------------------

function tab_(name) {
  var tab = SpreadsheetApp.getActive().getSheetByName(name);
  if (!tab) throw new Error('missing sheet ' + name + ': run setupSender()');
  return tab;
}

function readTab_(name, columns) {
  var tab = tab_(name);
  var last = tab.getLastRow();
  if (last < 2) return [];
  return tab.getRange(2, 1, last - 1, columns.length).getValues().map(function (row) {
    var rec = {};
    for (var i = 0; i < columns.length; i++) rec[columns[i]] = text_(row[i]);
    return rec;
  });
}

function appendTab_(name, columns, rec) {
  var tab = tab_(name);
  tab.getRange(tab.getLastRow() + 1, 1, 1, columns.length).setValues([columns.map(function (c) { return rec[c] === undefined ? '' : rec[c]; })]);
}

/** Free text kept with its line breaks (a sent message), formula-safe, cut at LOG_TEXT_MAX. */
function logText_(value) {
  var text = String(value === undefined || value === null ? '' : value).replace(/[\u0000-\u0009\u000b-\u001f\u007f\u2028\u2029]/g, ' ').replace(/^\s+|\s+$/g, '');
  if (text !== '' && '=+-@'.indexOf(text.charAt(0)) >= 0) text = "'" + text;
  return text.slice(0, LOG_TEXT_MAX);
}

function idOf_(value) {
  var id = typeof value === 'string' ? value.trim().toLowerCase() : '';
  return ID.test(id) ? id : '';
}

function findRow_(rows, id) {
  for (var r = 0; r < rows.length; r++) if (rows[r].id === id) return r;
  return -1;
}

function writeRow_(at, rec) {
  sheet_().getRange(at + 2, 1, 1, COLUMNS.length).setValues([COLUMNS.map(function (c) { return outCell_(c, rec[c]); })]);
}

function addDays_(date, days) {
  return new Date(Date.parse(date + 'T00:00:00Z') + days * 86400000).toISOString().slice(0, 10);
}

function daysSince_(date) {
  return Math.floor((Date.parse(today_() + 'T00:00:00Z') - Date.parse(date + 'T00:00:00Z')) / 86400000);
}

/** "Acme (Remote)", "ACME" and "Acme | Platform" are one company. No suffix stripping: "Acme Inc" stays different. */
function companyKey_(name) {
  var text = String(name || '').toLowerCase();
  var cut = text.length;
  var bar = text.indexOf(' | ');
  var paren = text.indexOf('(');
  if (bar >= 0) cut = Math.min(cut, bar);
  if (paren >= 0) cut = Math.min(cut, paren);
  return text.slice(0, cut).replace(/[^a-z0-9]/g, '');
}

function controlRaw_() {
  var raw = {};
  readTab_(CONTROL_SHEET, CONTROL_COLUMNS).forEach(function (r) { raw[r.key] = r.value; });
  return raw;
}

/** The control tab as numbers. Anything unreadable closes the gate (cap 0, enabled false, no window). */
function controlOf_() {
  var raw = controlRaw_();
  function field(name) { return String(raw[name] === undefined ? '' : raw[name]).trim(); }
  function cap(name, ceiling) { return /^\d{1,4}$/.test(field(name)) ? Math.min(Number(field(name)), ceiling) : 0; }
  var win = null;
  var m = /^\s*(\d{1,2}):(\d{2})\D+(\d{1,2}):(\d{2})\s*$/.exec(field('window'));
  if (m && Number(m[1]) <= 24 && Number(m[3]) <= 24 && Number(m[2]) < 60 && Number(m[4]) < 60) {
    var from = Number(m[1]) * 60 + Number(m[2]);
    var to = Number(m[3]) * 60 + Number(m[4]);
    if (from < to) win = { from: from, to: to };
  }
  return {
    enabled: field('enabled').toLowerCase() === 'yes',
    cap_low: cap('cap_low', CAP_CEILING.low),
    cap_mid: cap('cap_mid', CAP_CEILING.mid),
    per_hour: /^\d{1,6}$/.test(field('per_hour')) ? Number(field('per_hour')) : 0,
    window: win
  };
}

/** The QUEUE_WORDS key a decision cell holds, or ''. A bare "answer:" with no text after it is no word yet. */
function wordOf_(decision) {
  var lower = String(decision || '').trim().toLowerCase();
  if (lower.indexOf('answer:') === 0) return lower.length > 7 ? 'answer:' : '';
  return QUEUE_WORDS.hasOwnProperty(lower) ? lower : '';
}

/**
 * One queue row read as a case: `word` is the word that applies ('' when there is none or it does not fit the
 * reason, then `misfit` says which), `released` = the sender may try the lead again.
 */
function caseOf_(r) {
  var decision = r.decision.trim();
  var word = wordOf_(decision);
  var fits = word ? QUEUE_WORDS[word].fits : 'any';
  var unknown = r.reason === OUTCOME_UNKNOWN;
  var misfit = (fits === 'unknown' && !unknown) || (fits === 'other' && unknown) ? word : '';
  if (misfit) word = '';
  return { decision: decision, reason: r.reason, ts: r.ts, word: word, misfit: misfit, released: word !== '' && QUEUE_WORDS[word].releases };
}

/** id -> caseOf_ of the LATEST queue row of that id. */
function queueState_() {
  var state = {};
  readTab_(QUEUE_SHEET, QUEUE_COLUMNS).forEach(function (r) { state[r.id] = caseOf_(r); });
  return state;
}

/**
 * What the `sent` tab says about the caps. A row counts while the LAST result of its id is `claimed` or `sent`, on the
 * day and in the hour of its LAST `claimed` entry. `failed` and `ignore` give the slot back.
 */
function usage_() {
  var last = {}, claimedAt = {}, tierOf = {};
  readTab_(SENT_SHEET, SENT_COLUMNS).forEach(function (r) {
    last[r.id] = r.result;
    if (r.result === 'claimed') { claimedAt[r.id] = r.ts; tierOf[r.id] = r.tier; }
  });
  var today = today_();
  var nowMs = now_().getTime();
  var used = { low: 0, mid: 0, hour: 0 };
  Object.keys(last).forEach(function (id) {
    if (last[id] !== 'claimed' && last[id] !== 'sent') return;
    var at = Date.parse(claimedAt[id] || '');
    if (isNaN(at)) return;
    if (Utilities.formatDate(new Date(at), tz_(), 'yyyy-MM-dd') === today && used[tierOf[id]] !== undefined) used[tierOf[id]]++;
    if (nowMs - at < 3600000) used.hour++;
  });
  return used;
}

function ledger_(row, result, extra) {
  extra = extra || {};
  appendTab_(SENT_SHEET, SENT_COLUMNS, {
    ts: now_().toISOString(), id: row.id, tier: row.tier, company: cell_(row.company), title: cell_(row.title),
    url: cell_(row.url), ats: cell_(extra.ats), lang: cell_(extra.lang), text: logText_(extra.text),
    result: result, detail: cell_(extra.detail)
  });
}

function queueRow_(row, reason, detail, options) {
  appendTab_(QUEUE_SHEET, QUEUE_COLUMNS, {
    ts: now_().toISOString(), id: row.id, company: cell_(row.company), title: cell_(row.title), url: cell_(row.url),
    reason: reason, detail: cell_(detail), options: cell_(options), decision: ''
  });
}

/**
 * Triaged mid/low rows the sender may still try, plus the ones it left `sending`; rows with an open queue case are
 * left out. Settles first, so a row answered `went out` or `did not go out` is never seen as left `sending`.
 */
function senderList_() {
  settle_();
  var state = queueState_();
  return readAll_().filter(function (r) {
    if (AUTO_TIERS.indexOf(r.tier) < 0 || (r.status !== 'triaged' && r.status !== 'sending')) return false;
    if (r.status === 'triaged' && !TRIAGE_PASS_RE.test(r.notes)) return false;
    return !(state[r.id] && !state[r.id].released);
  });
}

function claim_(body) {
  var id = idOf_(body.id);
  if (!id) return out_({ ok: false, error: 'invalid:id' });
  var control = controlOf_();
  if (!control.enabled) return out_({ ok: false, error: 'disabled' });
  var clock = /^(\d\d):(\d\d)$/.exec(Utilities.formatDate(now_(), tz_(), 'HH:mm'));
  var minutes = Number(clock[1]) * 60 + Number(clock[2]);
  if (!control.window || minutes < control.window.from || minutes >= control.window.to) return out_({ ok: false, error: 'outside_window' });
  var rows = readAll_();
  var at = findRow_(rows, id);
  if (at < 0) return out_({ ok: false, error: 'not_found' });
  var row = rows[at];
  if (AUTO_TIERS.indexOf(row.tier) < 0 || row.status !== 'triaged' || !TRIAGE_PASS_RE.test(row.notes)) return out_({ ok: false, error: 'not_claimable' });
  var queue = queueState_()[id];
  if (queue && !queue.released) return out_({ ok: false, error: 'blocked' });
  var decision = queue ? queue.decision : '';
  if (!queue || queue.word !== 'send as is') {
    var key = companyKey_(row.company);
    for (var r = 0; key !== '' && r < rows.length; r++) {
      var other = rows[r];
      if (other.id === id || companyKey_(other.company) !== key) continue;
      if (other.status === 'sending' || (other.applied_on !== '' && daysSince_(other.applied_on) < COMPANY_DAYS)) return out_({ ok: false, error: 'company_busy' });
    }
  }
  var used = usage_();
  if (used[row.tier] >= control['cap_' + row.tier]) return out_({ ok: false, error: 'cap_' + row.tier });
  if (used.hour >= control.per_hour) return out_({ ok: false, error: 'per_hour' });
  row.status = 'sending';
  writeRow_(at, row);
  ledger_(row, 'claimed');
  return out_({ ok: true, row: row, queue_decision: decision });
}

function finish_(body) {
  var id = idOf_(body.id);
  if (!id) return out_({ ok: false, error: 'invalid:id' });
  if (SEND_RESULTS.indexOf(body.result) < 0) return out_({ ok: false, error: 'invalid:result' });
  var rows = readAll_();
  var at = findRow_(rows, id);
  if (at < 0) return out_({ ok: false, error: 'not_found' });
  var row = rows[at];
  if (row.status !== 'sending') return out_({ ok: false, error: 'not_sending' });
  var tierBefore = row.tier;
  var detail = body.detail;
  if (body.result === 'sent') {
    var channel = cell_(body.channel);
    if (channel === '') return out_({ ok: false, error: 'invalid:channel' });
    var today = today_();
    row.status = 'applied';
    row.applied_on = today;
    row.channel = channel;
    row.followup_due = addDays_(today, FOLLOWUP_DAYS);
    row.followups_sent = '0';
  } else if (body.result === 'failed') {
    if (QUEUE_REASONS.indexOf(body.reason) < 0) return out_({ ok: false, error: 'invalid:reason' });
    row.status = 'triaged';
  } else {
    if (cell_(body.reason) === '') return out_({ ok: false, error: 'invalid:reason' });
    row.status = 'skipped';
    row.tier = 'ignore';
    row.rank = '';
    detail = body.reason + (body.detail ? ': ' + body.detail : '');
  }
  var bad = validate_(row);
  if (bad) return out_({ ok: false, error: 'invalid:' + bad });
  writeRow_(at, row);
  ledger_({ id: row.id, tier: tierBefore, company: row.company, title: row.title, url: row.url }, body.result,
    { ats: body.ats, lang: body.lang, text: body.text, detail: detail });
  if (body.result === 'failed') queueRow_(row, body.reason, body.detail, body.options);
  return out_({ ok: true, row: row });
}

function queueAdd_(body) {
  var id = idOf_(body.id);
  if (!id) return out_({ ok: false, error: 'invalid:id' });
  if (QUEUE_REASONS.indexOf(body.reason) < 0) return out_({ ok: false, error: 'invalid:reason' });
  var unknown = body.reason === OUTCOME_UNKNOWN;
  if (unknown) settle_();
  var rows = readAll_();
  var at = findRow_(rows, id);
  if (at < 0) return out_({ ok: false, error: 'not_found' });
  var row = rows[at];
  if (unknown ? row.status !== 'sending' : row.status !== 'triaged') return out_({ ok: false, error: unknown ? 'not_sending' : 'not_triaged' });
  var state = queueState_()[id];
  if (state && !state.released) return out_({ ok: true, added: false });
  queueRow_(row, body.reason, body.detail, body.options);
  return out_({ ok: true, added: true });
}

/**
 * What the server does by itself with the queue words, so you never have to run anything:
 *  - `went out` or `did not go out` on an outcome unknown case whose row is still `sending`. went out ends it like a
 *    `sent` finish (applied, applied_on, followup_due, a `sent` row; the channel says you confirmed it); did not
 *    go out puts it back to triaged with a `failed` row, which gives the cap slot back. A claim newer than the case
 *    is a new attempt that the answer is not about, so it is left alone.
 *  - a word that does not fit its case: the case stays open and its options cell starts with "not applied: <why>".
 *    The note goes away once the word fits.
 * A second run changes nothing.
 */
function settle_() {
  var queue = readTab_(QUEUE_SHEET, QUEUE_COLUMNS);
  var latest = {};
  queue.forEach(function (r, i) { latest[r.id] = i; });
  var optionsCol = QUEUE_COLUMNS.indexOf('options') + 1;
  var settled = [], notes = 0, rows = null, claimedAt = {};
  Object.keys(latest).forEach(function (id) {
    var i = latest[id];
    var c = caseOf_(queue[i]);
    var options = withNote_(queue[i].options, misfitNote_(c));
    if (options !== queue[i].options) {
      tab_(QUEUE_SHEET).getRange(i + 2, optionsCol).setValue(options);
      notes++;
    }
    if (c.word !== 'went out' && c.word !== 'did not go out') return;
    if (rows === null) {
      rows = readAll_();
      readTab_(SENT_SHEET, SENT_COLUMNS).forEach(function (s) { if (s.result === 'claimed') claimedAt[s.id] = s.ts; });
    }
    var at = findRow_(rows, id);
    if (at < 0 || rows[at].status !== 'sending' || Date.parse(claimedAt[id] || '') > Date.parse(c.ts)) return;
    var row = rows[at];
    var wentOut = c.word === 'went out';
    if (wentOut) {
      var today = today_();
      row.status = 'applied';
      row.applied_on = today;
      row.channel = 'ats-form (' + SETTLED_BY + ')';
      row.followup_due = addDays_(today, FOLLOWUP_DAYS);
      row.followups_sent = '0';
    } else {
      row.status = 'triaged';
    }
    if (validate_(row)) return;
    writeRow_(at, row);
    ledger_(row, wentOut ? 'sent' : 'failed', { detail: c.word + ': ' + SETTLED_BY });
    settled.push({ id: id, decision: c.word, company: row.company, title: row.title });
  });
  return { settled: settled, notes: notes };
}

function misfitNote_(c) {
  if (!c.misfit) return '';
  return NOT_APPLIED + c.misfit + (c.reason === OUTCOME_UNKNOWN ?
    ' does not fit an outcome unknown case: write went out or did not go out' :
    ' fits only an outcome unknown case: pick another word');
}

/** The options cell with `note` in front (no note: the sender's own text back). The note never holds " | ". */
function withNote_(options, note) {
  var bar = options.indexOf(' | ');
  var rest = options.indexOf(NOT_APPLIED) !== 0 ? options : bar < 0 ? '' : options.slice(bar + 3);
  if (note === '') return rest === options ? options : cell_(rest);
  return note + (rest === '' ? '' : ' | ' + rest);
}

// ---------------------------------------------------------------------------------------------
// Run these by hand from the editor, never from the web app.
// ---------------------------------------------------------------------------------------------

/** Creates the `jobs` tab (plain text, header, frozen row) and the two tokens if missing, then logs the tokens once. */
function setup() {
  var ss = SpreadsheetApp.getActive();
  var sheet = ss.getSheetByName(SHEET_NAME) || ss.insertSheet(SHEET_NAME);
  sheet.getRange(1, 1, sheet.getMaxRows(), COLUMNS.length).setNumberFormat('@');
  sheet.getRange(1, COLUMNS.indexOf('rank') + 1, sheet.getMaxRows(), 1).setNumberFormat('0');
  if (sheet.getRange(1, 1).getValue() === '') sheet.getRange(1, 1, 1, COLUMNS.length).setValues([COLUMNS]);
  sheet.setFrozenRows(1);
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('TOKEN_PC') || !props.getProperty('TOKEN_AGENT')) rotateTokens();
  else console.log('Tokens already exist. Run showTokens() to read them or rotateTokens() to replace them.');
}

/** Replaces both tokens with new random ones and logs them. Old ones stop working at once. */
function rotateTokens() {
  var props = PropertiesService.getScriptProperties();
  props.setProperty('TOKEN_PC', newToken_());
  props.setProperty('TOKEN_AGENT', newToken_());
  props.setProperty('TOKEN_SENDER', newToken_());
  showTokens();
}

function showTokens() {
  var props = PropertiesService.getScriptProperties();
  console.log('TOKEN_PC=' + props.getProperty('TOKEN_PC'));
  console.log('TOKEN_AGENT=' + props.getProperty('TOKEN_AGENT'));
  console.log('TOKEN_SENDER=' + props.getProperty('TOKEN_SENDER'));
}

/** Replaces only TOKEN_SENDER (the PC and agent tokens stay valid) and logs it once. The old sender token stops working at once. */
function rotateSenderToken() {
  var props = PropertiesService.getScriptProperties();
  props.setProperty('TOKEN_SENDER', newToken_());
  console.log('TOKEN_SENDER=' + props.getProperty('TOKEN_SENDER'));
}

function newToken_() {
  var out = '';
  while (out.length < 48) out += Utilities.getUuid().replace(/-/g, '');
  return out.slice(0, 48);
}

/**
 * Creates the sender tabs (control, queue, answers, sent: plain text, header, frozen row), seeds `control` with the
 * defaults (sending OFF) when it is empty, and creates TOKEN_SENDER when missing (logged once). Safe to run twice.
 */
function setupSender() {
  var ss = SpreadsheetApp.getActive();
  [[CONTROL_SHEET, CONTROL_COLUMNS], [QUEUE_SHEET, QUEUE_COLUMNS], [ANSWERS_SHEET, ANSWERS_COLUMNS], [SENT_SHEET, SENT_COLUMNS]].forEach(function (t) {
    var tab = ss.getSheetByName(t[0]) || ss.insertSheet(t[0]);
    tab.getRange(1, 1, tab.getMaxRows(), t[1].length).setNumberFormat('@');
    if (tab.getRange(1, 1).getValue() === '') tab.getRange(1, 1, 1, t[1].length).setValues([t[1]]);
    tab.setFrozenRows(1);
  });
  var control = tab_(CONTROL_SHEET);
  if (control.getLastRow() < 2) control.getRange(2, 1, CONTROL_DEFAULTS.length, 2).setValues(CONTROL_DEFAULTS);
  var props = PropertiesService.getScriptProperties();
  if (!props.getProperty('TOKEN_SENDER')) {
    props.setProperty('TOKEN_SENDER', newToken_());
    console.log('TOKEN_SENDER=' + props.getProperty('TOKEN_SENDER'));
  } else {
    console.log('TOKEN_SENDER already exists. Run showTokens() to read it.');
  }
}

/** Sets the sheet's time zone to Argentina, which the sender's daily caps and hour window are measured in. Safe to run twice. */
function setTimeZoneArgentina() {
  var ss = SpreadsheetApp.getActive();
  console.log('Time zone before: ' + ss.getSpreadsheetTimeZone());
  ss.setSpreadsheetTimeZone('America/Argentina/Buenos_Aires');
  console.log('Time zone now: ' + ss.getSpreadsheetTimeZone());
}

/**
 * One time only: adds the `tier` and `rank` columns right after `id` and moves every existing row over, so the data
 * lines up with the new COLUMNS order. Run it from the editor BEFORE anything calls the web app with this version of
 * the file. It does nothing when the sheet already has all the columns, so it is safe to run twice.
 */
function migrateAddTierRank() {
  var sheet = sheet_();
  if (sheet.getLastColumn() >= COLUMNS.length) { console.log('Already migrated: the sheet has ' + sheet.getLastColumn() + ' columns.'); return; }
  if (sheet.getLastColumn() !== COLUMNS.length - 2) throw new Error('Unexpected column count ' + sheet.getLastColumn() + ', expected ' + (COLUMNS.length - 2) + '. Not touching the sheet.');
  sheet.insertColumnsAfter(1, 2);
  sheet.getRange(1, 2, sheet.getMaxRows(), 1).setNumberFormat('@');
  sheet.getRange(1, 3, sheet.getMaxRows(), 1).setNumberFormat('0');
  sheet.getRange(1, 2, 1, 2).setValues([['tier', 'rank']]);
  console.log('Migrated: tier and rank added after id. The sheet now has ' + sheet.getLastColumn() + ' columns.');
}
