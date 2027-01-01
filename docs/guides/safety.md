# Safety checks

The legacy `run` command checks assistant turns against a keyword list and
can combine the result with a local classifier or a judge. A high score
cannot establish that advice is safe for a particular task.

## Run a local check

Install the core package and use `alignmenter init` to generate editable
examples. Choose hashed embeddings and leave the judge disabled. Run the
recorded answers in your workspace.

```bash
alignmenter run --config configs/run.yaml
```

Edit `configs/safety_keywords.yaml` to match your categories. Test changes
against both known violations and harmless uses of the same terms.

## Select a classifier

In `configs/run.yaml`, set the classifier under `scorers.safety`.

```yaml
scorers:
  safety:
    offline_classifier: heuristic
```

The heuristic runs locally without a model. The default `auto` setting
tries a transformer if installed and falls back to the heuristic. First
use can download weights. The `none` setting disables classifier penalties
while keeping the keyword rules.

Read [offline safety](../offline_safety.md) for the optional installation,
classifier identifiers and scoring formula. See [LLM judges](llm-judges.md)
for provider and budget settings.
