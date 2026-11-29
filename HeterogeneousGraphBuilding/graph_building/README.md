# `graph_building/` — one graph per pull request

Builds a heterogeneous graph for each PR: the PR itself, its commits, the files those commits
changed, the authors involved, and optionally a few related past PRs as context.

## Where it plugs in

```
ML_Features_*      ─┐
PRs_With_Files_*   ─┼──►  build_hetero_graph_bottom_up  ──►  graph dict
PRs_*              ─┤                                            │
Author_PR_Index_*  ─┘                                            ▼
                                            Hetero_Graphs_*  and  graphs/{owner}_{repo}/PR_*.pkl
                                                                 │
                                                                 ▼
                                                          graph_training/
```

## The graph

**Four node types.**

| Node | Represents | Count per graph |
|---|---|---|
| `pr` | The PR being classified, plus optional related past PRs | 1 + N |
| `commit` | Each commit in the PR | a few to ~100 |
| `file` | Each file those commits changed | a few to hundreds |
| `author` | Each distinct commit author | usually 1 to 3 |

**Ten edge types**, five relations each with a reverse copy. The reverses exist because `SAGEConv`
only passes messages along the edge direction; without them the PR node could never receive anything
from its own commits.

| Forward | Reverse | Meaning |
|---|---|---|
| `file → modified_by → commit` | `commit → rev_modified_by → file` | this commit changed this file |
| `commit → belongs_to → pr` | `pr → rev_belongs_to → commit` | this commit is in this PR |
| `author → authored → commit` | `commit → rev_authored → author` | who wrote it |
| `author → created → pr` | `pr → rev_created → author` | who opened it |
| `file → relates_to → file` | symmetric | the two files are related |
| `pr → similar_to → pr` | symmetric | this PR resembles a past one |

### The two interesting edges

**`file relates_to file`** is built one of two ways. By default, **files in the same directory are
connected**. Directory co-location is a proxy for relatedness, not a measure of it. With
`--use-imports` it instead parses import statements to connect files that genuinely depend on each
other, which is slower and needs file contents fetched.

So in the normal configuration, the only structural signal in the graph is which folder a file
happens to sit in. Worth knowing before drawing conclusions from it.

**`pr similar_to pr`** attaches N past PRs as extra `pr` nodes. Only *earlier* PRs are eligible, so
nothing leaks from the future. Selection mode is one of `cosine` over feature vectors,
`same_author_recent`, or `author_overlap_recent`.

Because extra `pr` nodes exist, the model needs to know which one is the target. That is the
`is_main` boolean mask, set on index 0 at load time.

## Node features

With `--use-embeddings`, text-bearing nodes carry a 768-dimensional CodeBERT vector alongside their
numbers.

| Node | Plain | With embeddings | Composition |
|---|---:|---:|---|
| `pr` | 13 | 781 | 13 numbers + title and description embedding |
| `commit` | 10 | 778 | 10 numbers + commit message embedding |
| `file` | 10 | 778 | 10 numbers + patch embedding |
| `author` | 8 | 8 | history features, no text |

**The default is no embeddings.** `use_embeddings` defaults to `False` in the builder, the batch
driver and the CLI.

**The PR node uses only 13 of the 134 available features.** All 39 linked-issue features, all 12
temporal features and most text features are dropped. The author features are not lost; they moved to
the author node, which is the more natural place for them in a graph.

**The author node is deliberately leakage-free.** `author_account_age_days`, `author_followers`,
`author_following` and `author_public_repos` are removed with a comment explaining why: they describe
the author as they are today, not as they were when the PR was opened. Worth preserving in anything
built on top.

## Version 6: method and AST nodes

`build_all_graphs.py --code-nodes` builds graphs of version 6. They keep the four node types and the ten
edge types above and add, from each PR's real change:

| Node | Represents | Width |
|---|---|---:|
| `method` | one method the PR changed, with its before and after measurements and its change kind | 39 |
| `ast` | one syntax node kept by pruning, with its edit action and its place in the tree | 10, plus a kind id |

Both also carry the sub-tokens of their names and types, which training turns into ids. Three relations,
each with a reverse, join them: `ast child_of ast` (the tree), `ast in_method method` and
`method part_of file`. A PR that changes no Java file has empty method and ast stores of the right widths.

- **The change** is the PR's own commits, read from a local clone with the PR heads under
  `refs/prrisk/pr/<n>` (`tools/fetch_pr_refs.py`), so files a merge commit brought in are left out. The
  file nodes follow it too.
- **Output** is one pickle per PR, a summary row per PR in `build_summary.jsonl`, and `build_config.json`.
  Only a small index row goes to MongoDB, and only when the build saves there.
- **A rerun** builds only what is missing or out of date. The graph's build record holds digests of the
  schema, the graph-shaping source files, the configuration and the tool versions, and any difference
  rebuilds it.
- **Checks:** packages must match `requirements-graph.txt` (`--allow-version-mismatch` overrides it), and
  the kind vocabulary must match the grammar.

