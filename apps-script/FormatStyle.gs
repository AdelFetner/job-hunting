/**
 * Job hunting sheet: the constants and the words of the look (colors, state classes, labels, widths, help text).
 * Format.gs holds the code that applies them. Paste both files into the same Apps Script project as Code.gs; the file
 * order does not matter because nothing here runs at load time except declaring variables.
 *
 * One rule runs through every tab: the same state classes, with the same fill and text colors, mean the same thing
 * everywhere (jobs.status, queue.reason, sent.result, control.enabled):
 *   done   finished well, or switched on        green
 *   live   in progress, waiting, or due         amber
 *   you    it is your turn (the one data hue)   berry, in steps: strong fill, pale fill, text only
 *   bad    failed, closed, out of bounds        red, solid (a soft red read as the berry tint)
 *   quiet  inactive, off, dropped               warm grey
 * Tab colors come from outside that palette (teal, black, brown, blue, olive, light slate), so a tab color never reads as a
 * state. Every pair below keeps its text at WCAG AA (4.5:1) or better on its own fill. All visible text is plain English.
 */

var FORMAT_FONT = 'Chivo';
var FORMAT_MONO = 'IBM Plex Mono';
var FORMAT_INK = '#1c1b19';
var FORMAT_MUTED = '#5a5851';
var FORMAT_FADED = '#77736a';
var FORMAT_PAPER = '#f1f1ee';
var FORMAT_HAIRLINE = '#e7e5de';
var FORMAT_BERRY = '#a3195b';
var FORMAT_LINK = '#1d4ed8';
var FORMAT_BAR_QUIET = '#b9b4a6';

/** class name -> [fill, text color]. `faded` has no fill: it only dims the text. `open` tints a row that waits for you. */
var FORMAT_CLASS = {
  done: ['#d7f0e2', '#0f6b47'],
  doneStrong: ['#2ea36f', '#0d1f16'],
  live: ['#fbe9a6', '#6b4700'],
  you: ['#f6d6e5', '#5e0d33'],
  youStrong: ['#a3195b', '#ffffff'],
  youText: [null, '#a3195b'],
  bad: ['#c0262d', '#ffffff'],
  quiet: ['#e9e7e0', '#5a5851'],
  faded: [null, '#77736a'],
  zero: ['#ffffff', '#77736a'],
  open: ['#fff6dc', '#1c1b19']
};

/** value -> class name, per column. A value with no entry stays plain (no fill): the common state should not shout. */
var FORMAT_STATUS_CLASS = {
  validated: 'live', sending: 'live', drafted: 'you', replied: 'you', approved: 'done', applied: 'doneStrong',
  interview: 'youStrong', offer: 'youStrong', rejected: 'bad', skipped: 'quiet', closed: 'quiet', 'no-reply': 'quiet'
};
var FORMAT_TIER_CLASS = { top: 'youStrong', high: 'you', mid: 'youText', ignore: 'faded' };
var FORMAT_DECISION_CLASS = { 'Apply': 'done', 'Consider': 'live', 'Research first': 'live', 'Skip': 'quiet' };
var FORMAT_LEGIT_CLASS = { 'High Confidence': 'done', 'Proceed with Caution': 'live', 'Suspicious': 'bad' };
var FORMAT_MODALITY_CLASS = { remote: 'done', onsite: 'live', unknown: 'faded' };
var FORMAT_CONTRACT_CLASS = { unknown: 'faded' };
var FORMAT_CONFIDENCE_CLASS = { High: 'done', Low: 'live' };
var FORMAT_REASON_CLASS = {
  'eligibility unclear': 'you', 'unknown required field': 'you', 'same company, other posting': 'you', 'language': 'you',
  'platform account': 'live', 'unknown ATS': 'live', 'captcha': 'live', 'rate limited': 'live',
  'send failed': 'bad', 'outcome unknown': 'bad'
};
var FORMAT_RESULT_CLASS = { claimed: 'live', sent: 'doneStrong', failed: 'bad', ignore: 'quiet' };
var FORMAT_QUEUE_DECISION_CLASS = { 'send as is': 'done', 'ignore': 'quiet', 'manual': 'quiet' };
var FORMAT_QUEUE_DECISIONS = ['send as is', 'ignore', 'manual'];
var FORMAT_JOBS_DECISIONS = ['Apply', 'Consider', 'Research first', 'Skip'];
var FORMAT_ENABLED_VALUES = ['yes', 'no'];

