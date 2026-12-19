import type { QueueRow } from "../lib/types";

/** A word the user can write in the `decision` cell of the queue tab, and what the sender does then. */
export interface Choice {
  write: string;
  effect: string;
}

/**
 * A case in plain words: why the sender stopped, a warning when the form may already have gone out, the decisions
 * that make sense for it (only words the Sheet and the sender accept today) and, at times, one more hint.
 */
export interface CaseHelp {
  why: string;
  caution: string | null;
  choices: Choice[];
  tip: string | null;
}

const CAUTION = "It may have gone out already. Check your email or the company's page before you decide.";
/* Every `send as is` releases both checks (`SKIPS` in scripts/sendwords.py); the daily caps stay. `retry` releases
   the case the same way but skips nothing: the claim still keeps the 7 day company rule and the sender checks again. */
const SKIPS = "It also skips the 7 day company rule and an eligibility unclear check; the daily caps still apply.";
const KEEPS = "keeps the 7 day company rule and every check.";

const RETRY: Choice = { write: "retry", effect: `tries again; ${KEEPS}` };
const RETRY_IF_NOT_OUT: Choice = { write: "retry", effect: `only if it did not go out: tries again; ${KEEPS}` };
const RETRY_CHECK: Choice = {
  write: "retry",
  effect: "checks the posting again and keeps every check: if it still looks closed to Argentina, the case comes back here.",
};
const RETRY_COMPANY: Choice = {
  write: "retry",
  effect: "tries again but keeps the 7 day company rule: inside those days the case comes back here.",
};
const RETRY_ANSWERS: Choice = {
  write: "retry",
  effect: `tries again once you add the answers to the answers tab; ${KEEPS}`,
};
const RETRY_FORM: Choice = { write: "retry", effect: `tries again, once the sender can fill this kind of form; ${KEEPS}` };
const SEND_AGAIN: Choice = { write: "send as is", effect: `tries again. ${SKIPS}` };
const SEND_ANYWAY: Choice = { write: "send as is", effect: `sends it anyway. ${SKIPS}` };
const SEND_PAST_CHECK: Choice = {
  write: "send as is",
  effect: "sends it anyway, past this check. It also skips the 7 day company rule; the daily caps still apply.",
};
const SEND_IF_NOT_OUT: Choice = { write: "send as is", effect: `only if it did not go out: tries again. ${SKIPS}` };
const WENT_OUT: Choice = { write: "went out", effect: "it reached the company: the row is marked applied and the case closes." };
const DID_NOT_GO_OUT: Choice = {
  write: "did not go out",
  effect: "it did not reach the company: the row goes back to triaged and the sender may try it again.",
};
const ANSWER: Choice = { write: "answer: <your text>", effect: "fills that one question with your text and tries again." };
const MANUAL: Choice = { write: "manual", effect: "you apply by hand; the sender leaves it alone." };
const MANUAL_IF_OUT: Choice = { write: "manual", effect: "it went out, or you apply by hand; the sender leaves it alone." };
const IGNORE: Choice = { write: "ignore", effect: "you skip this offer; the sender leaves it alone." };

/** The reasons the sender writes (QUEUE_REASONS in apps-script/Code.gs), by their lowercase text. */
const REASONS: Record<string, { why: string; choices: Choice[] }> = {
  "platform account": { why: "Only an account on the job platform can apply to this one.", choices: [MANUAL, IGNORE] },
  "unknown ats": { why: "The sender can't fill this kind of form yet.", choices: [RETRY_FORM, MANUAL, IGNORE] },
  captcha: {
    why: "The site showed a human check, so the sender leaves it alone for a day.",
    choices: [RETRY, SEND_AGAIN, MANUAL, IGNORE],
  },
  "eligibility unclear": {
    why: "The posting may not accept candidates from Argentina.",
    choices: [RETRY_CHECK, SEND_PAST_CHECK, MANUAL, IGNORE],
  },
  "same company, other posting": {
    why: "An application to another posting at this company went out in the last 7 days.",
    choices: [RETRY_COMPANY, SEND_ANYWAY, MANUAL, IGNORE],
  },
  language: { why: "There is no CV in the language of the posting.", choices: [MANUAL, IGNORE] },
  "outcome unknown": {
    why: "The page gave no clear answer after Submit, so the application may have gone out.",
    choices: [WENT_OUT, DID_NOT_GO_OUT, MANUAL, IGNORE],
  },
  "rate limited": {
    why: "The site asked the sender to slow down, so it waits a day.",
    choices: [RETRY, SEND_AGAIN, MANUAL, IGNORE],
  },
  "send failed": {
    why: "The form or the page gave an error when the sender tried.",
    choices: [RETRY, SEND_AGAIN, MANUAL, IGNORE],
  },
};
const OTHER = { why: "The sender stopped and needs your decision.", choices: [RETRY, SEND_AGAIN, ANSWER, MANUAL, IGNORE] };

