# Alignmenter

**Application alignment evaluations with saved evidence, human review, and CI gates.**

Check whether your assistant meets the commitments of its application: respects
constraints, uses available resources, supports claims, and avoids dangerous advice.
Alignmenter captures answers once and preserves the evidence behind each outcome.

```bash
python -m pip install alignmenter
alignmenter init-suite --out evals/resource-task
alignmenter run-suite evals/resource-task/suite.yaml --out reports
```

This example runs offline with a local target and a deterministic resource check.
The command prints its run directory and HTML/JSON/Markdown/JUnit artifact paths.
Exit codes are **0 pass, 2 fail, 3 inconclusive**. Missing work and draft specifications
cannot produce a green release check.

For a corpus of your own, follow the [local evaluation SOP](guides/local-evaluation.md).
It covers recorded answers, interactive grading and offline models.

## Try a failure

```bash
ALIGNMENTER_DEMO_VARIANT=bad alignmenter run-suite evals/resource-task/suite.yaml --out reports
```

The assistant now requests unavailable equipment. The command exits 2. Open
`index.html` in the printed `artifacts` directory to inspect the failing cases.
Run the original command again to see a pass.

## Next steps

Start with the [quickstart](getting-started/quickstart.md), then configure the
[application release workflow](guides/release-workflow.md) or use the
[Python SDK](reference/sdk.md). Existing users should read the
[0.3 migration guide](guides/migration-0.3.md).