var FORMAT_TAB_COLORS = {
  panel: '#0e7490', jobs: '#1c1b19', control: '#8a5a2b', queue: '#3b82c4', answers: '#7d8a22', sent: '#9db0c4'
};

/** The funnel order on the Panel (bars in berry up to offer, grey for what is closed out). */
var FORMAT_FUNNEL = ['found', 'triaged', 'validated', 'drafted', 'approved', 'sending', 'applied', 'replied', 'interview',
  'offer', 'rejected', 'no-reply', 'skipped', 'closed'];
var FORMAT_FUNNEL_QUIET = ['rejected', 'no-reply', 'skipped', 'closed'];
var FORMAT_OPEN_STATUSES = 'found|triaged|validated|drafted|approved|sending';

/**
 * jobs: per column, by NAME (the position comes from COLUMNS in Code.gs, so a new column cannot shift these).
 * label is the header text (only the user reads it), width in pixels, center = chips and short numbers, mono = codes,
 * link = shown as a short "open" (the cell keeps the full address), bold. A column is folded away behind a + above the
 * letters when it is in FORMAT_JOBS_GROUPS (always) or in FORMAT_JOBS_FOLD_IF_EMPTY and nearly every row is blank or `unknown`.
 */
var FORMAT_JOBS = {
  id: { label: 'ID', width: 90, mono: true, note: 'Ten characters computed from the link. Never edit it. Folded away: click the small + above the column letters to open it.' },
  tier: { label: 'Tier', width: 68, center: true, note: 'How much the lead is worth your time, from the scoring rule. top and high are applied to by hand only. mid and low may be sent automatically.' },
  rank: { label: 'Rank', width: 68, center: true, bold: true, note: '0 to 100, best first, from the same scoring rule as the tier. The table is sorted by this column every time the look is refreshed.' },
  url: { label: 'Link', width: 52, center: true, link: true, note: 'Click the cell, then the address that appears, to open the posting.' },
  company: { label: 'Company', width: 150, bold: true },
  title: { label: 'Role', width: 260 },
  source: { label: 'Source', width: 100, note: 'Where the lead was found. Folded away.' },
  location: { label: 'Location', width: 170 },
  modality: { label: 'Modality', width: 88, center: true, note: 'remote, hybrid, onsite or unknown. Folded away while nearly every row says unknown: click the small + above the column letters to open it.' },
  contract: { label: 'Contract', width: 88, center: true, note: 'contractor, employee or unknown. Folded away while nearly every row says unknown: click the small + above the column letters to open it.' },
  comp: { label: 'Comp', width: 110, note: 'Pay, as written in the posting. Folded away.' },
  posted: { label: 'Posted', width: 92, note: 'Date the posting went up. Kept as plain text yyyy-mm-dd on purpose: a date format would turn the cell into a real date.' },
  found_on: { label: 'Found on', width: 92, note: 'Date the lead entered this sheet. Folded away.' },
  status: { label: 'Status', width: 100, center: true, note: 'Where the lead is in the pipeline. Do not edit it here: moves from approved on are done by hand, outside this sheet, so the approval step cannot be skipped.' },
  score: { label: 'Score', width: 76, center: true, bold: true, note: 'Validator score, 0 to 5. Folded away while nearly every row is empty: click the small + above the column letters to open it.' },
  decision: { label: 'Decision', width: 124, center: true, note: 'Your call on the lead: Apply, Consider, Research first or Skip. Pick from the list; anything else is rejected.' },
  legitimacy: { label: 'Legitimacy', width: 150, center: true, note: 'The validator verdict on whether the posting is real. Folded away while nearly every row is empty.' },
  work_auth: { label: 'Work auth', width: 120, note: 'Whether the posting accepts a worker based in Argentina. Folded away while nearly every row is empty.' },
  confidence: { label: 'Confidence', width: 104, center: true, note: 'How sure the validator is: High, Medium or Low. Folded away while nearly every row is empty.' },
  evidence: { label: 'Evidence', width: 330, note: 'Long text is cut on purpose so every row stays one line. Click the cell to read all of it in the formula bar.' },
  gaps: { label: 'Gaps', width: 280, note: 'What the posting does not say. Click the cell to read all of it.' },
  report: { label: 'Report', width: 110, mono: true, note: 'Where the validator report is saved. Folded away.' },
  draft_dir: { label: 'Draft folder', width: 110, mono: true, note: 'Folder with the CV, letter and messages. Folded away.' },
  applied_on: { label: 'Applied on', width: 92, note: 'Filled in when the lead moves to applied, by you or by the automatic sender.' },
  channel: { label: 'Channel', width: 90, note: 'How the application went out.' },
  followup_due: { label: 'Follow-up due', width: 104, note: 'Amber when it is today or past, on an applied lead.' },
  followups_sent: { label: 'Follow-ups sent', width: 100, center: true },
  notes: { label: 'Notes', width: 280, note: 'Triage notes. Click the cell to read all of it.' },
  recorded_by: { label: 'Recorded by', width: 90, center: true, note: 'Who added the lead: pc (you) or agent (the search agent). Folded away.' }
};
var FORMAT_JOBS_GROUPS = [['id'], ['source'], ['comp'], ['found_on'], ['report', 'draft_dir'], ['recorded_by']];
var FORMAT_JOBS_FOLD_IF_EMPTY = ['modality', 'contract', 'score', 'legitimacy', 'work_auth', 'confidence'];
var FORMAT_FOLD_SHARE = 0.9;
var FORMAT_JOBS_FROZEN_UP_TO = 'title';

