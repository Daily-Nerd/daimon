"""A deterministic ledger in which every request has at most ONE completion,
built through the real write verbs under a ticking clock. The golden file
next to it (`golden/requests_one_completion_fold.json`) is what the fold made
of this exact ledger BEFORE verification was tied to the completion it
checked; a test asserts the fold still makes the same thing of it."""

import hashlib

from daimon_briefing import requests, store
from daimon_briefing.surfaces import Writer

PROJECT = "/p/golden"
# Everything the machine could put in a row is pinned: time and ids come from
# `Ticker`, and the author (otherwise the git or OS user) is this name.
AUTHOR = "author-a"
START_NS = 1_800_000_000 * 10 ** 9
STEP_NS = 10 ** 9


class Ticker:
    """Every reading is one second later; ids come from a counter."""

    def __init__(self):
        self.ns = START_NS
        self.n = 0

    def now_ns(self):
        self.ns += STEP_NS
        return self.ns

    def new_id(self):
        self.n += 1
        return hashlib.sha256(f"golden-{self.n}".encode()).hexdigest()[:32]


def _ask(n):
    return {"ask": f"golden ask number {n}", "why": "golden"}


def build():
    """Write the ledger under the active clock; return `{scenario: id}`."""
    me = store.project_slug(PROJECT)
    ids = {}

    def open_(name, n):
        ids[name] = requests.open_request(
            to=me, channel="cli-agent", project_dir=PROJECT, **_ask(n))
        return ids[name]

    human, agent = "cli-tty", "cli-agent"
    kw = {"project_dir": PROJECT}

    q = open_("human_done_after_accept", 1)
    requests.accept(q, channel=human, **kw)
    requests.done(q, channel=human, evidence="did it myself", **kw)

    q = open_("agent_done_unverified", 2)
    requests.accept(q, channel=human, **kw)
    requests.done(q, channel=agent, evidence="quote two", **kw)

    q = open_("agent_done_verified", 3)
    requests.accept(q, channel=human, **kw)
    requests.done(q, channel=agent, evidence="quote three", **kw)
    requests.verify_done(q, role="assistant", **kw)

    q = open_("pending_claim", 4)
    requests.done(q, channel=agent, evidence="quote four", **kw)

    q = open_("pending_claim_verified_then_ratified", 5)
    requests.done(q, channel=agent, evidence="quote five", **kw)
    requests.verify_done(q, role="user", **kw)
    requests.accept(q, channel=human, **kw)

    q = open_("pending_claim_rejected", 6)
    requests.done(q, channel=agent, evidence="quote six", **kw)
    requests.reject(q, channel=human, note="no", **kw)

    q = open_("pending_claim_revised", 7)
    requests.done(q, channel=agent, evidence="quote seven", **kw)
    requests.revise(q, channel=agent, why="changed my mind", **kw)

    q = open_("pending_claim_withdrawn", 8)
    requests.done(q, channel=agent, evidence="quote eight", **kw)
    requests.withdraw(q, reason="never mind", channel=agent, **kw)

    q = open_("reply_then_human_done", 9)
    requests.accept(q, channel=human, **kw)
    requests.reply(q, "halfway", channel=agent, **kw)
    requests.done(q, channel=human, evidence="finished", **kw)

    q = open_("human_done_on_open", 10)
    requests.done(q, channel=human, evidence="straight to done", **kw)

    q = open_("needs_info_then_accepted", 11)
    requests.needs_info(q, channel=human, note="which one?", **kw)
    requests.accept(q, channel=human, **kw)

    q = open_("duplicate_accept_after_verified_done", 12)
    requests.accept(q, channel=human, **kw)
    requests.done(q, channel=agent, evidence="quote twelve", **kw)
    requests.verify_done(q, role="assistant", **kw)
    requests.append(requests._stamp("accepted", q, human), project_dir=PROJECT,
                    writer=Writer.HUMAN)

    q = open_("rejected", 13)
    requests.reject(q, channel=human, note="not now", **kw)
    return ids


def folded():
    """The fold of the built ledger, as plain JSON-able data, with the one
    field added after the golden was captured left out."""
    out = {}
    for rid, record in requests.records(project_dir=PROJECT).items():
        out[rid] = {k: v for k, v in record.items() if k != "done_event_id"}
    return out
