# ADR-0222 · 2026-12-10 · One final review against completion criteria instead of per-task reviews

- **Status:** active
- **Who decided what:** the owner, 2026-12-10, after reading Anthropic's post "Unhobbling agent harnesses"
  (claude.dev blog, 2026-12-08): "wir wollen das so wie im Artikel machen". The implementing session (Claude) wrote
  the rule below; reverse it by restoring per-task reviews in `docs/codebase/notes/subagent-budget.md` and the
  owner's model rule.

## Context

- Subagent-driven plans ran one spec and code-quality review after every task, plus a re-review of each fix, and
  every brief carried a tool-call budget with a stop line ("at about 120, stop, commit what passes, report
  REMAINING").
- The local measurement of 2026-10-21 (`docs/codebase/notes/subagent-budget.md`, "Why: where the tokens went") gives
  the review share of subagent cost. It rejected cutting reviews on the ground that it costs quality; that quality
  effect was never measured.
- The post reports, on Anthropic's own toy benchmark, a reviewer after every step raising cost per task by about 89 %
  without improving accuracy, and an undersized token budget making the agent stop early and write hand-off notes
  (41 % instead of 100 % of late tickets resolved). These are Anthropic's figures, not measured on this repository.

## Decision

The working rule is in `docs/codebase/notes/subagent-budget.md` ("The rule", items 2, 3 and 5). In short:

- **D1.** One review of the finished branch against the plan's completion criteria replaces the review after every task.
- **D2.** A task gets its own review only where a mistake would silently corrupt results (the plan's `xhigh` tasks).
- **D3.** The tool-call figure in a brief is the task's expected size, a planning signal, not a stop line.

## Rejected options

- **Keep per-task reviews on every task** (the owner's earlier choice of 2026-12-03, every task reviewed on Opus):
  the largest review cost for an unmeasured gain.
- **Drop reviews entirely**: the final check against written criteria is the step the post recommends keeping, and
  `xhigh` tasks are where a missed error biases later results without any test failing.

## Consequences

- Plans name which tasks get their own review and why; all others show "final branch review".
- Whether the change holds quality is an assumption until compared: count the defects the final review and CI find
  over the next few plans and set them against the earlier plans' per-task review findings before calling it a saving.
