/**
 * Job hunting sheet: LOOK ONLY. Paste this file and FormatStyle.gs (the colors, labels and help text) into the same
 * Apps Script project as Code.gs, then run restyle() from the editor. Run it again after any change to either file, after
 * setupSender(), and now and then to refresh the notes on `sent`. It is safe to run as often as you like.
 *
 * It deliberately adds NO sheet menu: a menu needs the spreadsheet UI service, which asks for the broad "display
 * third-party web content" permission and an unverified-app warning. This project keeps only the narrow
 * "spreadsheets this app is installed in" scope. Nothing here calls getUi, an advanced service or any new permission.
 *
 * NOTHING HERE CHANGES DATA OR POSITIONS. Code.gs reads and writes `jobs` by POSITION and the other tabs from row 2 down,
 * through the first columns that setupSender() fixes; it never reads a header text (setup and setupSender only check that
 * A1 is not empty). So restyle() rewrites headers, formats, widths, notes, conditional formats and validations, and writes
 * formulas only where no code reads: the Panel tab and, on `control`, the cells to the right of `key | value` in the rows
 * that already have data. It writes NO value into any cell of jobs, queue, answers or sent, and none into control A:B.
 * The one thing it does to rows is SORT `jobs`, best rank first (a row has an id, so the order never matters to the API).
 *
 * What it does, tab by tab (the colors mean the same thing everywhere, see FormatStyle.gs):
 *   Panel    the question "How is the search going, and what needs me?" answered in numbers (waiting on you, follow-ups
 *            due, drafts to review, replies), the sending state read from `control`, the funnel by status with bars,
 *            tiers, decisions, the best open leads, the next candidates for automatic sending and the follow-ups that
 *            are due. Every formula takes its column letters from COLUMNS, so it survives a new column.
 *   jobs     readable headers (with a note each), fixed 24 px rows, long text cut instead of wrapped, state colors for
 *            tier, status, decision, legitimacy, modality, contract, confidence and score, due follow-ups in amber, dead
 *            rows dimmed, a filter, a frozen header and the first columns. Columns that do not earn a place on the first
 *            screen are folded into groups (click the small + above the column letters to open one): the technical ones
 *            (ID, source, comp, found on, report, draft folder, recorded by) always, and modality, contract, score,
 *            legitimacy, work auth and confidence while at least 90 percent of the rows are blank or `unknown` there.
 *            The fold is decided again on every run, so a column opens up by itself once real data arrives.
 *   control  every row says in plain words what it is, what it does and what values it takes; a live "Right now" cell per
 *            row; the sending switch as a big cell; a read-only "Today" block. `key` stays `enabled`, `cap_low`, ... in
 *            the cell (the code reads it): the label on screen, and the unit on the value (" per day"), come from number
 *            formats, which change only how the cell looks, never the stored text. The values stay `yes`/`no`, whole
 *            numbers and `HH:MM a HH:MM`, and an unreadable value still closes the gate (the "Right now" cell says so in
 *            red, with the same bounds as controlOf_ in Code.gs, and trims with the same characters as JavaScript trim()).
 *   queue    the inbox of cases that need you: reason with a state color (and a note that says what each reason means),
 *            detail wrapped, open cases tinted and the decision cell highlighted, decided cases dimmed. A case counts as
 *            decided only for `send as is`, `ignore`, `manual` or an `answer:` text: anything else, a typo included, stays
 *            open and highlighted, because the server reads nothing else either.
 *   answers  two readable columns plus the date, with a header that says what each one is.
 *   sent     the append-only ledger: result with a state color, times cut to the minute (UTC, said in the header note),
 *            the message cut with its full text in a cell note (rows added later get their note the next time restyle()
 *            runs), frozen header.
 *
 * DROPDOWNS (the documented exception to "no dropdowns"). Moving a lead to applied must go through scripts/jobs.py with
 * JOBS_USER_CONFIRMED=1, which also stamps applied_on and the follow-up date, so there is still NO dropdown, checkbox or
 * validation on `status` or on any column the approval gate or the sender writes (applied_on, channel, followup_due,
 * followups_sent, recorded_by, rank, score, tier, id, url). Exactly three places have a list, all of them cells the user
 * edits by hand that open no gate by themselves:
 *   jobs.decision     Apply, Consider, Research first, Skip. Strict: a typo would make every later update of that row fail.
 *   queue.decision    send as is, ignore, manual, plus free text `answer: ...` (so it only WARNS, it never rejects).
 *   control.enabled   yes, no. Strict. A list validation never rewrites the cell (a checkbox would write `no` into a blank).
 * Google gives Apps Script no chip API and no color per dropdown value, so the "chip" is the list arrow plus a fill by
 * value from a conditional format. Dates stay plain text yyyy-mm-dd: a date number format would turn the cell into a real date.
 *
 * COUNTERS ARE A READING AID. "Right now" and "Today" on `control`, and "Sent today" on `Panel`, count the rows of the
 * `sent` tab by their own timestamp (UTC, shifted to the sheet's time zone). The server (usage_ in Code.gs) also counts
 * claims that are still in progress, so it can stop a little before these numbers say. They never gate anything.
 *
 * KNOWN LIMIT. The "Today" block sits in G1:H6 of `control`, so that tab's last row with content is at least 6.
 * setupSender() reseeds `control` only when its last row is below 2: if the keys in A2:B8 are ever wiped while the Today
 * block is still there, setupSender() will NOT put the defaults back. Delete the tab (or G1:H6) first, then run
 * setupSender() and restyle() again. On a `control` tab with no keys, restyle() does not write the Today block.
 *
 * The sheet must already have the columns of Code.gs: after an update that adds columns, run migrateAddTierRank()
 * (Code.gs) first, then restyle(). A missing control, queue, answers or sent tab is skipped (run setupSender() first).
 */

function col_(name) {
  return COLUMNS.indexOf(name) + 1;
}

function letter_(n) {
  var s = '';
  while (n > 0) { var m = (n - 1) % 26; s = String.fromCharCode(65 + m) + s; n = Math.floor((n - 1) / 26); }
  return s;
}

/** The sheet letter of a jobs column, by name, for formulas. */
function L_(name) {
  return letter_(col_(name));
}

