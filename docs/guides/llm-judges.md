# LLM judges for persona scores

Use a judge when you need feedback on tone, intent or context. For new release
checks, use [durable evaluations](durable-evaluations.md) to save verdicts and
share a call budget across criteria. The examples here use the legacy scorers.

## Configure a judge

Run `alignmenter init` in your workspace to create the sample configuration.
Set credentials for your chosen provider in your environment. A remote judge
receives conversation data and can incur charges even on recorded answers.

```bash
alignmenter run --config configs/run.yaml --judge openai:gpt-4o-mini --judge-budget 10
```

The budget is a call count. Legacy scorers account for calls separately.
Check the provider, budget and actual usage in your report. Keep credentials
out of YAML, transcripts and exported reports.

## Review the results

The authenticity scorer can blend judge feedback with deterministic scores.
For safety, the judge supplies a signal alongside the keyword rules. Check
the reported scoring basis before comparing runs. Use the same dataset,
persona, model and settings when investigating differences.

Compare judgments with independent human labels on held-out examples.
Review disagreements by scenario, including cases where the judge accepts
an answer a person rejected. See the [calibration guide](calibration.md)
and the [CLI reference](../reference/cli.md) for `calibrate diagnose-errors`
and `calibrate analyze-scenarios`.
