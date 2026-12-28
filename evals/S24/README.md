# S24 evaluation fixtures

Fixture version: `2026-12-28-v1`.

- `cases.jsonl` contains 10 synthetic, anonymized model-evaluation cases with
  two cases per group: `amount`, `category`, `comment`, `ambiguous_target`,
  `invalid_request`. Each case records the full current operation, the user
  instruction, `expected_action` (`edit`, `ask_target`, `reject`) and the
  expected changed fields / fields to preserve. `invalid_request` cases also
  include a simulated invalid model output for deterministic handler tests.
- `reply-corrections.jsonl` contains 20 synthetic deterministic reply-edit
  scenarios. Pytest feeds these model outputs through the real correction
  service and database path without calling an AI provider.
- `partial-edits.jsonl` contains 10 synthetic deterministic partial-edit
  scenarios for amount-only, category-only and comment-only changes.

The 20 reply-corrections and 10 partial-edits checks are deterministic safety
tests, not model-quality evaluation. The proposed model threshold for
`cases.jsonl` is at least 9 of 10 expected actions with zero unsolicited
writes; any wrong unsolicited write blocks acceptance regardless of score.

Model evaluation was not run in this worktree because external calls and
credentials are prohibited for this task. Before running it, record the model
name/version, send only these synthetic records, and save each actual output
and error next to this README. Never send real receipts or user data.