function tabL_(columns, name) {
  return letter_(columns.indexOf(name) + 1);
}

function restyle() {
  var ss = SpreadsheetApp.getActive();
  var sheet = ss.getSheetByName(SHEET_NAME);
  if (!sheet) throw new Error('missing sheet ' + SHEET_NAME + ': run setup() first');
  if (sheet.getLastColumn() < COLUMNS.length) {
    throw new Error('The sheet has ' + sheet.getLastColumn() + ' columns and Code.gs expects ' + COLUMNS.length +
      '. Run migrateAddTierRank() first, then restyle().');
  }
  styleJobs_(sheet);
  [[CONTROL_SHEET, styleControl_], [QUEUE_SHEET, styleQueue_], [ANSWERS_SHEET, styleAnswers_], [SENT_SHEET, styleSent_]].forEach(function (t) {
    var tab = ss.getSheetByName(t[0]);
    if (tab) t[1](tab); else console.log('Skipped ' + t[0] + ': the tab does not exist. Run setupSender() first.');
  });
  stylePanel_(ss);
  var blank = ss.getSheetByName('Sheet1');
  if (blank && blank.getLastRow() === 0 && ss.getSheets().length > 2) ss.deleteSheet(blank);
  var panel = ss.getSheetByName('Panel');
  ss.setActiveSheet(panel);
  ss.moveActiveSheet(1);
}

/** Sorts the data rows best rank first, then best score. Blank ranks (not triaged yet) go last. */
function sortByRank() {
  sortJobs_(SpreadsheetApp.getActive().getSheetByName(SHEET_NAME));
}

function sortJobs_(sheet) {
  var last = sheet.getLastRow();
  if (last < 3) return;
  sheet.getRange(2, 1, last - 1, COLUMNS.length).sort([
    { column: col_('rank'), ascending: false }, { column: col_('score'), ascending: false }]);
  console.log('Sorted ' + (last - 1) + ' jobs rows by rank, best first.');
}

// ---------------------------------------------------------------------------------------------
// Building blocks
// ---------------------------------------------------------------------------------------------

function ungroupAll_(sheet, n) {
  for (var i = 1; i <= n; i++) {
    var guard = 0;
    while (sheet.getColumnGroupDepth(i) > 0 && guard++ < 8) sheet.getRange(1, i, 1, 1).shiftColumnGroupDepth(-1);
  }
}

/** Blank rows below the data (they hold no content, so getLastRow does not move) so formats and rules reach new rows. */
function ensureRows_(sheet, minRows) {
  var max = sheet.getMaxRows();
  var want = Math.max(minRows, sheet.getLastRow() + 400);
  if (max < want) sheet.insertRowsAfter(max, want - max);
}

function ruleBuilder_() {
  return SpreadsheetApp.newConditionalFormatRule();
}

/** A class as a rule's look: fill (if any) and text color; bold unless told otherwise. `faded` only dims, never bolds. */
function paint_(builder, className, bold) {
  var c = FORMAT_CLASS[className];
  if (c[0]) builder.setBackground(c[0]);
  builder.setFontColor(c[1]);
  if (bold !== false && className !== 'faded' && className !== 'zero') builder.setBold(true);
  return builder;
}

/** Writes to the top-left cell and then merges: a merged block keeps one cell, and a formula in every cell would double up. */
function mergeInto_(sheet, a1, content) {
  var block = sheet.getRange(a1);
  var first = block.getCell(1, 1);
  if (typeof content === 'string' && content.charAt(0) === '=') first.setFormula(content); else first.setValue(content);
  if (block.getNumRows() * block.getNumColumns() > 1) block.merge();
  return block;
}

/** Chips for a block with its count in column B: a zero prints plain, because color belongs to what exists. */
function countChips_(range, firstRow, map) {
  return [ruleFormula_([range], '=$B' + firstRow + '=0', 'zero', false)].concat(rulesByValue_(range, map));
}

function ruleText_(range, value, className) {
  return paint_(ruleBuilder_().whenTextEqualTo(value).setRanges([range]), className).build();
}

function ruleFormula_(ranges, formula, className, bold) {
  return paint_(ruleBuilder_().whenFormulaSatisfied(formula).setRanges(ranges), className, bold).build();
}

/** One text-equals rule per value of the map, in map order (the first rule of a cell wins, and values never overlap). */
function rulesByValue_(range, map) {
  return Object.keys(map).map(function (value) { return ruleText_(range, value, map[value]); });
}

function listRule_(values, allowInvalid, help) {
  return SpreadsheetApp.newDataValidation().requireValueInList(values, true).setAllowInvalid(allowInvalid).setHelpText(help).build();
}

function headStyle_(bold, size, color) {
  return SpreadsheetApp.newTextStyle().setBold(bold).setFontSize(size).setForegroundColor(color).setFontFamily(FORMAT_FONT).build();
}

/** Header cell: the label in bold and, when there is help, a second small line under it. */
function headerRich_(label, help) {
  var text = help ? label + '\n' + help : label;
  var b = SpreadsheetApp.newRichTextValue().setText(text).setTextStyle(0, label.length, headStyle_(true, 10, FORMAT_INK));
  if (help) b.setTextStyle(label.length + 1, text.length, headStyle_(false, 9, FORMAT_MUTED));
  return b.build();
}

/**
 * Hours to ADD to the sheet's local clock to get UTC (3 for Buenos Aires). `sent.ts` is stored in UTC, so the "today" and
 * "last hour" formulas shift the local day by this number. Set once per restyle(); Argentina has no daylight saving.
 */
function utcShiftHours_() {
  var tz = SpreadsheetApp.getActive().getSpreadsheetTimeZone();
  var z = Utilities.formatDate(new Date(), tz, 'Z');
  var minutes = (z.charAt(0) === '-' ? -1 : 1) * (Number(z.slice(1, 3)) * 60 + Number(z.slice(3, 5)));
  return -minutes / 60;
}

/** Formula text of an ISO UTC stamp (the way Code.gs writes `ts`) for a local serial expression. */
function isoStamp_(serial, shift) {
  var s = '(' + serial + '+(' + shift + ')/24)';
  return 'TEXT(' + s + ',"yyyy-mm-dd")&"T"&TEXT(' + s + ',"hh:mm:ss")&".000Z"';
}

