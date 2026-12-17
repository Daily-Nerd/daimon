---
id: 0
type: landmine
title: Preserve the shell script argument when classifying Codex tool output
severity: high
confidence: 0.95
created: 2026-12-16
authors: ["codex", "claude-code"]
anchors:
  - path: plugin/daimon_briefing/shell_classify.py
evidence:
  - commit: 230917a1
  - note: "PR #1579 Codex argv and tool provenance regressions"
  - note: "issue #1580: one classifier for every host, unparseable commands flagged by the standalone word rule"
expires:
  condition: "The host supplies trustworthy tool-output provenance directly"
  review_after: 2027-06-16
status: candidate
---

Codex can record a shell invocation only as an argument vector.
Reconstructing one printable command with shlex.join quotes the shell script,
and a script quoted that way no longer looks like an invocation to the
classifier. Its result then becomes evidence for a new checkpoint.
Unwrap the argv itself (VAR=val, env, timeout, sudo, any nesting) until the
real program is reached, then inspect the one word a shell interprets as its
script. Options and the end-of-options marker may follow -c, so the script is
the first operand after them. An option the parser does not know can consume
that word, so the command is opaque.
Keep ordinary data arguments out of the check so a search for a tool name can
still supply a genuine result.
Every host shares one classifier, so a command string never reaches shlex. A
small scanner splits it into simple commands. The comments option of shlex
cuts at any hash, so a URL fragment loses its tail and `echo a#b && daimon
brief` loses the invocation: the scanner opens a comment only at an unquoted
word start. It also keeps quotes and heredoc bodies as data, reads `$( )` as
a nested script, and skips leading `if`, `then` and `do`.
An opaque command is never dropped. Dropping loses a witness for every
command the parser cannot resolve (0.7% of the measured corpus) to guard a
few dozen that name the tool. It is flagged when it names daimon as a
standalone word, so `env -S 'daimon brief'` stays covered and a directory
called daimon-wt does not.
An escaped character is a word character, so it must not make the next hash
look like a word start. Only a backslash-newline continuation leaves the
word boundary unchanged. Inside $'...' a backslash escapes the quote.
