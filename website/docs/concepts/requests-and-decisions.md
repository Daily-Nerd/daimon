---
sidebar_position: 7
description: "Cross-project requests, the decide queue, loops, amendments, and freeform log events: how one project asks another for something, and what stays waiting on a human."
---

# Requests and decisions

A project's memory does not stop at its own boundary. One project can ask
another for something, and daimon tracks both sides of that ask, plus a
separate queue for everything else that is waiting on a human decision
inside a single project.

## Cross-project requests

A request lives in the **sender's** own project bucket: "this project asks
that one for a thing, and here is why." The recipient never writes into the
sender's ledger. It discovers the ask by reading the sender's bucket at
brief time, and answers with its own decision, recorded in its own bucket.
Every request therefore spans two buckets, and the combined view either side
sees is assembled at read time; nobody ever writes into another project's
ledger.

How to open a request, follow it and answer one is in the [guide to asking another project](../guides/ask-another-project.md).

Two kinds of ask exist:

- **`work`**, the default: asks the recipient to change something or spend
  effort, and it waits on a person there before it counts as accepted.
- **`info`**: answerable from the recipient's own existing artifacts.
  Answering one exposes what the recipient project knows, so the recipient's
  side decides first (see [Who decides](#who-decides) below). Opening an `info` ask normally
  requires a human
  channel on the sender's side too. An agent may open one only under an
  active `verb=open` [ruling](./rulings.md) its own project ratified for
  that recipient, and the record then says so plainly, so a ruling-opened
  ask never looks like one a person opened by hand.

### Who decides

**`accept` / `reject` / `needs-info`** are the recipient's decision, and they are human-only: an interactive terminal is required. The one carved exception covers both kinds alike: an agent can accept an `info` or a `work` ask only when an active [request-policy ruling](./rulings.md#request-policies-are-a-ruling-class-too) of the recipient project (`verb=accept`, the ask's `kind`, `by=agent`) names that exact sender, and the record then names the ruling too. This holds on every agent channel. Without such a ruling the ask stays open in the recipient's own decision queue, and the agent's refusal names the sender and the ruling a person would ratify. An agent's `done` on an ask nobody has accepted is a claim waiting for a person, the same as for `work`, and `reply` needs an accepted record. Accepts written before this rule keep their state. Rejection is final for that record: the sender opens a new request rather than asking again.

## `decide`: what is waiting on you

`daimon loops` lists this project's own open, addressable loop items, the
read counterpart to closing one with `resolve`. `daimon decide` is its
human-side mirror: everything actually waiting on a person, each with the
exact command that closes it.

The commands are in the [decide and ratify guide](../guides/decide-and-ratify.md).

What qualifies is structural, not a matter of taste: a record belongs on
this queue only when its own write path refuses a non-human channel, the
same rule that makes `request accept`, `amend ratify`, `ruling ratify`, and
`refute ratify` human-only in the first place. `decide` reads records that
already exist and writes nothing at all, so opening it never changes what an
agent sees waiting. It is scoped to this project by default; other projects
arrive as counts only, and `--all-projects` expands those into full text,
each command pre-routed with `--slug` so it still runs from where you are.
The briefing carries the same count on one line, pointing back here.

## Owed work that waits on something

Work this project accepted can say what it waits on, and a loop can too. The
same command does both:

```text
daimon loops block q-81560f0954c7 --blocked-by q-a6c788474f92
daimon loops block q-81560f0954c7 --clear
```

`--blocked-by` takes a request id this project knows, a live loop id, or a decision
id, and repeats for several. The target is an owed loop (`o-...`) or a request
this project accepted and still owes; a request that is done, unknown or sent
by this project is refused, and so is a blocker that would wait on itself
(directly or around a cycle). The last statement wins. It is one row in this
project's own ledger, the same one a loop uses.

What is blocked is derived when you read, never stored. `daimon request inbox`
and the `requests_inbox` MCP tool add `blocked_by` (each blocker with its kind
and a state word) and `waiting` to a request that has blockers; a request
without them keeps exactly the keys it had. The owed panel of the brief marks
it `[waiting on q-...]` until every blocker is released: a request is released
when it is `done` (accepted is not enough), a loop when it is closed, a
decision when it leaves the queue.

The requester cannot read this project's ledger, so each change to the set
also records a `replied` note naming the blockers. The sender sees it in its
next brief. Repeating the same set writes no second note.

An event that has no id (a signature, a deploy) is a loop: open one with
`daimon loops add`, block the requests on it, and resolve it when the event
happens. That releases every request waiting on it at once.

Limits: a cycle that crosses projects (A waits on B, B on A) is not detected,
because each project reads only its own ledger. A blocker never releases
itself from another project's events; someone resolves or finishes it here.
`--blocking` on `request open` is unrelated: it is the sender saying it cannot
continue until you answer.

## Amendments: state moved, the loop is still open

An amendment says a briefed item's state advanced while the item itself
stays open. Not a resolution (the loop has not closed) and not a reverify
(nothing about it went stale): it is the verb for the middle, evidence-
carrying step, such as "the referenced issue got approved" or "the blocker
cleared."

`--change` is a closed set: `progressed`, `blocked`, or `changed`. The
`--evidence` is a verbatim transcript quote, not a summary, byte-checked
against the session's own transcript at session end. An agent's proposal
stays invisible in the briefing until that byte-check passes; once it does,
it renders as a flagged, agent-attributed, unconfirmed line with its own
confirm and reject commands, never as settled fact, because a passed
byte-check certifies that the quote exists, not that it means what the
agent says it means. Only an explicit human `ratify` earns the plain
"amended" frame. A rejected amendment can be proposed again: rejection is a
recorded outcome, not a lock on the claim.

## `log`: a freeform trail

```sh
daimon log --text "…" --kind note
```

`log` appends one freeform timeline event to the project's own audit trail.
Zero-LLM, nothing extracted, nothing ranked: it is for the note that belongs
in the record but is not itself a loop, a decision, or a claim about the
present state of anything.
