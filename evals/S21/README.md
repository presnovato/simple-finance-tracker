# S21 evaluation fixtures

`cases.jsonl` contains 20 synthetic, anonymized text/image scenarios for active
credit cards, repayments, debit or generic cards, unknown tags, and archived
cards. `correction-notes.jsonl` contains 10 synthetic selected-operation note
correction scenarios.

The pytest checks validate deterministic post-parse safety and note preservation.
They do not call an AI provider and are not a model-quality evaluation. To close
the model threshold in S21, run these inputs against a named model/version and
record each actual output and error without sending real receipts or user data.