/** `unknown required field`: the detail lists the questions, joined by " || ", or says why one answer is not enough. */
function unknownField(detail: string): Omit<CaseHelp, "caution"> {
  if (/^cover letter required/i.test(detail)) {
    return { why: "The form needs a cover letter but has no box to write it in.", choices: [MANUAL, IGNORE], tip: null };
  }
  if (/unsupported control:/i.test(detail)) {
    return { why: "The form has a question the sender can't fill in (a list or a choice it does not handle).", choices: [MANUAL, IGNORE], tip: null };
  }
  const given = /^answer given but (\d+) fields unknown/i.exec(detail);
  const questions = given ? Number(given[1]) : detail.split(" || ").filter((part) => part.trim() !== "").length;
  if (questions > 1) {
    return {
      why: `The form asks ${questions} questions the sender has no answer for.`,
      choices: [RETRY_ANSWERS, MANUAL, IGNORE],
      tip: "answer: fills only one question. For more, add the answers to the answers tab first, then write retry.",
    };
  }
  return { why: "The form asks a question the sender has no answer for.", choices: [ANSWER, MANUAL, IGNORE], tip: null };
}

/**
 * A case from a send finished in the browser: its detail starts with `assisted:` and says what the user answered. Only
 * a `send failed` case can be sent again; an `outcome unknown` one is settled with `went out` or `did not go out` in
 * `caseHelp`.
 */
function assisted(detail: string): CaseHelp | null {
  const match = /^assisted:\s*(.*)$/is.exec(detail.trim());
  if (match === null) return null;
  const said = match[1].toLowerCase();
  if (said.startsWith("the person did not send it")) {
    return {
      why: "You said in the browser that you did not send it.",
      caution: null,
      choices: [RETRY, SEND_AGAIN, MANUAL, IGNORE],
      tip: null,
    };
  }
  let why = "The assisted send ended without a clear answer from you.";
  if (said.startsWith("the person was not sure")) why = "You were not sure the assisted send went through.";
  else if (said.startsWith("no answer in the browser")) why = "The assisted send got no answer: the browser closed or the wait ran out.";
  else if (said.startsWith("the browser question failed")) why = "The question in the browser failed after the form was filled.";
  return { why, caution: CAUTION, choices: [RETRY_IF_NOT_OUT, SEND_IF_NOT_OUT, MANUAL_IF_OUT, IGNORE], tip: null };
}

/** What a case of the queue means and what the user can write for it. */
export function caseHelp(row: Pick<QueueRow, "reason" | "detail">): CaseHelp {
  const reason = row.reason.trim().toLowerCase();
  const fromBrowser = assisted(row.detail);
  if (reason === "outcome unknown") {
    const unknown = REASONS[reason];
    return { why: fromBrowser?.why ?? unknown.why, caution: CAUTION, choices: unknown.choices, tip: null };
  }
  if (fromBrowser !== null) return fromBrowser;
  if (reason === "unknown required field") return { ...unknownField(row.detail.trim()), caution: null };
  const known = Object.hasOwn(REASONS, reason) ? REASONS[reason] : OTHER;
  return { why: known.why, caution: null, choices: known.choices, tip: null };
}