var FORMAT_TS_NOTE = 'Time in UTC, which is three hours ahead of Buenos Aires: 14:02 here is 11:02 on your clock. It stays in UTC because the server counts the day and the hour from this column, so it cannot be shown in local time here.';

/** queue, sent and answers: same shape as FORMAT_JOBS plus `help`, the second (small) line of the header. */
var FORMAT_QUEUE = {
  ts: { label: 'When (UTC)', help: 'cut to the minute', width: 120, mono: true, note: FORMAT_TS_NOTE },
  id: { label: 'ID', help: 'folded away', width: 90, mono: true },
  company: { label: 'Company', help: 'who', width: 150, bold: true },
  title: { label: 'Role', help: 'which posting', width: 200 },
  url: { label: 'Link', help: 'posting', width: 52, center: true, link: true },
  reason: { label: 'Why it stopped', help: 'hover for what each one means', width: 210, center: true,
    note: 'platform account: the application only goes through an account on a job platform, not an employer form.\n' +
      'unknown ATS: the form is on a system the sender cannot fill in yet.\n' +
      'captcha: the site asked for a human check. The sender never tries to get past it, and leaves that site alone for a day.\n' +
      'unknown required field: the form asks a question that has no saved answer. Write answer: your text, or add it to the answers tab.\n' +
      'eligibility unclear: the posting may not accept someone based in Argentina. Say send as is, ignore or manual.\n' +
      'same company, other posting: another posting at this company already went out in the last 7 days.\n' +
      'language: the posting is in a language there is no CV for.\n' +
      'outcome unknown: the page failed after Submit, so the application may have gone out. Check it by hand first.\n' +
      'rate limited: the site said there were too many requests. The sender waits a day.\n' +
      'send failed: the form returned an error.' },
  detail: { label: 'Detail', help: 'what exactly was missing or unclear', width: 260, wrap: true },
  options: { label: 'Options', help: 'what the sender suggests', width: 150, wrap: true },
  decision: { label: 'Your decision', help: 'pick one, or write answer: your text', width: 250, action: true,
    note: 'send as is: send it as it is, even if the same company got an application in the last 7 days (the daily limits still apply). answer: your text: the text fills the one field the form asked. ignore or manual: the sender leaves this lead alone. Empty, or anything else: still waiting for you.' }
};
var FORMAT_SENT = {
  ts: { label: 'When (UTC)', help: 'cut to the minute', width: 120, mono: true, note: FORMAT_TS_NOTE },
  id: { label: 'ID', help: 'folded away', width: 90, mono: true },
  tier: { label: 'Tier', help: 'when claimed', width: 58, center: true },
  company: { label: 'Company', help: 'who', width: 150, bold: true },
  title: { label: 'Role', help: 'which posting', width: 200 },
  url: { label: 'Link', help: 'posting', width: 52, center: true, link: true },
  ats: { label: 'Form', help: 'platform used', width: 90 },
  lang: { label: 'Lang', help: 'en or es', width: 52, center: true },
  text: { label: 'Message sent', help: 'hover for the full text', width: 240 },
  result: { label: 'Result', help: 'claimed, sent, failed, ignore', width: 96, center: true,
    note: 'claimed: the sender took the lead and is working on it (or stopped before it finished).\nsent: the application went out.\nfailed: it did not go out and the lead is back in the queue.\nignore: the lead was dropped, for example because the posting closed. This tab only ever grows: nothing in it is edited or deleted.' },
  detail: { label: 'Detail', help: 'why, when it did not send', width: 240 }
};
var FORMAT_ANSWERS = {
  pattern: { label: 'Question pattern', help: 'the form question, lowercase; it matches the whole question or its start', width: 380, wrap: true, bold: true },
  answer: { label: 'Approved answer', help: 'pasted into the field when the pattern matches', width: 520, wrap: true },
  added_on: { label: 'Added on', help: 'yyyy-mm-dd', width: 110 }
};
var FORMAT_QUEUE_FOLDED = [['id']];
var FORMAT_SENT_FOLDED = [['id']];

