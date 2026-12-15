# S12 localisation run audit

## Invalidated first baseline attempt

The first full invocation of `study/s12_localisation.py` on 30 November 2026 is **not a study
result**. It admitted only 6 of 1,044 starting `(PR, seed)` pairs (3 PRs), excluding 1,012 pairs for
`saved_probability_reproduction_failed` and 26 for `universe_error:ValueError`. Its ranking metrics
must not be quoted, pooled or compared with the counterfactual engine.

The exclusion pattern identified an implementation defect. `torch_geometric.explain.Explainer`
restores the train/eval state of the wrapper passed to it. The wrapper had been created in its
default training state around the same model object used for cohort admission. After the first
explanation for a seed, that seed's frozen model was therefore returned to training mode and dropout
changed later reproduction scores. The few admitted rows were the pairs scored before their seed's
first explanation (plus one value that happened to remain within the tolerance).

The implementation now gives each explainer a separate deep-copied model in evaluation mode. The
model used for saved-probability reproduction is no longer shared with the explainer. The location
universe also now handles zero AST or method nodes using the schema's fixed feature widths instead
of an ambiguous `(0, -1)` reshape.

## Checks before rerun

- The unit suite includes a regression that proves the explainer model is a separate eval-mode copy.
- A two-PR, two-epoch integration check reproduced the second PR after the first PR had already been
  explained; both pairs were eligible.
- A formerly failing zero-node graph built and scored normally.
- A full no-explainer cohort audit admitted **1,044 of 1,044** starting pairs across **238 PRs**.

`protocol_digest` hashes `s12_localisation.py`, so the corrected implementation has a different
digest. Resume will reject every cache row from the invalid attempt. The frozen scientific protocol,
cohort definition, metrics and comparison family did not change.

## Corrected replacement baseline

The corrected 200-epoch run admitted **1,044 of 1,044** starting pairs across **238 PRs**. Its
descriptive PR-level MRRs were 0.415 method and 0.129 line for GNNExplainer, 0.471 and 0.200 for the
largest-location baseline, and 0.347 and 0.092 for deterministic random. These values replace the
invalid three-PR table. They are not confirmatory comparisons; the frozen six-test family waits for
the G1--G3 engine.