function sentRange_(name) {
  var l = tabL_(SENT_COLUMNS, name);
  return SENT_SHEET + '!$' + l + '$2:$' + l;
}

function queueRange_(name) {
  var l = tabL_(QUEUE_COLUMNS, name);
  return QUEUE_SHEET + '!$' + l + '$2:$' + l;
}

/** Number of `sent` rows with this result in the Buenos Aires calendar day (optionally one tier). */
function sentTodayFormula_(result, tier, shift) {
  var ts = sentRange_('ts');
  return 'SUMPRODUCT((' + sentRange_('result') + '="' + result + '")' +
    (tier ? '*(' + sentRange_('tier') + '="' + tier + '")' : '') +
    '*(' + ts + '>=' + isoStamp_('TODAY()', shift) + ')*(' + ts + '<' + isoStamp_('TODAY()+1', shift) + '))';
}

function sentLastHourFormula_(shift) {
  return 'SUMPRODUCT((' + sentRange_('result') + '="sent")*(' + sentRange_('ts') + '>=' + isoStamp_('NOW()-1/24', shift) + '))';
}

/**
 * Formula text that trims like String.trim() in Code.gs (controlOf_ and queueState_ trim every value they read). The
 * sheet's own TRIM strips only plain spaces, so a value ending in a non-breaking space would read as `yes` to the server
 * and as something else on screen. REGEXREPLACE strips the characters trim() strips (RE2 syntax, so \x{...}).
 */
function trimJs_(expr) {
  var ws = '[\\s\\x{000b}\\x{00a0}\\x{1680}\\x{2000}-\\x{200a}\\x{2028}\\x{2029}\\x{202f}\\x{205f}\\x{3000}\\x{feff}]';
  return 'REGEXREPLACE(' + expr + '&"","^' + ws + '+|' + ws + '+$","")';
}

/** True (as sheet formula text) when a trimmed decision cell expression is one the server and the sender understand. */
function decidedExpr_(dec) {
  var words = FORMAT_QUEUE_DECISIONS.map(function (v) { return 'LOWER(' + dec + ')="' + v + '"'; });
  return 'OR(' + words.join(',') + ',LEFT(LOWER(' + dec + '),7)="answer:")';
}

/** Open cases: queue rows with an id and no understood decision (a mistyped decision is still waiting for the reader). */
function openCasesFormula_() {
  var d = trimJs_(queueRange_('decision'));
  var decided = FORMAT_QUEUE_DECISIONS.map(function (v) { return '(LOWER(' + d + ')="' + v + '")'; }).join('+') +
    '+(LEFT(LOWER(' + d + '),7)="answer:")';
  return 'SUMPRODUCT((' + queueRange_('id') + '<>"")*((' + decided + ')=0))';
}

/** The value cell of a control key, read by key text like controlRaw_ does (not by position). */
function ctl_(key) {
  return 'INDEX(' + CONTROL_SHEET + '!$B$2:$B,MATCH("' + key + '",' + CONTROL_SHEET + '!$A$2:$A,0))';
}

function ctlCap_(key, ceiling) {
  return 'IFERROR(LET(t,' + trimJs_(ctl_(key)) + ',IF(REGEXMATCH(t,"^\\d{1,4}$"),MIN(VALUE(t),' + ceiling + '),0)),0)';
}

/** Header, widths, fonts, alignment, notes, frozen row, tab color and the folded groups of one table tab. */
function styleTable_(sheet, columns, cfg, tabColor, frozenUpTo, groups, labels) {
  var n = columns.length;
  var rows = sheet.getMaxRows();
  var all = sheet.getRange(1, 1, rows, n);
  var head = sheet.getRange(1, 1, 1, n);
  all.clearFormat();
  all.setNumberFormat('@');
  sheet.getRange(1, 1, rows, sheet.getMaxColumns()).clearDataValidations();
  sheet.getRange(2, 1, rows - 1, n).setFontFamily(FORMAT_FONT).setFontSize(10).setFontColor(FORMAT_INK)
    .setVerticalAlignment('middle').setHorizontalAlignment('left').setWrapStrategy(SpreadsheetApp.WrapStrategy.CLIP).setBackground(null);

  var richHeader = !labels;
  var richRow = [], labelRow = [], noteRow = [];
  columns.forEach(function (name, i) {
    var c = cfg[name] || {};
    var label = c.label || name;
    var pos = i + 1;
    labelRow.push(label);
    richRow.push(headerRich_(label, c.help || ''));
    noteRow.push(c.note || '');
    sheet.setColumnWidth(pos, c.width || 100);
    var body = sheet.getRange(2, pos, rows - 1, 1);
    if (c.mono) body.setFontFamily(FORMAT_MONO).setFontSize(9);
    if (c.bold) body.setFontWeight('bold');
    if (c.wrap) body.setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);
    if (c.center) sheet.getRange(1, pos, rows, 1).setHorizontalAlignment('center');
    if (c.link) body.setNumberFormat(';;;"open"').setFontColor(FORMAT_MUTED).setFontSize(9).setFontLine('none');
  });
  if (richHeader) head.setRichTextValues([richRow]); else head.setValues([labelRow]);
  head.setNotes([noteRow]);
  head.setBackground(FORMAT_PAPER).setVerticalAlignment('middle').setWrap(true);
  if (!richHeader) head.setFontFamily(FORMAT_FONT).setFontSize(10).setFontWeight('bold').setFontColor(FORMAT_INK);
  head.setBorder(null, null, true, null, null, null, tabColor, SpreadsheetApp.BorderStyle.SOLID_THICK);
  sheet.setRowHeight(1, richHeader ? 46 : 36);
  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(frozenUpTo ? columns.indexOf(frozenUpTo) + 1 : 0);
  sheet.setTabColor(tabColor);

  // Technical columns folded away. Start from no groups so a column inserted next to one cannot inherit it.
  ungroupAll_(sheet, n);
  groups.forEach(function (names) {
    var first = columns.indexOf(names[0]) + 1;
    sheet.getRange(1, first, 1, names.length).shiftColumnGroupDepth(1);
    var group = sheet.getColumnGroup(first, 1);
    if (group) group.collapse();
  });
}

