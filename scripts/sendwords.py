"""What the sender says to a person: the plain cause of a `send failed`, the `options` cell of each queue case and
the claim refusals in words. No logic beyond picking the words.

`options` lists only the decisions the server reads today (apps-script/Code.gs, `queueState_` and `claim_`):
`send as is` and `answer: <text>` release the case, and `send as is` also skips the 7 day rule for the company and,
on the next run, an `eligibility unclear` verdict of the sender (send.py `_releases_eligibility`); `manual` and
`ignore` close it for good. The server cuts every queue cell at 300 characters (OPTIONS_MAX), so every `options`
text here is shorter.
"""
from __future__ import annotations

OPTIONS_MAX = 300

# The causes of `send failed`, as each detail starts. The assisted one is read by the dashboard: keep it as it is.
NOT_SENT_BY_PERSON = "assisted: the person did not send it"
NO_FORM = "the page showed no form fields to fill"
NOTE_FACTCHECK = "the cover letter failed the fact check against the profile"
FORM_ERROR = "the form showed an error after Submit, so it did not go out"
LINK_BROKE = "the posting link could not be read, nothing went out"
BROKE_BEFORE_SUBMIT = "the sender broke before Submit, nothing went out"

# The `unknown required field` details the options tell apart.
SEVERAL_ANSWERS = "answer given but"
NO_NOTE_ENTRY = "cover letter required but the form has no text entry"
UNSUPPORTED = "unsupported control:"
NO_SIGNAL = "no confirmation signal for"
LABEL_SEPARATOR = " || "  # between the labels of several unknown questions

SAME_COMPANY = "same company, other posting"

SKIPS = "also skips the 7 day company rule and an eligibility unclear check"  # every `send as is` does both
_RETRY = f"send as is: tries again ({SKIPS})"
_ANSWER = "answer: <your text>: fills that one question with your text and tries again"
_MANUAL = "manual: you apply by hand, the sender leaves it"
_IGNORE = "ignore: skip this offer"
_CLOSE = (_MANUAL, _IGNORE)

_FAILED = {
    NO_FORM: ("open the page: if it was only down, " + _RETRY, *_CLOSE),
    NOTE_FACTCHECK: ("fix the cover letter template, then " + _RETRY, *_CLOSE),
    FORM_ERROR: ("open the page to see what it rejected", _RETRY, *_CLOSE),
    LINK_BROKE: ("if the link was only down, " + _RETRY, *_CLOSE),
    BROKE_BEFORE_SUBMIT: ("if the page was only down, " + _RETRY, *_CLOSE),
}

_BY_REASON = {
    "platform account": _CLOSE,
    "captcha": (f"send as is: tries again once the 24 hour pause of the site ends ({SKIPS})", *_CLOSE),
    "eligibility unclear": ("send as is: sends it anyway, past this check (also skips the 7 day company rule)", *_CLOSE),
    SAME_COMPANY: (f"send as is: sends this one too, now ({SKIPS})", *_CLOSE, "left blank it stays here"),
    "language": _CLOSE,
    "outcome unknown": ("check your mail or the company page: it may have gone out",
                        "manual or ignore: the sender leaves it alone",
                        "send as is does not release it: it comes back here"),
    "rate limited": ("the site kept answering busy; " + _RETRY, *_CLOSE),
}

REFUSALS = {
    "disabled": "sending is off in the Sheet (control enabled = no)",
    "outside_window": "it is outside the sending window of the control tab",
    "not_found": "the Sheet has no row with this id",
    "not_claimable": "the row is no longer a triaged mid or low row",
    "blocked": "it has an open case in the queue tab: write your decision there first",
    "company_busy": "another posting at this company is being sent or went out in the last 7 days",
    "cap_low": "today's cap for low rows is used up",
    "cap_mid": "today's cap for mid rows is used up",
    "per_hour": "the hourly cap of the control tab is used up",
}


def options(reason: str, detail: str) -> str:
    """The decisions that make sense for a case, each with what it does, joined by ` | `."""
    return " | ".join(_choices(reason, detail))


def _choices(reason: str, detail: str) -> tuple[str, ...]:
    if reason == "send failed":
        return next((words for cause, words in _FAILED.items() if detail.startswith(cause)), (_RETRY, *_CLOSE))
    if reason == "unknown ATS":
        if detail.startswith(NO_SIGNAL):
            return (f"send as is ({SKIPS}), then ask for an assisted send where you press Submit (a plain run "
                    "queues it again)", *_CLOSE)
        return _CLOSE
    if reason == "unknown required field":
        if detail.startswith(NO_NOTE_ENTRY) or UNSUPPORTED in detail:
            return ("the sender cannot fill this field yet", *_CLOSE)
        if detail.startswith(SEVERAL_ANSWERS) or LABEL_SEPARATOR in detail:  # `answer:` fills a single question
            return ("add a pattern to the answers tab for each question, then " + _RETRY, *_CLOSE)
        return (_ANSWER, "or add a pattern to the answers tab, then " + _RETRY, *_CLOSE)
    return _BY_REASON.get(reason, (_RETRY, *_CLOSE))


def refusal(code: str) -> str:
    return REFUSALS.get(code, f"the server refused it ({code})")
