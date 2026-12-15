# S12 RQ5 fix replay and localisation

**Fixed on 30 November 2026, before any S12 candidate graph was scored.** This plan operationalises
Section 11 of `EMPIRICAL_STUDY_DESIGN.md`. S11's architecture revisit is complete: no candidate
cleared both fixed +0.02 validation margins, so S12 uses C as a qualified fallback. That choice does
not itself establish that method or AST nodes carry predictive signal.

## Frozen model and evidence boundary

- Use the five completed C runs, seeds 42 to 46, with their saved validation thresholds,
  normalisation statistics and token vocabularies.
- C removes `author_history`, `assembly_timing`, `text` and `intent`. It retains the outside-view
  size, test, change-shape and file-type inputs, plus method, AST and identifier inputs.
- Do not retrain, tune a threshold, select a seed or inspect a candidate using its S12 result.
- S12 is a test-cohort explanation study. Its result is kept separate from S11's confirmatory RQ4
  tables and from the validation-only architecture revisit.

## Cohort and unit of analysis

The starting cohort is every labelled-buggy Kafka test PR with:

1. a version 6 graph used by all five C runs;
2. at least one Java damaged line in `study/data/kafka_damaged_lines.csv.gz`; and
3. at least one distinct later fixing commit whose eligible patch applies cleanly.

The S10 table currently contains 4,717 Java test rows in 272 PRs, linking 638 distinct `(PR, fix)`
pairs. These are only starting counts. The report gives a deterministic exclusion table for missing
commits, ambiguous paths, non-content file operations, patch failures, parse failures, failed graph
reproduction and insufficient random controls.

A replay is one `(PR, later fixing commit)` pair. A PR can have several later fixes, but the
inferential unit is always the **PR**:

- average the five model seeds within each replay;
- pair each replay with its own five random controls;
- then average replay-level values within a PR.

This prevents fixes and seeds from being counted as independent observations. No best fix, best seed
or best random control is selected.

## Real-fix replay

For each replay:

1. Read the fixing commit and its first parent from the read-only Kafka clone.
2. Restrict its complete patch to Java paths that have S10 evidence for this `(PR, fix)` pair. Map
   the fix-parent path (`origin_path`) to the frozen PR-head path (`path`). Ambiguous mappings fail.
3. Reject path additions, removals, renames, mode changes and binary patches in version one. They do
   not express an edit to a PR-head method and require a different graph topology.
4. Materialise those frozen PR-head files in a temporary directory and apply the patch with plain
   `git apply --check`, then `git apply`. Do not use three-way application, fuzz or a working-tree
   checkout. A context offset is allowed only when Git's unchanged context matches exactly.
5. Keep every hunk on the linked path, including supporting edits in the same file. Taking only the
   line blamed by SZZ can leave a partial fix whose new names or constants were introduced by another
   hunk.
6. Require all edited Java files to remain within the parser's fixed error budget. Record ordinary
   tree-sitter recovery separately.

The clone, database, stored graphs and PR refs are read-only. Temporary replay files are discarded.

## Candidate graph rebuild

The stored version 6 graph is copied in memory. Its original base, head, file order, paths, flags and
build identity are checked before an edit.

- Read every original changed Java file at the graph's recorded base and PR head.
- Rebuild its original `FileCodeNodes` with the existing pure `code_nodes_for_file` function. Assemble
  them and require byte-for-byte equality with the stored method, AST, token and code-edge stores.
  An unedited PR that does not reproduce is excluded; it is never repaired silently.
- Cache those original per-file nodes. For a candidate, rebuild only edited Java files and assemble
  them with the cached unedited files. Replace all six code stores/relations together so token ids
  and node indices cannot drift.
- Recompute additions and deletions for the candidate head against the same PR base. Rebuild the
  target PR's eight size/test inputs with `study.real_pr.pr_numbers`, and update the two file-size
  columns. Paths, file statuses, file-type flags, graph edges and historical commit nodes stay fixed:
  the replay is an amended final source snapshot, not an invented commit history.
- Also score a **held-size sensitivity** graph that changes only the method, AST and token stores.
  This exposes a result driven by final-diff size rather than code structure. It is diagnostic and
  does not replace the prospectively fixed go/no-go rule.

`code_graph_to_hetero_data(..., bookkeeping=True)` converts each candidate. Each run then applies
its own saved training normalisation, token vocabulary and dropped feature groups before scoring.
Before any replay, re-scoring the stored graph must reproduce every saved C test probability within
the same tolerance used by `TrainedRun.check()`.

No graph-shaping pipeline file is changed for S12. The corpus `pipeline_digest` therefore remains
the identity of the graphs on which C was trained; candidate provenance is stored in S12's result
rows, not written into the source corpus.

## Five matched random controls

“Same size” is fixed as the number of distinct statement-level syntax units changed by the real
replay when the PR head is compared with the fixed candidate. “Same methods” means the same method
signatures; when a real patch changes file-scope declarations, file scope is an explicit additional
scope rather than being silently discarded.

For each replay, make five controls from deterministic seeds derived from `(PR, fix, control index)`:

1. enumerate mutable operators, booleans and numeric/string literals, plus removable statement
   units, in those scopes;
2. sample distinct statement units without replacement;
3. apply one alternative from a fixed mutation table per sampled unit;
4. require the same number of edited statement units as the replay and require the candidate to
   parse under the same rule; and
5. rebuild and score it through the identical graph path.