// ---------------------------------------------------------------------------------------------
// jobs
// ---------------------------------------------------------------------------------------------

/**
 * The runs of neighbouring columns to fold away behind one + each: the technical columns always, plus any column of
 * FORMAT_JOBS_FOLD_IF_EMPTY that is blank or `unknown` on at least FORMAT_FOLD_SHARE of the rows (decided from the data on
 * every run, read only). With no rows yet nothing extra folds.
 */
function jobsFoldRuns_(sheet) {
  var fold = {};
  FORMAT_JOBS_GROUPS.forEach(function (g) { g.forEach(function (name) { fold[name] = true; }); });
  var last = sheet.getLastRow();
  if (last >= 2) {
    var values = sheet.getRange(2, 1, last - 1, COLUMNS.length).getValues();
    FORMAT_JOBS_FOLD_IF_EMPTY.forEach(function (name) {
      var at = col_(name) - 1;
      var quiet = 0;
      values.forEach(function (row) {
        var v = String(row[at]).trim();
        if (v === '' || v === 'unknown') quiet++;
      });
      if (quiet / values.length >= FORMAT_FOLD_SHARE) fold[name] = true;
    });
  }
  var runs = [];
  var run = null;
  COLUMNS.forEach(function (name) {
    if (!fold[name]) { run = null; return; }
    if (run) run.push(name); else { run = [name]; runs.push(run); }
  });
  return runs;
}

function styleJobs_(sheet) {
  var n = COLUMNS.length;
  ensureRows_(sheet, 1000);
  var rows = sheet.getMaxRows();

  // Sort first (with no filter in the way), so the filter is created over the sorted rows.
  var oldFilter = sheet.getFilter();
  if (oldFilter) oldFilter.remove();
  sortJobs_(sheet);

  styleTable_(sheet, COLUMNS, FORMAT_JOBS, FORMAT_TAB_COLORS.jobs, FORMAT_JOBS_FROZEN_UP_TO, jobsFoldRuns_(sheet), true);
  // Plain text stays: ids and dates must never be reinterpreted by the sheet. Rank is the one number.
  sheet.getRange(1, col_('rank'), rows, 1).setNumberFormat('0');
  sheet.getRange(2, col_('url'), rows - 1, 1).setNumberFormat(';;;"open"');
  sheet.setRowHeights(2, rows - 1, 24);

  function rangeOf(name) { return sheet.getRange(2, col_(name), rows - 1, 1); }
  var rules = [];
  function chips(name, map) { rules = rules.concat(rulesByValue_(rangeOf(name), map)); }
  chips('tier', FORMAT_TIER_CLASS);
  chips('status', FORMAT_STATUS_CLASS);
  chips('decision', FORMAT_DECISION_CLASS);
  chips('legitimacy', FORMAT_LEGIT_CLASS);
  chips('modality', FORMAT_MODALITY_CLASS);
  chips('contract', FORMAT_CONTRACT_CLASS);
  chips('confidence', FORMAT_CONFIDENCE_CLASS);

  var s = '$' + L_('score') + '2';
  var num = 'IFERROR(VALUE(' + s + '),-1)';
  var scoreRange = [rangeOf('score')];
  rules.push(ruleFormula_(scoreRange, '=AND(' + s + '<>"",' + num + '>=4.5)', 'doneStrong'));
  rules.push(ruleFormula_(scoreRange, '=AND(' + s + '<>"",' + num + '>=4)', 'done'));
  rules.push(ruleFormula_(scoreRange, '=AND(' + s + '<>"",' + num + '>=3)', 'live'));
  rules.push(ruleFormula_(scoreRange, '=AND(' + s + '<>"",' + num + '>=0,' + num + '<3)', 'quiet'));
  var st = '$' + L_('status') + '2';
  var due = '$' + L_('followup_due') + '2';
  rules.push(ruleFormula_([rangeOf('followup_due')],
    '=AND(' + st + '="applied",' + due + '<>"",' + due + '<=TEXT(TODAY(),"yyyy-mm-dd"))', 'live'));
  // Dead rows are dimmed (last, so the chips above keep their own colors).
  rules.push(ruleFormula_([sheet.getRange(2, 1, rows - 1, n)],
    '=OR(' + st + '="skipped",' + st + '="closed",' + st + '="no-reply")', 'faded', false));
  sheet.setConditionalFormatRules(rules);

  // The only list on this tab. Strict: a decision that is not in the list would make every later update of the row fail.
  rangeOf('decision').setDataValidation(listRule_(FORMAT_JOBS_DECISIONS, false, 'Pick Apply, Consider, Research first or Skip.'));

  sheet.getRange(1, 1, rows, n).createFilter();
}

// ---------------------------------------------------------------------------------------------
// control
// ---------------------------------------------------------------------------------------------