```powershell
python build_all_graphs.py --db-name prism_kafka_test --repo-owner apache --repo-name kafka `
  --output-dir ..\..\study\graphs\kafka_S9 --no-save-to-mongo --work-db-name prrisk_study `
  --pr-list ..\..\study\data\kafka_prs.csv --code-nodes --repo-path ..\..\repos\kafka_repo
```

`--summarise` writes `build_summary.json` and `.md`. It can be added to a build or run alone. Embeddings,
import edges and sibling PRs are not supported with `--code-nodes`. The design is in
[S9_BUILD_PLAN.md](../../docs/studies/S9_BUILD_PLAN.md).

## How the diff reaches the model

Through the **file node**, as text.

```
GitHub per-file patch  ──►  clean_code_patch (strip diff metadata)
                       ──►  CodeBERT, max_length=128, frozen
                       ──►  mean-pool, L2-normalise  ──►  768 dims
```

Four limits worth knowing:

1. **Truncated at 128 tokens**, roughly 10 to 20 lines of Java. It truncates rather than chunks, so
   for anything but a tiny patch the model sees the beginning and nothing else.
2. **CodeBERT is frozen.** Computed once at build time and baked in. No gradient reaches it.
3. **It is sequence semantics, not structure.** No AST, no control flow, no data flow.
4. **It embeds the diff, not the code.** A fragment with unbalanced braces and no enclosing class.
   Fine for a sequence model, useless to a parser, and the reason AST work needs base and head file
   versions instead.

## Files

| File | Purpose |
|---|---|
| `build_hetero_graph_bottom_up.py` | Core single-PR builder. Returns a plain dict keyed by node type and `(src, rel, dst)` tuples |
| `build_all_graphs.py` | Batch driver with multiprocessing. Writes pickles and/or MongoDB |
| `build_code_graphs.py` | Batch build of version 6 graphs, behind `--code-nodes` |
| `pr_graph.py` | `build_pr_graph`: one PR's version 6 graph, used by the build and by `score_pr.py` |
| `code_nodes.py` | The method and ast nodes of one changed file, and how they join a graph |
| `real_change.py` | The stored documents made consistent with a PR's real change |
| `pr_documents.py` | Reads the MongoDB documents of 200 PRs at a time |
| `tests/` | Unit tests, with an in-memory MongoDB |
| `build_author_pr_index.py` | Builds `Author_PR_Index_*`, a cache for author-overlap related-PR selection |
| `author_extractor.py` | Historical-only author features, guarded by PR date |
| `edge_builders.py` | Edge-index construction, including `FileToFileEdgeBuilder` |
| `file_content_fetcher.py` | Fetches file source from GitHub raw URLs |
| `node_encoders.py` | Plain encoders plus `FeatureNormalizer`. **The default** |
| `node_encoders_with_embedding.py` | CodeBERT-augmented encoders |
| `text_embedding/clean_text.py` | Text normalisation before tokenising |
| `text_embedding/codebert_embedding.py` | The embedding call itself |

## Running

Single PR, in memory, optionally saved:

```powershell
python HeterogeneousGraphBuilding\graph_building\build_hetero_graph_bottom_up.py `
  --pr-number 4596 --repo-owner apache --repo-name kafka `
  --db-name prrisk_kafka --use-file-edges --output graphs\apache_kafka\PR_4596.pkl
```

All PRs for one repository:

```powershell
python HeterogeneousGraphBuilding\graph_building\build_all_graphs.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka `
  --parallel --workers 8 --skip-existing
```

| Flag | Effect |
|---|---|
| `--skip-existing` | Keep existing graphs. **On by default** |
| `--rebuild-all` | Overwrite. Needed after any change to node features or types |
| `--use-embeddings` | CodeBERT encoders. Needs transformers and torch |
| `--disable-file-code-embedding` | Keep embeddings but zero the patch vector |
| `--use-imports` | Real import-based file edges instead of directory proxy. Slower |
| `--no-file-file-edges` | Drop file-to-file edges entirely |
| `--n-similar-prs N` | Related past PR nodes. `0` disables |
| `--similar-pr-mode` | `cosine`, `same_author_recent`, `author_overlap_recent` |
| `--limit N` | Build only N. Useful for a smoke test |

## Gotchas

**`file.patch` is stripped before writing to MongoDB.** `STRIP_FILE_PATCH_FOR_MONGO` is `True`, to
stay under the 16 MB document limit. The pickles keep it. If you need patch text downstream, read the
pickles and not `Hetero_Graphs_*`.

**`file_content_fetcher.py` fetches only the head blob.** The URL is pinned to the commit SHA GitHub
returned for that file entry. There is no parent fetch and no `previous_filename` handling. Version 6
graphs do not use it: they read both sides of every changed file from a local clone
(`ast_pipeline/source_provider.py`).

**No caching on this branch.** The `cache/` entry in `.gitignore` is a leftover from a branch we did
not migrate. Fetching will hit the API every time.

**Adding a node type means rebuilding every graph.** `graph_version` exists for exactly this. Plan a
versioned pass rather than relying on `--skip-existing`.