The fixed table contains only local substitutions: equality/inequality, relational, boolean and
arithmetic operator alternatives; boolean inversion; deterministic boundary changes to numeric
literals; string-literal empty/non-empty swaps; and replacement of a statement or field declaration
by an empty statement. The last operation is the random counterpart of G1 removing an added unit and
keeps short methods eligible. It never invents an identifier or erases a whole method declaration. A
replay with fewer eligible units than its fixed size is reported as `insufficient_random_units`, not
shrunk or sampled with replacement. Duplicate controls are rejected and deterministically resampled
up to a fixed attempt limit.

The replay's random value is the mean score drop over its five controls and five model seeds. The
report also gives control-generation coverage and the edit-size distribution, because a restrictive
control should not look successful by dropping hard PRs.

## Go or no-go test

For each eligible PR:

- real drop = original probability minus real-fix probability, averaged as described above;
- random drop = original probability minus random-control probability, averaged the same way.

The planned comparison is a two-sided paired Wilcoxon signed-rank test over PRs. The pre-specified
direction must also hold: mean real drop greater than mean random drop. The existing study A12
definition is applied to the two per-PR distributions. The replay family contains one confirmatory
comparison, so its Holm-adjusted p-value equals its raw p-value; the one-member adjustment is still
recorded for consistency with the other RQs.

**Go** only when:

- mean real drop is larger than mean random drop;
- Holm-adjusted p is below 0.05; and
- A12 is at least 0.56.

Otherwise the result is **no-go**. On no-go, S12 may localise concern but must not say what a
developer should change. Bootstrap intervals over PRs accompany the means, but do not replace the
fixed decision rule. The held-size result, each seed and each process profile are sensitivity or
descriptive results and cannot overturn the overall rule.

## Localisation

Localisation is evaluated on buggy test PRs for which the relevant C seed flags the original PR and
S10 supplies damaged Java lines. A method is damaged when its frozen PR-head span contains an S10
line. Line and method targets are deduplicated within PR before scoring.

The four fixed rankers are:

1. the tiered source counterfactual engine;
2. GNNExplainer;
3. largest changed method by changed statement/line count; and
4. a deterministic random changed-method/line baseline.

Report hit@1, hit@3, MRR and coverage at method and line level. Seed-level answers are averaged within
PR. The confirmatory localisation family is the counterfactual engine versus each of the three
baselines for method MRR and line MRR (six paired tests, Holm-corrected together). Hit rates, coverage
and all other pairings are descriptive. Cost includes elapsed seconds and model calls for successes,
failures and uncovered PRs.

The source engine has a fixed budget of at most three statement-level edits per candidate and uses
the same parse, rebuild and score path as replay. It searches G1 undo edits, then G2 operator/literal
mutations, then G3 fill-in-the-middle candidates. A candidate only clears a flag against the saved
threshold of the seed being explained. Generator comparisons and closeness to the real fix remain
Stage 3; S12 does not select a generator from test results.

## Process profiles under C

Replay and localisation are reported by the six pre-existing profiles: first-time author, prior bug
rate, core contributor, commit count, description length and bug-fix flag. These are descriptive
subgroups with PR counts and coverage; sparse or empty groups are unavailable, not zero.

C drops every process group before scoring. Consequently a process-input swap must change its score
by exactly zero apart from numerical tolerance. S12 audits that invariant once but does not present
the built-in zero as evidence that the trained model learned to ignore process. The profile splits
still test whether replay/localisation coverage and quality differ across populations.

## Dry run, outputs and execution boundary

The first end-to-end run uses 20 deterministically chosen eligible PRs only to check patching,
reproduction, control generation, rebuilding, scoring and output schemas. Its scores are discarded
and never enter the final files.

Final outputs live under `study/outputs/s12/`:

- `cohort.csv`: every starting PR/fix and its inclusion or fixed exclusion reason;
- `replays.csv`: seed-level original, real, random and held-size scores plus edit provenance;
- `localisation.csv`: ranked answers, targets, hits, coverage, calls and time;
- `summary.json`: machine-readable rules, identities, counts, tests and decisions; and
- `summary.md`: the report generated only from the other artifacts.

Patch extraction and source/graph rebuilding run on the laptop because the Kafka clone and graphs
are there. Batched candidate graphs may be copied to the department server for GPU-only scoring;
the server never needs MongoDB or a writable Kafka checkout. Exact copy and scoring commands are
added to `study/README.md` only after the dry-run artifacts and their manifest exist.

## Completed fix-replay result

The 20-PR plumbing run completed all 1,300 original, real, random and held-size model checks. Its
candidate probabilities were discarded as planned. The final resumable run then recorded all 638
starting `(PR, fix)` pairs from 272 test PRs. Eighty-four replays across 77 PRs passed exact patch,
reproduction, parsing and matched-control gates.

At the PR level, the mean real-fix drop was -0.00441 (95% bootstrap interval [-0.00731, -0.00188])
and the matched-random drop was -0.00146 [-0.00512, 0.00091]. Their difference was -0.00295
[-0.00553, -0.00033], with two-sided paired Wilcoxon Holm p = 4.92e-7 and A12 = 0.326. The fixed
direction does not hold: real fixes raised, rather than lowered, the concern probability slightly
more than the controls. With size held fixed, the difference remained negative at -0.00334
[-0.00536, -0.00165].

The decision is therefore **no-go**. S12 continues with localisation, but neither S12 nor Stage 3 may
describe a candidate as a repair or tell a developer what to change. The exact outputs are
`study/outputs/s12/cohort.csv`, `replays.csv`, `summary.json` and `summary.md`. Exact application is
restrictive: only 84 of 638 replays (13.2%) and 77 of 272 PRs (28.3%) were eligible. So the result is
stated for that clean-replay cohort, and the exclusion table is reported beside it.
