# core-guardrails 4.0.0
18 hooks behind one dispatcher (`hooks/scripts/dispatch.sh <Event>`): gate-protection,
security-gate, commit-integrity, no-placeholder, ship-gate (PreToolUse); test-gate,
i18n-complete, skill-usage-logger, context-budget-guard (PostToolUse); memory-reader
(SessionStart); memory-writer, telemetry-collector (SessionEnd); context-bridge,
subagent-gate (SubagentStop); context-preserver (PreCompact); security-gate, test-gate,
i18n-complete (Stop - whole-tree/aggregate checks: semgrep+osv-scanner, full
test suite + coverage ratchet, `.xcstrings` completeness; ADR-0027 brought these in from
former machine-local `~/.claude/hooks/*.mjs` scripts, vendored verbatim under
`hooks/scripts/Stop/vendor/` and run via `lib.nodegate`). Modes: env JJ_GATE_* >
~/.jj-agentic-os/gates.json > hooks/scripts/gates.json - the Stop-level and
PreToolUse/PostToolUse halves of security-gate/test-gate/i18n-complete share one mode
each, gates.json is their only source of truth. test-gate runs `[commands].gate_test` from
the repo's `preflight.toml` when it exists, otherwise `[commands].test`: use `gate_test` when
the suite in `test` is too slow for the Stop budget of 160 s; the commit gate always runs
`test` (ADR-0031). Write either command as a string on one line. The same command also runs
after source edits, where the dispatcher ends it after 25 s without a verdict. Hooks look up
tools in the system directories first, then in `~/.local/bin` and `~/.cargo/bin`; a semgrep
or osv-scanner installed only there is used by security-gate too. Skills: guardrail-forge,
skill-forge.
Commands: /gate-status, /gate-unlock, /preflight, /memory-capture.
Tests: tests/ (pytest) + tests/fixtures (harness: scripts/hook-dryrun-harness.sh).
