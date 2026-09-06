# PR Risk Prediction

Predicting **what kind of risk** a pull request carries, and explaining the prediction well enough
that a reviewer knows where to look.

The starting point is an inherited system that predicts whether a PR is likely to introduce a
defect, as a single yes or no, from a heterogeneous graph of the PR, its commits, its changed files
and its authors. This project extends that in three directions:

- **Fine-grained risk types.** Four independent labels rather than one binary verdict: bug,
  security, performance, maintainability. A PR may carry several at once.
- **Code structure in the graph.** A `method` node per changed method and the pruned change subtree
  as `ast` nodes beneath it, so the model can see how a change is arranged and not just how large it
  is.
- **Explanation.** Which files, methods and lines the model relied on for each predicted risk type.

Where the inherited work came from, and what we have changed, is recorded in
[ATTRIBUTION.md](ATTRIBUTION.md).

---

## Layout

```
config/                       pipeline configuration and loader
DataCollection/               Jira issue and GitHub PR collectors
SZZAnalysis/                  bug-introducing commit identification
Mapping/                      bug-introducing commit to PR mapping
FeatureExtraction/            PR feature extraction and ML filtering
Multi-Label-pipeline/         risk-type labelling: active learning + LLM oracle
tools/                        collection export helpers
run_pipeline.py               data collection entry point

HeterogeneousGraphBuilding/   graph building, GNN training, risk scoring

docs/                         our analysis of the inherited code
recovered/                    files recovered from deleted history, quarantined
artifacts/                    generated, gitignored
```

Directory and file names deliberately mirror the source repository so our tree stays diffable
against it.

## Setup

Requires Python 3.10+, MongoDB 5.0+, and Git.

```powershell
git clone https://github.com/PR-Risk-Prediction/PR_Risk_Main.git
cd PR_Risk_Main

python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip

pip install -r requirements.txt          # data collection
pip install -r requirements-graph.txt    # graph building and training
```

Copy `.env.example` to `.env` and fill it in. GitHub tokens are needed for PR collection; several are
rotated to stay inside the rate limit. Jira credentials can be left blank for Apache projects, which
allow anonymous access, but are required for the Red Hat and Hibernate tenants.

Confirm MongoDB is reachable:

```powershell
python -c "from pymongo import MongoClient; c=MongoClient('mongodb://localhost:27017/', serverSelectionTimeoutMS=2000); print(c.admin.command('ping'))"
```

SZZ analysis reads local clones of the target repositories. Put them under `repos/`, which is
gitignored:

```powershell
mkdir repos; cd repos
git clone https://github.com/apache/kafka.git kafka_repo
cd ..
```

Budget roughly 1 to 2.5 GB per project.

## Running the collection pipeline

Six stages: Jira issues, GitHub PRs, SZZ analysis, PR-commit mapping, feature extraction, ML
filtering. Each stage skips work that is already done, so a re-run resumes rather than restarting.

```powershell
$env:PYTHONPATH = (Get-Location).Path
python run_pipeline.py <repo_owner> <repo_name> <PROJECT_KEY> <repo_path> <db_name>
```

For example:

```powershell
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka
```

Databases use a `prrisk_*` namespace, kept separate from the inherited `prism_*` databases so that a
re-run can never overwrite the reproduction baseline. `db_name.json` holds the mapping.

Jira tenants other than Apache need `jira.base_url` changed in `config/pipeline_config.yml` before
the run, and changed back afterwards. WildFly uses `https://issues.redhat.com`, Hibernate uses
`https://hibernate.atlassian.net`.

Output per project:

| Collection | Contents |
|---|---|
| `Issues_{KEY}` | Jira issues, all types |
| `PRs_{owner}_{repo}` | Merged PRs with commits |
| `SZZ_{KEY}` | bug-fixing to bug-introducing commit links |
| `Buggy_PRs_*` / `NonBuggy_PRs_*` | PR-level labels |
| `Features_*` | 134 extracted features |
| `ML_Features_*` | filtered and anonymised, ready for training |

## Building graphs and training

```powershell
python HeterogeneousGraphBuilding\prepare_prs_with_files.py --db-name prrisk_kafka --repo-owner apache --repo-name kafka
python HeterogeneousGraphBuilding\graph_building\build_all_graphs.py --db-name prrisk_kafka --repo-owner apache --repo-name kafka --parallel --skip-existing
python HeterogeneousGraphBuilding\graph_training\train_gnn.py --graph_dir "graphs/apache_kafka" --epochs 100 --split_strategy time
```

Every script takes `--help`. Flags are documented in `docs/GNN_ARCHITECTURE.md`.

## Documentation

`docs/` is **our** analysis of the inherited code, written while reading it. It is a secondary
source: accurate on mechanism, but it records our reading rather than the original authors' intent.
Claims about their code cite a file and line so they can be checked.

| Document | Covers |
|---|---|
| `PIPELINE.md` | the six collection stages end to end |
| `FEATURE_EXTRACTION.md` | all 134 features, label provenance, leakage controls |
| `MULTI_LABEL_PIPELINE.md` | the risk-type labelling pipeline and its gaps |
| `GNN_ARCHITECTURE.md` | the inherited graph and model |
| `EXTENDING_THE_GNN.md` | the risk-type model and the AST extension |
| `EXPLAINABILITY.md` | the explanation component |
| `METHODOLOGY_DIAGRAMS.md` | methodology diagrams for the proposal |
| `GNN_VARIANT_STUDY_AND_FIGURES.md` | the convolution comparison and figure sources |
| `LITREVIEW_INSIGHT5_EXPLAINABILITY.md` | literature review material on explainability |

[KNOWN_ISSUES.md](KNOWN_ISSUES.md) lists the bugs we found in the inherited code and deliberately did
not fix, so that reproducing the previous result stays honest.

## Status

The inherited pipeline is migrated and runnable. Not yet started:

- PR-SZZ, alongside the existing blame-based SZZ so the two can be compared
- `method` and `ast` nodes in graph building
- the risk-type head and its annotation loop
- the explanation component
