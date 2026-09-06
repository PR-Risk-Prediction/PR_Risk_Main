# `RiskScoring/` — from a logit to a risk band

Post-training. Turns the GNN's raw output into a probability that means what it says, then into a
small number of named bands a reviewer can act on.

## Where it plugs in

```
checkpoints/.../best_model.pt  ─┐
                                ├──►  fit_temperature_scaling  ──►  calibrated_probabilities/
graphs/                        ─┘                                          │
                                                                           ▼
                                                  construct_risk_bands_chimerge  ──►  risk_bands_chimerge/
                                                                           │
                                                                           ▼
                                                          experiments/  ──►  four statistical tests
```

Run the three in that order. Each reads what the previous one wrote.

## Why two steps rather than one

A raw network output is not a probability. It is a number that ranks correctly but is usually
overconfident, so 0.9 does not mean "right nine times out of ten".

**Temperature scaling** fixes that with a single learned scalar dividing the logits before the
softmax. One parameter, fitted on validation data. It cannot change the ranking, so accuracy is
untouched; it only makes the numbers mean what they claim.

**ChiMerge** then discretises those probabilities into four bands. A band survives being skim-read in
a way a bare number does not, and reviewers apply their own thresholds to numbers whether you want
them to or not. ChiMerge is supervised: it merges adjacent intervals whose label distributions are
statistically indistinguishable, so the cut points are placed where the risky rate actually changes
rather than at round numbers.

Bands are `Low Risk`, `Moderate Risk`, `High Risk`, `Critical Risk`.

## Scripts

| Script | Reads | Writes |
|---|---|---|
| `scripts/fit_temperature_scaling.py` | checkpoint, graph pickles | `outputs/calibrated_probabilities/{validation,test}.csv`, `temperature_scaling_summary.json` |
| `scripts/construct_risk_bands_chimerge.py` | those CSVs | `outputs/risk_bands_chimerge/` with thresholds, stability, ranges, assignments |
| `scripts/experiments/run_all_experiments.py` | both | `outputs/experiments/` |

The band construction does 5-fold stratified cross-validation first to check the thresholds are
stable, then fits final thresholds on the full validation set and applies them once to test. The
stability check is the point: a threshold that moves between folds is not a threshold.

### The four experiments

| Script | Question |
|---|---|
| `top_k_risk_analysis.py` | If a reviewer only looks at the top K per cent, what share of risky PRs do they catch? |
| `point_biserial_correlation.py` | Does the calibrated probability correlate with the label at all? |
| `chi_square_risk_bands.py` | Are the bands independent of the label, or do they carry signal? |
| `band_confidence_intervals.py` | Wilson intervals per band, and do adjacent bands overlap? |

That last one is the sharpest. If High Risk and Critical Risk have overlapping confidence intervals,
they are not distinguishable and should be one band.

## Running

```powershell
python HeterogeneousGraphBuilding\RiskScoring\scripts\fit_temperature_scaling.py
python HeterogeneousGraphBuilding\RiskScoring\scripts\construct_risk_bands_chimerge.py
cd HeterogeneousGraphBuilding\RiskScoring\scripts\experiments
python run_all_experiments.py
```

## Before you run it: three constants need editing

**These scripts take no command-line arguments.** Everything is a module-level constant at the top of
each file. Three of them are wrong for our setup.

| Constant | Ships as | Should be |
|---|---|---|
| `CHECKPOINT_PATH` | `checkpoints/checkpoints_s2/best_model.pt` | `artifacts/checkpoints/checkpoints_s2/best_model.pt`, where we recovered it |
| `DB_NAME` | `prism_kafka_test` | `prrisk_kafka` |
| `COLLECTION_NAME` | `Hetero_Graphs_apache_kafka` | correct already, if you built graphs for Kafka |

`GRAPH_DIR` points at `graphs/` relative to the repository root, which is right.

Also note `run_all_experiments.py` imports its siblings by bare name, so it must be run from inside
`experiments/`. Running it from the repository root fails on import.

## Reproducing the previous result

The checkpoint the first script expects is recovered into `artifacts/`, which is gitignored. The
frozen thresholds from the previous team's run were `t1 = 0.336`, `t2 = 0.508`, `t3 = 0.789`, with
the validation Low Risk band holding 3,391 PRs at a 7.05 per cent risky rate. Useful as a sanity
check that a re-run lands in the same place.

Their `final_thresholds.json` records absolute paths from a different machine, so do not be surprised
by paths that do not exist here.

## Fit with the wider design

The calibration and banding here are reused directly by the explanation report. Layer 0 of that
report is the verdict with a calibrated confidence band, and it comes from these two scripts rather
than being rebuilt. See `docs/EXPLAINABILITY.md` section 9.