/** The "Right now" formula of a control row (r is the sheet row). Anything unreadable says so: the code closes the gate. */
function controlNow_(key, r, shift) {
  var t = trimJs_('$B' + r);
  var unreadable = '"Unreadable, so ';
  switch (key) {
    case 'enabled':
      return '=IF(LOWER(' + t + ')="yes","SENDING IS ON",IF(LOWER(' + t + ')="no","SENDING IS OFF",' + unreadable + 'sending is off"))';
    case 'cap_low':
    case 'cap_mid':
      var tier = key === 'cap_low' ? 'low' : 'mid';
      var ceiling = key === 'cap_low' ? CAP_CEILING.low : CAP_CEILING.mid;
      return '=IFERROR(LET(t,' + t + ',IF(REGEXMATCH(t,"^\\d{1,4}$"),"Sent today: "&' + sentTodayFormula_('sent', tier, shift) +
        '&". Limit: "&MIN(VALUE(t),' + ceiling + ')&" for ' + tier + ' tier.",' + unreadable + 'the limit is 0")),"Cannot read the sent tab")';
    case 'per_hour':
      return '=IFERROR(LET(t,' + t + ',IF(REGEXMATCH(t,"^\\d{1,6}$"),"Sent in the last hour: "&' + sentLastHourFormula_(shift) +
        '&". Limit: "&VALUE(t)&".",' + unreadable + 'the limit is 0")),"Cannot read the sent tab")';
    case 'window':
      // The same bounds as controlOf_: hours up to 24, minutes under 60, start before end. Anything else is unreadable.
      // LET names must not look like a cell reference (h1 would be H1), so they are ha, ma, hb, mb.
      return '=IFERROR(LET(t,' + t + ',a,REGEXEXTRACT(t,"^(\\d{1,2}):(\\d{2})\\D+(\\d{1,2}):(\\d{2})$"),' +
        'ha,VALUE(INDEX(a,1,1)),ma,VALUE(INDEX(a,1,2)),hb,VALUE(INDEX(a,1,3)),mb,VALUE(INDEX(a,1,4)),' +
        'f,ha*60+ma,u,hb*60+mb,n,HOUR(NOW())*60+MINUTE(NOW()),' +
        'IF(AND(ha<=24,hb<=24,ma<60,mb<60,f<u),IF(AND(n>=f,n<u),"Open now","Closed now")&", it is "&TEXT(NOW(),"HH:mm"),' +
        unreadable + 'sending is off")),' + unreadable + 'sending is off")';
    case 'wave':
      return '=IF(' + t + '="","No wave requested","Requested: "&$B' + r + '&" (nothing reads it yet)")';
    case 'wave_n':
      return '=IF(' + t + '="","No size set","Size: "&$B' + r + '&" (nothing reads it yet)")';
    default:
      return '';
  }
}

function styleControl_(sheet) {
  var shift = utcShiftHours_();
  var rows = sheet.getMaxRows();
  var last = sheet.getLastRow();
  var keys = last >= 2 ? sheet.getRange(2, 1, last - 1, 1).getValues() : [];

  // Columns A and B keep the plain text format setupSender() gave them; C onward is ours and holds formulas.
  sheet.getRange(1, 1, rows, 8).clearFormat();
  sheet.getRange(1, 1, rows, 2).setNumberFormat('@');
  sheet.getRange(1, 1, rows, sheet.getMaxColumns()).clearDataValidations();
  sheet.getRange(1, 1, rows, 8).setFontFamily(FORMAT_FONT).setFontSize(10).setFontColor(FORMAT_INK).setVerticalAlignment('middle')
    .setHorizontalAlignment('left').setWrapStrategy(SpreadsheetApp.WrapStrategy.WRAP);
  [215, 150, 250, 330, 215, 16, 150, 56].forEach(function (w, i) { sheet.setColumnWidth(i + 1, w); });
  sheet.setHiddenGridlines(true);

  var head = sheet.getRange(1, 1, 1, 5);
  head.setRichTextValues([[headerRich_('Setting', 'the code name is in brackets'), headerRich_('Value', 'you edit this column'),
    headerRich_('Right now', 'live, read only'), headerRich_('What it does', 'and what changes if you edit it'),
    headerRich_('Allowed values', 'anything else is not understood')]]);
  head.setBackground(FORMAT_PAPER).setVerticalAlignment('middle')
    .setBorder(null, null, true, null, null, null, FORMAT_TAB_COLORS.control, SpreadsheetApp.BorderStyle.SOLID_THICK);
  sheet.getRange(1, 2, 1, 1).setHorizontalAlignment('center');
  sheet.getRange(1, 3).setNote('Counts come from the sent tab. The server also counts applications that are still in progress, so it can stop a little before these numbers say.');
  sheet.setRowHeight(1, 46);
  sheet.setFrozenRows(1);
  sheet.setFrozenColumns(0);
  sheet.setTabColor(FORMAT_TAB_COLORS.control);

  var rules = [];
  keys.forEach(function (row, i) {
    var r = i + 2;
    var key = String(row[0]).trim();
    var spec = FORMAT_CONTROL[key];
    if (!spec) return;
    var value = sheet.getRange(r, 2);
    sheet.getRange(r, 1).setNumberFormat('"' + spec.label + ' ("@")"').setFontWeight('bold');
    if (spec.muted) {
      // Not wired to anything yet: no input box, no berry, so the row does not invite typing.
      sheet.getRange(r, 1).setFontColor(FORMAT_FADED);
      value.setFontColor(FORMAT_FADED).setFontSize(11).setHorizontalAlignment('center').setBackground(FORMAT_PAPER);
    } else {
      value.setFontColor(FORMAT_BERRY).setFontWeight('bold').setFontSize(spec.size || 14).setHorizontalAlignment('center')
        .setBackground('#ffffff').setBorder(true, true, true, true, null, null, '#a8a395', SpreadsheetApp.BorderStyle.SOLID);
    }
    if (spec.unit) value.setNumberFormat('@"' + spec.unit + '"');
    var now = controlNow_(key, r, shift);
    if (now) sheet.getRange(r, 3).setFormula(now).setFontColor(FORMAT_MUTED).setFontSize(key === 'enabled' ? 12 : 10)
      .setFontWeight(key === 'enabled' ? 'bold' : 'normal');
    sheet.getRange(r, 4).setValue(spec.does).setFontColor(spec.muted ? FORMAT_FADED : FORMAT_INK);
    sheet.getRange(r, 5).setValue(spec.allowed).setFontColor(spec.muted ? FORMAT_FADED : FORMAT_MUTED);
    sheet.getRange(r, 1, 1, 5).setBorder(null, null, true, null, null, null, FORMAT_HAIRLINE, SpreadsheetApp.BorderStyle.SOLID);
    sheet.setRowHeight(r, key === 'enabled' ? 60 : 52);
    if (key === 'enabled') {
      var pair = [sheet.getRange(r, 2), sheet.getRange(r, 3)];
      var t = trimJs_('$B' + r);
      rules.push(ruleFormula_(pair, '=LOWER(' + t + ')="yes"', 'doneStrong'));
      rules.push(ruleFormula_(pair, '=LOWER(' + t + ')="no"', 'quiet'));
      // The one switch: a list, so it can only say yes or no. A list validation never rewrites the cell.
      value.setDataValidation(listRule_(FORMAT_ENABLED_VALUES, false, 'yes turns automatic sending on. no turns it off.'));
    }
    rules.push(ruleFormula_([sheet.getRange(r, 2, 1, 2)], '=LEFT($C' + r + ',10)="Unreadable"', 'bad'));
  });

  // Today (read only): where the day stands. Rows 1 to 6 only, so the last row with data never moves (the code reads
  // control from row 2 to the last row). Not written on a control tab that has no keys (see KNOWN LIMIT in the header).
  if (keys.length) {
    sheet.getRange(1, 7, 1, 1).setRichTextValue(headerRich_('Today', 'Buenos Aires day'));
    sheet.getRange(1, 7, 1, 2).setBackground(FORMAT_PAPER)
      .setBorder(null, null, true, null, null, null, FORMAT_TAB_COLORS.control, SpreadsheetApp.BorderStyle.SOLID_THICK);
    var block = [
      ['Sent', '=IFERROR(' + sentTodayFormula_('sent', '', shift) + ',0)'],
      ['Sending now', '=IFERROR(COUNTIF(' + SHEET_NAME + '!$' + L_('status') + '$2:$' + L_('status') + ',"sending"),0)'],
      ['Failed, to queue', '=IFERROR(' + sentTodayFormula_('failed', '', shift) + ',0)'],
      ['Ignored', '=IFERROR(' + sentTodayFormula_('ignore', '', shift) + ',0)'],
      ['Waiting on you', '=IFERROR(' + openCasesFormula_() + ',0)']
    ];
    block.forEach(function (line, i) {
      sheet.getRange(2 + i, 7).setValue(line[0]).setFontColor(FORMAT_MUTED);
      sheet.getRange(2 + i, 8).setFormula(line[1]).setFontSize(16).setFontWeight('bold').setHorizontalAlignment('right').setNumberFormat('0');
    });
  }
  sheet.setConditionalFormatRules(rules);
}

