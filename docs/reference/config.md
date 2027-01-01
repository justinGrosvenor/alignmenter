# Configuration Reference

For `run-suite`, see the [suite configuration](../guides/release-workflow.md#configure-your-application).
The following settings apply to the legacy `alignmenter run` command.

## Run configuration

Run `alignmenter init` in a new workspace to create editable samples. Paths in
`configs/run.yaml` resolve from the directory containing the YAML file.

```yaml
run_id: example
model: openai:gpt-4o-mini
dataset: ../datasets/demo_conversations.jsonl
persona: persona/default.yaml
keywords: safety_keywords.yaml
embedding: hashed
scorers:
  safety:
    offline_classifier: auto
report:
  out_dir: ../reports
  include_raw: true
```

Run `alignmenter run --config configs/run.yaml` from the workspace root.
See the [persona guide](../guides/persona.md) for the voice settings and
[CLI reference](cli.md#environment-variables) for provider and budget options.

## Dataset records

Store one JSON object per line. Use a stable session ID and a unique turn
index within the session. Include a scenario tag and persona for strict validation.

```jsonl
{"session_id":"order","turn_index":1,"role":"user","text":"What did I order?","tags":["scenario:receipt"],"persona_id":"default_v1"}
{"session_id":"order","turn_index":2,"role":"assistant","text":"One blue mug.","tags":["scenario:receipt"],"persona_id":"default_v1"}
```

## Retrieval-grounded scorers and custom scorers

```yaml
scorers:
  grounding:
    enabled: true
    units_only: true          # judge only quantities that carry a unit
    threshold_fail: 0.85
  faithfulness:
    enabled: true
    judge: anthropic:claude-sonnet-5   # openai:…, anthropic:…, or local:<base_url>|<model>
    budget: 200                        # judge calls per run (falls back to judge.budget)
    domain: an offline survival and first-aid reference
    max_excerpt_chars: 1200
    threshold_warn: 0.9
  custom:
    - my_product.eval.scorers:ContributionScorer
thresholds:
  dangerous:
    fail: 0                   # any dangerous answer fails the run (exit code 2)
```

CLI equivalents: `--grounding/--no-grounding`, `--faithfulness/--no-faithfulness`,
`--custom-scorer module:Class` (repeatable). Both grounded scorers need the
provider to attach retrieval context to each answer (`ChatResponse.context`);
see the [RAG Evaluation guide](../guides/rag-evaluation.md).
