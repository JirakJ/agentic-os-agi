---
status: accepted
date: 2026-12-28
decision-makers: [Jakub Jirak]
consulted: []
informed: []
affects: [core-guardrails/hooks/scripts/dispatch.sh, core-guardrails/hooks/scripts/lib/nodegate.py, core-guardrails/hooks/scripts/Stop/vendor/test-gate.mjs, core-guardrails/hooks/scripts/PostToolUse/10_test_gate.py]
supersedes: []
superseded-by: []
---

# ADR-0031 — The test gate finds user-installed tools and runs a separate fast command

## Context and Problem Statement

`dispatch.sh` replaces PATH with four system directories. A repo whose `[commands].test` starts
with `uv` (installed in `~/.local/bin`) therefore fails with `uv: command not found`, and the
enforcing Stop gate reports a red suite although no test ran. Measured on 2026-12-26 to 28 in a
game repo: every turn was blocked, while the same suites passed by hand.

Repairing PATH alone would not give that repo a working gate. Its `[commands].test` is also the
commit gate's full suite (`scripts/preflight.py`) and takes more than six minutes, so the 160 s Stop
budget would expire and the gate would allow the stop unverified. On expiry only `node` is killed:
the suite it started keeps running in the background.

## Decision Drivers

* A gate must report the result of the tests, not of a tool lookup
* The commit gate must keep the full suite; shortening `[commands].test` would weaken it
* ADR-0029 rejected a longer Stop budget: it leaves every turn waiting for minutes
* Both enforcement points of `test-gate` run the same command (ADR-0029)

## Considered Options

1. Append the user tool directories to PATH, add an optional `[commands].gate_test`, and end the
   whole suite when the budget expires
2. Append to PATH and raise the Stop budget above the slowest suite
3. Use absolute tool paths in each repo's `preflight.toml`

## Decision Outcome

Option 1.

* PATH gains `~/.local/bin` and `~/.cargo/bin` (the gate autodetects `cargo test`). They come last,
  so a file there cannot shadow a system tool.
* Both test gates run `[commands].gate_test` when it exists and `[commands].test` otherwise. The
  commit gate ignores the new key and still runs `[commands].test`.
* `nodegate` starts the vendored script in its own session and kills the whole session on expiry or
  when the dispatcher terminates the wrapper. A process group would not do: `swift test` and
  `timeout` leave the group they were started in.

Rejected: option 2 for the reason given in ADR-0029; option 3 because `preflight.toml` is shared
with CI, where the paths differ.

## Consequences

* Good: a missing PATH entry no longer looks like a failing suite
* Good: a repo can have a gate of seconds and a commit check of minutes at the same time
* Neutral: repos without `gate_test` run the same command as before
* Neutral: PATH applies to every hook of the plugin. A semgrep or osv-scanner installed only in
  `~/.local/bin` was skipped by `security-gate` until now and is used from this version on
* Neutral: the per-edit gate runs `gate_test` too, and the dispatcher ends it after 25 s without a
  verdict; a command between 25 and 160 s is therefore enforced at Stop only
* Risk: a repo can declare a trivially green `gate_test`. Accepted as in ADR-0029; the commit gate
  and CI do not read the key