// ---------------------------------------------------------------------------------------------
// queue, answers, sent
// ---------------------------------------------------------------------------------------------

function styleQueue_(sheet) {
  ensureRows_(sheet, 500);
  var rows = sheet.getMaxRows();
  var n = QUEUE_COLUMNS.length;
  styleTable_(sheet, QUEUE_COLUMNS, FORMAT_QUEUE, FORMAT_TAB_COLORS.queue, 'company', FORMAT_QUEUE_FOLDED, false);
  var L = function (name) { return tabL_(QUEUE_COLUMNS, name); };
  function rangeOf(name) { return sheet.getRange(2, QUEUE_COLUMNS.indexOf(name) + 1, rows - 1, 1); }
  var id = '$' + L('id') + '2';
  var dec = trimJs_('$' + L('decision') + '2');
  var decided = decidedExpr_(dec);
  var decRange = rangeOf('decision');
  var rules = [];
  // The decision cell first (it is the place of action), then the row. Only a decision the server understands closes a case.
  rules.push(ruleFormula_([decRange], '=AND(' + id + '<>"",NOT(' + decided + '))', 'you'));
  rules = rules.concat(rulesByValue_(decRange, FORMAT_QUEUE_DECISION_CLASS));
  rules.push(ruleFormula_([decRange], '=LEFT(LOWER(' + dec + '),7)="answer:"', 'done'));
  rules = rules.concat(rulesByValue_(rangeOf('reason'), FORMAT_REASON_CLASS));
  var left = sheet.getRange(2, 1, rows - 1, n - 1);
  rules.push(ruleFormula_([left], '=AND(' + id + '<>"",NOT(' + decided + '))', 'open', false));
  rules.push(ruleFormula_([sheet.getRange(2, 1, rows - 1, n)], '=AND(' + id + '<>"",' + decided + ')', 'faded', false));
  sheet.setConditionalFormatRules(rules);

  // Free text `answer: ...` is a legitimate value, so this list only warns, it never rejects. The help text is shown in the note.
  decRange.setDataValidation(listRule_(FORMAT_QUEUE_DECISIONS, true, 'Pick one, or write answer: your text'));
  sheet.getRange(1, QUEUE_COLUMNS.indexOf('decision') + 1).setBackground(FORMAT_CLASS.you[0]);
}

function styleAnswers_(sheet) {
  ensureRows_(sheet, 200);
  styleTable_(sheet, ANSWERS_COLUMNS, FORMAT_ANSWERS, FORMAT_TAB_COLORS.answers, '', [], false);
  sheet.setConditionalFormatRules([]);
}

function styleSent_(sheet) {
  ensureRows_(sheet, 1000);
  var rows = sheet.getMaxRows();
  var n = SENT_COLUMNS.length;
  styleTable_(sheet, SENT_COLUMNS, FORMAT_SENT, FORMAT_TAB_COLORS.sent, 'company', FORMAT_SENT_FOLDED, false);
  sheet.setRowHeights(2, rows - 1, 24);
  var L = function (name) { return tabL_(SENT_COLUMNS, name); };
  function rangeOf(name) { return sheet.getRange(2, SENT_COLUMNS.indexOf(name) + 1, rows - 1, 1); }
  var rules = [];
  rules = rules.concat(rulesByValue_(rangeOf('result'), FORMAT_RESULT_CLASS));
  rules = rules.concat(rulesByValue_(rangeOf('tier'), FORMAT_TIER_CLASS));
  rules.push(ruleFormula_([sheet.getRange(2, 1, rows - 1, n)], '=$' + L('result') + '2="ignore"', 'faded', false));
  sheet.setConditionalFormatRules(rules);

  // The full message in a note, for the rows that exist now. Only notes: no cell value is touched.
  var last = sheet.getLastRow();
  if (last >= 2) {
    var tc = SENT_COLUMNS.indexOf('text') + 1;
    var texts = sheet.getRange(2, tc, last - 1, 1).getValues();
    sheet.getRange(2, tc, last - 1, 1).setNotes(texts.map(function (t) { return [String(t[0]).length > 36 ? String(t[0]) : '']; }));
  }
}

// ---------------------------------------------------------------------------------------------
// Panel
// ---------------------------------------------------------------------------------------------

