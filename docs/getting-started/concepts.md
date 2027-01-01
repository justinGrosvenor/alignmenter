# Core concepts

A **suite** describes the cases, the assistant to run, the criteria to evaluate
and the policy that decides whether a release passes. Its YAML paths are relative
to the suite file.

## From an answer to a decision

1. **Capture** saves recorded answers or calls a target adapter. It keeps the
   conversation and available evidence together in a local run directory.
2. **Evaluation** checks each answer against versioned criteria. A deterministic
   evaluator can compare a list of requested items with available supplies.
   A judge can assess a claim using the supplied passages.
3. **Gates** apply thresholds to the results. Check coverage alongside scores.
   A missing reply can leave a check inconclusive even if every graded reply passed.
4. **Review** lets a person inspect the exact inputs and record a judgment
   separately from the original result.

The [quickstart](quickstart.md) demonstrates a passing and failing run.
The [release workflow](../guides/release-workflow.md) explains how to compare
matching cases across two saved runs and keep a failure as a regression test.

## Choosing a workflow

- Use [capture and resume](../guides/capture-recovery.md) to recover interrupted work.
- Use [grounding and faithfulness](../guides/grounding-faithfulness.md) to check claims against retrieved passages.
- Use [recorded conversations](../guides/trajectory.md) for criteria attached to individual user turns.
- For existing persona scores, see the [migration guide](../guides/migration-0.3.md).