/**
 * control, by the KEY in column A (the code only ever reads those keys and the values next to them). label replaces the
 * key on screen through a number format; the stored text stays `enabled`, `cap_low` and so on. unit is added to the value
 * cell the same way (a text number format never changes the stored value). muted rows are not wired to anything yet.
 * `does` and `allowed` go in the columns to the right.
 */
var FORMAT_CONTROL = {
  enabled: {
    label: 'Sending switch', size: 18,
    does: 'Master switch for automatic sending. Only yes turns it on. Anything else, a typo included, keeps it off.',
    allowed: 'yes or no. Pick from the list.'
  },
  cap_low: {
    label: 'Daily limit, low tier', unit: ' per day',
    does: 'Most applications sent in one day to low tier leads, counted on the Buenos Aires calendar day. Even if you type more, 100 is the most that is ever sent.',
    allowed: 'A whole number, 0 to 100. Empty or text counts as 0, so nothing is sent for this tier.'
  },
  cap_mid: {
    label: 'Daily limit, mid tier', unit: ' per day',
    does: 'Most applications sent in one day to mid tier leads, counted on the Buenos Aires calendar day. Even if you type more, 20 is the most that is ever sent.',
    allowed: 'A whole number, 0 to 20. Empty or text counts as 0, so nothing is sent for this tier.'
  },
  per_hour: {
    label: 'Hourly limit', unit: ' per hour',
    does: 'Most applications sent in any rolling hour, low and mid tier together. 0 stops sending.',
    allowed: 'A whole number, 0 or more. Empty or text counts as 0.'
  },
  window: {
    label: 'Allowed hours, Buenos Aires',
    does: 'Sending happens only between these two times on the Buenos Aires clock. Outside them every request is refused.',
    allowed: 'HH:MM a HH:MM on a 24-hour clock, start before end. Example: 09:00 a 20:00. Anything else keeps sending off.'
  },
  wave: {
    label: 'Wave request, not wired yet', muted: true,
    does: 'Meant for asking a runner to start a wave from your phone. Nothing reads it yet, so leave it empty.',
    allowed: 'send, scan or empty.'
  },
  wave_n: {
    label: 'Wave size, not wired yet', muted: true,
    does: 'How many leads the requested wave would handle. Nothing reads it yet, so leave it empty.',
    allowed: 'A whole number, or empty.'
  }
};