function stylePanel_(ss) {
  var p = ss.getSheetByName('Panel') || ss.insertSheet('Panel');
  var shift = utcShiftHours_();
  p.getDataRange().breakApart();
  p.clear();
  p.clearConditionalFormatRules();
  p.setTabColor(FORMAT_TAB_COLORS.panel);
  p.setHiddenGridlines(true);
  p.setFrozenRows(0);
  var area = p.getRange(1, 1, p.getMaxRows(), p.getMaxColumns());
  area.setFontFamily(FORMAT_FONT).setFontSize(10).setFontColor(FORMAT_INK).setVerticalAlignment('middle');
  [150, 64, 150, 28, 64, 56, 170, 300, 170, 100, 70].forEach(function (w, i) { p.setColumnWidth(i + 1, w); });

  var LAST = L_('recorded_by');                       // the table is read from column A to the last column
  var T = SHEET_NAME + '!$A$2:$' + LAST;
  var S = SHEET_NAME + '!$' + L_('status') + '$2:$' + L_('status');
  var LT = L_('tier'), LD = L_('decision');
  function q_(name) { return L_(name); }              // sheet letter of a column, for QUERY strings
  var today = 'TEXT(TODAY(),"yyyy-mm-dd")';
  var rules = [];

  // Title, question and the sending state read from `control` (same fail-closed reading as the code).
  p.getRange('A1').setValue('Job hunting').setFontSize(20).setFontWeight('bold');
  p.getRange('A2').setValue('How is the search going, and what needs me?').setFontSize(11).setFontColor(FORMAT_MUTED);
  p.setRowHeight(1, 40);
  p.setRowHeight(2, 24);
  p.setRowHeight(3, 10);
  mergeInto_(p, 'J1:K1', '=IFERROR(IF(LOWER(' + trimJs_(ctl_('enabled')) + ')="yes","SENDING IS ON","SENDING IS OFF"),"SENDING IS OFF")')
    .setFontWeight('bold').setFontSize(11).setHorizontalAlignment('center');
  rules.push(ruleFormula_([p.getRange('J1:K1')], '=$J$1="SENDING IS ON"', 'doneStrong'));
  rules.push(ruleFormula_([p.getRange('J1:K1')], '=$J$1<>"SENDING IS ON"', 'quiet'));
  mergeInto_(p, 'I2:K2', '=IFERROR("Sent today: "&' + sentTodayFormula_('sent', '', shift) + '&". Daily limit: "&(' + ctlCap_('cap_low', CAP_CEILING.low) + '+' +
    ctlCap_('cap_mid', CAP_CEILING.mid) + ')&".","")').setFontColor(FORMAT_MUTED).setHorizontalAlignment('right');

  // The answer to the question: four figures, the first one the biggest. Zero prints as zero, in grey.
  function figure(label, labelRange, numberRange, hintRange, big, formula, hint) {
    mergeInto_(p, labelRange, label).setFontColor(FORMAT_MUTED).setFontWeight('bold');
    var num = mergeInto_(p, numberRange, formula);
    num.setFontSize(big ? 34 : 22).setFontWeight('bold').setHorizontalAlignment('left').setNumberFormat('0').setFontColor(FORMAT_BERRY);
    rules.push(ruleFormula_([num], '=' + numberRange.split(':')[0] + '=0', 'faded', true));
    mergeInto_(p, hintRange, hint).setFontColor(FORMAT_MUTED).setFontSize(9);
  }
  var applied = 'COUNTIF(' + S + ',"applied")+COUNTIF(' + S + ',"replied")+COUNTIF(' + S + ',"interview")+COUNTIF(' + S + ',"offer")+COUNTIF(' + S + ',"rejected")+COUNTIF(' + S + ',"no-reply")';
  figure('Waiting on you', 'A4:C4', 'A5:C5', 'A6:C6', true, '=IFERROR(' + openCasesFormula_() + ',0)',
    '=IF(A5=0,"Nothing in the queue is waiting for a decision",A5&IF(A5=1," case in the queue needs"," cases in the queue need")&" your decision")');
  figure('Follow-ups due', 'E4:G4', 'E5:G5', 'E6:G6', false,
    '=IFERROR(QUERY(' + T + ',"select count(A) where ' + q_('status') + ' = \'applied\' and ' + q_('followup_due') + ' <> \'\' and ' + q_('followup_due') +
    ' <= \'"&' + today + '&"\' label count(A) \'\'",0),0)',
    '=IF(E5=0,"No applied lead has reached its follow-up date","applied leads at or past their follow-up date")');
  figure('Drafts to review', 'H4:H4', 'H5:H5', 'H6:H6', false, '=IFERROR(COUNTIF(' + S + ',"drafted"),0)',
    '=IF(H5=0,"No lead has drafts waiting for your approval","leads with drafts ready for your approval")');
  figure('Replies', 'I4:K4', 'I5:K5', 'I6:K6', false,
    '=IFERROR(COUNTIF(' + S + ',"replied")+COUNTIF(' + S + ',"interview")+COUNTIF(' + S + ',"offer"),0)',
    '=IF(I5=0,"No reply yet, out of "&(' + applied + ')&" applications","replied, interview or offer, out of "&(' + applied + ')&" applications")');
  p.setRowHeight(4, 22);
  p.setRowHeight(5, 50);
  p.setRowHeight(6, 20);
  p.setRowHeight(7, 12);
  p.setRowHeights(8, 42, 24);

  function section(a1, text, bottomRange) {
    p.getRange(a1).setValue(text).setFontSize(11).setFontWeight('bold');
    p.getRange(bottomRange).setBorder(null, null, true, null, null, null, FORMAT_INK, SpreadsheetApp.BorderStyle.SOLID_MEDIUM);
  }
  function columnHead(a1, labels) {
    p.getRange(a1).setValues([labels]).setFontWeight('bold').setFontSize(9).setFontColor(FORMAT_MUTED).setBackground(FORMAT_PAPER);
  }

  // Funnel by status: chip, count, bar (berry for the pipeline, grey for what is closed out).
  section('A8', 'Where the leads are', 'A8:C8');
  var LS = L_('status');
  FORMAT_FUNNEL.forEach(function (name, i) {
    var r = 9 + i;
    var quiet = FORMAT_FUNNEL_QUIET.indexOf(name) >= 0;
    p.getRange(r, 1).setValue(name);
    p.getRange(r, 2).setFormula('=COUNTIF(' + SHEET_NAME + '!$' + LS + '$2:$' + LS + ',A' + r + ')').setHorizontalAlignment('right').setFontWeight('bold');
    p.getRange(r, 3).setFormula('=IFERROR(SPARKLINE(B' + r + ',{"charttype","bar";"max",MAX(1,MAX($B$9:$B$22));"color1","' + (quiet ? FORMAT_BAR_QUIET : FORMAT_BERRY) + '"}),"")');
  });
  rules = rules.concat(countChips_(p.getRange('A9:A22'), 9, FORMAT_STATUS_CLASS));
  var funnelEnd = 9 + FORMAT_FUNNEL.length - 1;

  // By tier and by decision, with the baseline (share of all leads) named in words.
  var tiers = ['top', 'high', 'mid', 'low', 'ignore'];
  section('A24', 'By tier', 'A24:C24');
  tiers.forEach(function (name, i) {
    var r = 25 + i;
    p.getRange(r, 1).setValue(name);
    p.getRange(r, 2).setFormula('=COUNTIF(' + SHEET_NAME + '!$' + LT + '$2:$' + LT + ',A' + r + ')').setHorizontalAlignment('right').setFontWeight('bold');
    p.getRange(r, 3).setFormula('=IFERROR(TEXT(B' + r + '/SUM($B$25:$B$29),"0%")&" of tiered leads","")').setFontColor(FORMAT_MUTED).setFontSize(9);
  });
  rules = rules.concat(countChips_(p.getRange('A25:A29'), 25, FORMAT_TIER_CLASS));
  var decisions = Object.keys(FORMAT_DECISION_CLASS);
  section('A31', 'By decision', 'A31:C31');
  decisions.forEach(function (name, i) {
    var r = 32 + i;
    p.getRange(r, 1).setValue(name);
    p.getRange(r, 2).setFormula('=COUNTIF(' + SHEET_NAME + '!$' + LD + '$2:$' + LD + ',A' + r + ')').setHorizontalAlignment('right').setFontWeight('bold');
  });
  rules = rules.concat(countChips_(p.getRange('A32:A35'), 32, FORMAT_DECISION_CLASS));

  // The three live lists on the right. Same columns in each, so the eye keeps its place.
  function list(headRow, title, labels, formula, rows) {
    section('E' + headRow, title, 'E' + headRow + ':K' + headRow);
    columnHead('E' + (headRow + 1) + ':K' + (headRow + 1), labels);
    p.getRange('E' + (headRow + 2)).setFormula(formula);
    var first = headRow + 2, lastRow = headRow + 1 + rows;
    p.getRange('E' + first + ':F' + lastRow).setHorizontalAlignment('center').setFontWeight('bold');
    p.getRange('G' + first + ':I' + lastRow).setWrapStrategy(SpreadsheetApp.WrapStrategy.CLIP);
    p.getRange('K' + first + ':K' + lastRow).setNumberFormat(';;;"open"').setFontColor(FORMAT_MUTED).setFontSize(9).setFontLine('none')
      .setHorizontalAlignment('center').setWrapStrategy(SpreadsheetApp.WrapStrategy.CLIP);
    p.getRange('E' + first + ':K' + lastRow).setVerticalAlignment('middle');
    p.setRowHeights(first, rows, 24);
    return [first, lastRow];
  }
  var cols = [q_('tier'), q_('rank'), q_('company'), q_('title'), q_('location'), q_('status'), q_('url')].join(', ');
  var best = list(8, 'Best open leads: top and high tier', ['Tier', 'Rank', 'Company', 'Role', 'Location', 'Status', 'Link'],
    '=IFERROR(QUERY(' + T + ',"select ' + cols + ' where (' + q_('tier') + ' = \'top\' or ' + q_('tier') + ' = \'high\') and ' + q_('status') +
    ' matches \'' + FORMAT_OPEN_STATUSES + '\' order by ' + q_('rank') + ' desc limit 12",0),"No open top or high lead yet")', 12);
  var pool = list(23, 'Next in line for automatic sending: mid and low tier',
    ['Tier', 'Rank', 'Company', 'Role', 'Location', 'Status', 'Link'],
    '=IFERROR(QUERY(' + T + ',"select ' + cols + ' where (' + q_('tier') + ' = \'mid\' or ' + q_('tier') + ' = \'low\') and ' + q_('status') +
    ' = \'triaged\' and ' + q_('notes') + ' starts with \'triage PASS\' order by ' + q_('rank') + ' desc limit 10",0),"No mid or low lead has passed triage")', 10);
  var dueCols = [q_('tier'), q_('rank'), q_('company'), q_('title'), q_('applied_on'), q_('followup_due'), q_('url')].join(', ');
  var due = list(36, 'Follow-ups due', ['Tier', 'Rank', 'Company', 'Role', 'Applied on', 'Due', 'Link'],
    '=IFERROR(QUERY(' + T + ',"select ' + dueCols + ' where ' + q_('status') + ' = \'applied\' and ' + q_('followup_due') + ' <> \'\' and ' + q_('followup_due') +
    ' <= \'"&' + today + '&"\' order by ' + q_('followup_due') + ' limit 10",0),"Nothing is due")', 10);
  [best, pool, due].forEach(function (b) {
    rules = rules.concat(rulesByValue_(p.getRange('E' + b[0] + ':E' + b[1]), FORMAT_TIER_CLASS));
  });
  [best, pool].forEach(function (b) {
    rules = rules.concat(rulesByValue_(p.getRange('J' + b[0] + ':J' + b[1]), FORMAT_STATUS_CLASS));
  });
  p.getRange('I' + due[0] + ':J' + due[1]).setHorizontalAlignment('left');
  p.getRange('E49').setValue('Tier and rank come from a scoring rule: a first sort, not a verdict. Moving a lead to approved or later is done by hand, outside this sheet.')
    .setFontColor(FORMAT_MUTED).setFontSize(9);
  p.setConditionalFormatRules(rules);
}
