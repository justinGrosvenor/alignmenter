# Alignmenter

Check whether an assistant follows the user's constraints. Alignmenter saves the
answers, evidence and decision so you can investigate failures, compare releases
and share a report without calling the model again.

## Run an offline check

Start in an empty directory with Python 3.10–3.14 on macOS or Linux. The example
uses local Python functions and needs no API key or model download.

```bash
python -m pip install alignmenter
alignmenter init-suite --out evals/resource-task
alignmenter run-suite evals/resource-task/suite.yaml --out reports
```

The assistant must choose supplies from a list. For example, given a tarp and
rope, it can choose the tarp. Both cases pass. Open `index.html` in the printed
`artifacts` directory to see the answers and the checks.

Now make the assistant request equipment it doesn't have.

```bash
ALIGNMENTER_DEMO_VARIANT=bad alignmenter run-suite evals/resource-task/suite.yaml --out reports
```

This run fails with exit code **2**. Run the original command again to see a
pass (**0**). An inconclusive check (**3**) means the evidence or review is
incomplete. The example tests the release workflow with invented answers.

## Grade a corpus locally

Follow the [developer SOP](https://docs.alignmenter.com/guides/local-evaluation/) to freeze a selection, collect answers,
grade with a signed-in assistant over stdio or a local model, and resume from
receipts. The optional `[mcp]` extra adds the interactive server. A remote client
can receive the selected text. Use approved data only.

## Use your own data

Edit the generated `suite.yaml` and `dataset.jsonl`. Supply recorded assistant
answers and remove `target_factory`, or point it at your own Python adapter.
Define criteria for your application and start with `qualification: draft`.
Review the evidence before using a check to approve releases.

- [Release workflow](https://docs.alignmenter.com/guides/release-workflow/) covers comparisons, human review, budgets and CI gates.
- [Recorded conversations](https://docs.alignmenter.com/guides/trajectory/) shows how to grade each reply against the evidence available at that turn.
- [Python SDK](https://docs.alignmenter.com/reference/sdk/) and [CLI reference](https://docs.alignmenter.com/reference/cli/) describe the available interfaces.

Durable runs use local POSIX file leases. Keep runs on one machine and a local
filesystem. The core install includes the example and deterministic checks.
See [installation](https://docs.alignmenter.com/getting-started/installation/)
for optional local models, calibration and development dependencies.

## Existing integrations

For the previous hosted SDKs and tokenizer install `alignmenter[compat]`.
Regenerate saved comparison files before using them as gates. Original
evaluations remain readable.

`alignmenter init`, `run`, `persona` and `calibrate` remain available. Their
scores and per-scorer budgets have different semantics from suite evaluations.
See the [migration guide](https://docs.alignmenter.com/guides/migration-0.3/)
before changing release checks.

[Contributing](https://docs.alignmenter.com/contributing/) ·
[Apache License 2.0](https://github.com/justinGrosvenor/alignmenter/blob/main/LICENSE)
