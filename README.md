# PR Risk Prediction

Predicting **what kind of risk** a pull request carries, and explaining the prediction well enough
that a reviewer knows where to look.

The starting point is an inherited system that predicts whether a PR is likely to introduce a
defect, as a single yes or no, from a heterogeneous graph of the PR, its commits, its changed files
and its authors. This project extends that in three directions:

- **Fine-grained risk types.** Four independent labels rather than one binary verdict: bug,
  security, performance, maintainability. A PR may carry several at once.
- **Code structure in the graph.** A `method` node per changed method and the pruned change subtree
  as `ast` nodes beneath it, so the model can see how a change is arranged and not only how large it
  is.
- **Explanation.** Which files, methods and lines the model relied on for each predicted risk type.

Provenance is in [ATTRIBUTION.md](ATTRIBUTION.md). Inherited bugs we chose not to fix are in
[KNOWN_ISSUES.md](KNOWN_ISSUES.md).

---

## Contents

1. [How it fits together](#how-it-fits-together)
2. [Layout](#layout)
3. [Prerequisites](#prerequisites)
4. [Setup](#setup)
5. [Running the collection pipeline](#running-the-collection-pipeline)
6. [Per-project commands](#per-project-commands)
7. [Output collections](#output-collections)
8. [Building graphs](#building-graphs)
9. [Training](#training)
10. [Risk scoring](#risk-scoring)
11. [Exporting data](#exporting-data)
12. [Documentation](#documentation)
13. [Status](#status)

---

## How it fits together

Two halves. The collection pipeline builds a labelled feature table in MongoDB; the graph side turns
that into graphs, a model, and calibrated risk bands.

```
                    ┌──────────────── COLLECTION (run_pipeline.py) ────────────────┐
                    │                                                              │
  Jira  ──►  [1] Issues_{KEY} ──┐                                                  │
                                ├──► [3] SZZ_{KEY} ──► [4] Buggy_PRs_*             │
GitHub  ──►  [2] PRs_{o}_{r} ───┘                       NonBuggy_PRs_*             │
                                                              │                    │
                                              [5] Features_*  │                    │
                                                              ▼                    │
                                              [6] ML_Features_{owner}_{repo}       │
                    └──────────────────────────────┬───────────────────────────────┘
                                                   │
                    ┌──────────────────────────────▼──── GRAPH (HeterogeneousGraphBuilding/) ───┐
                    │                                                                           │
                    │  prepare_prs_with_files ──► PRs_With_Files_*                               │
                    │                                    │                                       │
                    │  graph_building ──► Hetero_Graphs_*, graphs/{owner}_{repo}/PR_*.pkl        │
                    │                                    │                                       │
                    │  graph_training ──► checkpoints/                                           │
                    │                                    │                                       │
                    │  RiskScoring ──► calibrated probabilities ──► risk bands                   │
                    └───────────────────────────────────────────────────────────────────────────┘
```

| Stage | Does | Reads | Writes |
|---|---|---|---|
| 1 | Collect Jira issues | Jira API or CSV export | `Issues_{KEY}` |
| 2 | Collect merged PRs | GitHub GraphQL | `PRs_{owner}_{repo}` |
| 3 | SZZ: find bug-introducing commits | `Issues_{KEY}`, local clone | `SZZ_{KEY}` |
| 4 | Map those commits to PRs | `SZZ_{KEY}`, `PRs_*` | `Buggy_PRs_*`, `NonBuggy_PRs_*` |
| 5 | Extract 134 features | all of the above | `Features_*` |
| 6 | Filter and anonymise | `Features_*` | `ML_Features_*` |

**Every stage is resumable.** Each checks whether its output already exists and skips unless
`--force` is passed, so an interrupted run picks up where it stopped.

Each directory has its own README covering inputs, outputs and gotchas:
[config](config/README.md) ·
[DataCollection](DataCollection/README.md) ·
[SZZAnalysis](SZZAnalysis/README.md) ·
[Mapping](Mapping/README.md) ·
[FeatureExtraction](FeatureExtraction/README.md) ·
[Multi-Label-pipeline](Multi-Label-pipeline/README.md) ·
[tools](tools/README.md) ·
[HeterogeneousGraphBuilding](HeterogeneousGraphBuilding/README.md)

## Layout

```
config/                       pipeline configuration and loader
DataCollection/               stages 1 and 2: Jira issues, GitHub PRs
SZZAnalysis/                  stage 3: bug-introducing commit identification
Mapping/                      stage 4: commit to PR mapping, is_buggy decided here
FeatureExtraction/            stages 5 and 6: features, then filtering
Multi-Label-pipeline/         risk-type labelling, separate entry point
tools/                        collection export helpers
run_pipeline.py               collection entry point

HeterogeneousGraphBuilding/   graph building, GNN training, risk scoring

docs/                         our analysis of the inherited code, and our design
recovered/                    files recovered from deleted history, quarantined
artifacts/                    generated, gitignored
```

Directory and file names mirror the source repository deliberately, so our tree stays diffable
against theirs.

## Prerequisites

| | |
|---|---|
| Python | 3.10 or newer |
| MongoDB | 5.0 or newer, Community Edition is fine |
| Git | for cloning the target repositories |
| Disk | roughly 50 GB for all clones plus MongoDB data |
| RAM | 8 GB minimum, 16 GB for Spark and Hadoop |

### MongoDB

```bash
# Ubuntu / Debian
wget -qO - https://www.mongodb.org/static/pgp/server-5.0.asc | sudo apt-key add -
echo "deb [ arch=amd64,arm64 ] https://repo.mongodb.org/apt/ubuntu focal/mongodb-org/5.0 multiverse" \
  | sudo tee /etc/apt/sources.list.d/mongodb-org-5.0.list
sudo apt-get update && sudo apt-get install -y mongodb-org
sudo systemctl start mongod && sudo systemctl enable mongod

# macOS
brew tap mongodb/brew && brew install mongodb-community@5.0
brew services start mongodb-community@5.0
```

Windows: install from the [MongoDB Download Center](https://www.mongodb.com/try/download/community).

Confirm it is reachable:

```powershell
python -c "from pymongo import MongoClient; c=MongoClient('mongodb://localhost:27017/', serverSelectionTimeoutMS=2000); print(c.admin.command('ping'))"
```

## Setup

### 1. Clone and create a virtual environment

```powershell
git clone https://github.com/ThejithaR/PR_Risk_Main.git
cd PR_Risk_Main

python -m venv .venv
.\.venv\Scripts\Activate.ps1        # Windows
# source .venv/bin/activate         # Linux / macOS

python -m pip install --upgrade pip
```

### 2. Install dependencies

```powershell
pip install -r requirements.txt          # collection pipeline
pip install -r requirements-graph.txt    # graph building, training, risk scoring
```

`requirements-graph.txt` is a pinned freeze. Torch and torch-geometric are version-sensitive and this
combination is known to work. For CUDA, install torch first from the PyTorch index matching your
driver, then the PyG companion wheels; the file header has the commands.

### 3. Credentials

```powershell
copy .env.example .env
```

Then fill it in:

```
GITHUB_TOKEN_1=ghp_...
GITHUB_TOKEN_2=ghp_...
GITHUB_TOKEN_3=ghp_...
JIRA_USERNAME=you@example.com
JIRA_TOKEN=...
MONGO_URI=mongodb://localhost:27017/
```

**GitHub tokens** need only the `public_repo` scope. Generate at
<https://github.com/settings/tokens>. Each gives 5000 requests per hour and they are rotated; without
one you get 60, which is not enough for any project here. Three is comfortable.

**Jira credentials** can be left blank for Apache projects, which allow anonymous access. They are
required for the Red Hat (WildFly) and Hibernate tenants. API token from
<https://id.atlassian.com/manage-profile/security/api-tokens>.

`.env` is gitignored. Never commit it.

### 4. Clone the target repositories

SZZ needs local clones to run `git blame`. Put them under `repos/`, which is gitignored.

```bash
mkdir -p repos && cd repos

git clone https://github.com/apache/kafka.git         kafka_repo      # ~1.5 GB
git clone https://github.com/apache/spark.git         spark_repo      # ~2.0 GB
git clone https://github.com/apache/hadoop.git        hadoop_repo     # ~2.5 GB
git clone https://github.com/apache/hbase.git         hbase_repo      # ~1.0 GB
git clone https://github.com/apache/flink.git         flink_repo      # ~1.8 GB
git clone https://github.com/apache/camel.git         camel_repo      # ~1.5 GB
git clone https://github.com/apache/beam.git          beam_repo       # ~1.5 GB
git clone https://github.com/wildfly/wildfly.git      wildfly         # ~1.2 GB
git clone https://github.com/hibernate/hibernate-orm.git hibernate-orm # ~0.8 GB

cd ..
```

Clone only what you need. Each project is independent.

## Running the collection pipeline

```powershell
$env:PYTHONPATH = (Get-Location).Path          # PowerShell
# export PYTHONPATH=$(pwd)                     # bash

python run_pipeline.py <repo_owner> <repo_name> <PROJECT_KEY> <repo_path> <db_name>
```

| Argument | Meaning | Example |
|---|---|---|
| `repo_owner` | GitHub organisation or user | `apache` |
| `repo_name` | Repository name | `kafka` |
| `PROJECT_KEY` | Jira project key | `KAFKA` |
| `repo_path` | Local clone | `repos/kafka_repo` |
| `db_name` | MongoDB database | `prrisk_kafka` |

We use a `prrisk_*` namespace. The inherited `prism_*` databases are left untouched, so a re-run can
never overwrite a comparison point.

Expect hours per project. Stage 2 and stage 5 dominate, both API-bound.

### Jira tenant

Apache projects work as shipped. **WildFly and Hibernate need `jira.base_url` changed** in
`config/pipeline_config.yml` before the run, and changed back afterwards.

```yaml
base_url: "https://issues.apache.org/jira"       # Apache: Kafka, Spark, Hadoop, HBase, Flink, Camel, Beam
# base_url: "https://issues.redhat.com"          # WildFly
# base_url: "https://hibernate.atlassian.net"    # Hibernate
```

Pointing it at the wrong tenant returns HTTP 410 for unknown project keys, which reads like a network
fault rather than a config error.

## Per-project commands

Activate the virtual environment and set `PYTHONPATH` first, every time.

```powershell
.\.venv\Scripts\Activate.ps1
$env:PYTHONPATH = (Get-Location).Path
```

### Apache projects

No configuration change needed.

```powershell
# Kafka
python run_pipeline.py apache kafka KAFKA repos/kafka_repo prrisk_kafka

# Spark
python run_pipeline.py apache spark SPARK repos/spark_repo prrisk_spark

# Hadoop
python run_pipeline.py apache hadoop HADOOP repos/hadoop_repo prrisk_hadoop

# HBase
python run_pipeline.py apache hbase HBASE repos/hbase_repo prrisk_hbase

# Flink
python run_pipeline.py apache flink FLINK repos/flink_repo prrisk_flink

# Camel
python run_pipeline.py apache camel CAMEL repos/camel_repo prrisk_camel

# Beam
python run_pipeline.py apache beam BEAM repos/beam_repo prrisk_beam
```

### WildFly

Set `base_url: "https://issues.redhat.com"` in `config/pipeline_config.yml` first.

```powershell
python run_pipeline.py wildfly wildfly WFLY repos/wildfly prrisk_wildfly
```

Change the URL back to Apache afterwards.

### Hibernate ORM

Set `base_url: "https://hibernate.atlassian.net"` first.

```powershell
python run_pipeline.py hibernate hibernate-orm HHH repos/hibernate-orm prrisk_hibernate
```

Change the URL back to Apache afterwards.

### Running a single stage

Each stage is also a standalone script, which is how you re-run one without repeating the others.

```powershell
python DataCollection/IssueCollection/jira_issue_collector.py KAFKA prrisk_kafka
python DataCollection/PRCollection/github_pr_collector.py apache kafka prrisk_kafka
python SZZAnalysis/szz_orchestrator.py repos/kafka_repo KAFKA prrisk_kafka
python Mapping/pr_commit_mapper.py apache kafka KAFKA prrisk_kafka --identify-non-buggy
python FeatureExtraction/comprehensive_feature_extractor.py --repo-owner apache --repo-name kafka --project-key KAFKA --db-name prrisk_kafka
python FeatureExtraction/ml_data_filter.py --repo-owner apache --repo-name kafka --project-key KAFKA --db-name prrisk_kafka --create-collection
```

Add `--force` to any stage to recompute rather than resume.

## Output collections

Per project, in its own database:

| Collection | Contents |
|---|---|
| `Issues_{KEY}` | Jira issues, all types. Filtering to bugs happens in stage 3 |
| `PRs_{owner}_{repo}` | Merged PRs with their commits |
| `SZZ_{KEY}` | bug-fixing to bug-introducing commit links |
| `SZZ_{KEY}_enhanced` | Diagnostic only. No readers. Duplicates on re-run |
| `Buggy_PRs_{owner}_{repo}` | PRs a defect was traced to |
| `NonBuggy_PRs_{owner}_{repo}` | PRs with no traced defect that survived the 2-year window |
| `Features_{owner}_{repo}` | 134 features per PR |
| `ML_Features_{owner}_{repo}` | Filtered, anonymised, ready to train on |

`ML_Features_*` is the handover point to the graph side.

**`NonBuggy` means "no defect traced within two years", not "defect-free".** It inherits every false
negative from SZZ, and PRs merged inside the window are excluded rather than labelled.

Also written to disk: `szz_results/{KEY}/szz_results.json`, which is **the only place per-file SZZ
detail survives**. `SZZ_{KEY}.files` is always empty; see [KNOWN_ISSUES.md](KNOWN_ISSUES.md) issue 4.

## Building graphs

```powershell
# once per repository: fetch per-commit file data
python HeterogeneousGraphBuilding\prepare_prs_with_files.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka

# build every graph
python HeterogeneousGraphBuilding\graph_building\build_all_graphs.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka `
  --parallel --workers 8 --skip-existing
```

Smoke-test with `--limit 10` on both before committing to a full run.

All repositories in `db_name.json`:

```powershell
$map = Get-Content db_name.json | ConvertFrom-Json
$map.PSObject.Properties | ForEach-Object {
  $owner, $repo = $_.Name -split '/', 2
  python HeterogeneousGraphBuilding\graph_building\build_all_graphs.py `
    --db-name $_.Value --repo-owner $owner --repo-name $repo `
    --parallel --workers 8 --skip-existing
}
```

Details, flags and the graph schema: [graph_building README](HeterogeneousGraphBuilding/graph_building/README.md).

Graphs with `method` and `ast` nodes need a clone of the repository with the PR heads. Fetch them once, then
add `--code-nodes` and `--repo-path` to the build:

```powershell
python tools\fetch_pr_refs.py --help          # the PR heads under refs/prrisk/pr/<n>
python HeterogeneousGraphBuilding\graph_building\build_all_graphs.py `
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka `
  --output-dir graphs\apache_kafka_code --code-nodes --repo-path repos\kafka_repo
```

A trained run on such graphs scores one PR of MongoDB with
`HeterogeneousGraphBuilding\graph_training\score_pr.py`. The
[S9 plan](docs/studies/S9_BUILD_PLAN.md) explains the graphs.

## Training

```powershell
# single repository, time-based split
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --graph_dir "graphs/apache_kafka" --epochs 100 --batch_size 16 `
  --split_strategy time --checkpoint_dir checkpoints/kafka_time

# cross-project: train on some repositories, test on unseen ones
python HeterogeneousGraphBuilding\graph_training\train_gnn.py `
  --train_dir "graphs/apache_beam,graphs/apache_flink,graphs/apache_hadoop,graphs/apache_hbase,graphs/apache_kafka" `
  --val_dir "graphs/apache_camel" `
  --test_dir "graphs/hibernate_hibernate-orm,graphs/wildfly_wildfly" `
  --epochs 100 --batch_size 16
```

Time-based splitting is the default and the correct one. A random split lets the model learn from PRs
merged after the ones it is tested on.

Hyperparameter search:

```powershell
python HeterogeneousGraphBuilding\graph_training\tune_hyperparameters.py `
  --graph_dir "graphs/apache_kafka" --n_trials 20 --max_epochs 30 `
  --output_dir tuning_results --storage sqlite:///optuna_kafka.db
```

Details: [graph_training README](HeterogeneousGraphBuilding/graph_training/README.md).

## Risk scoring

Turns a trained model's output into calibrated probabilities and then named risk bands.

```powershell
python HeterogeneousGraphBuilding\RiskScoring\scripts\fit_temperature_scaling.py
python HeterogeneousGraphBuilding\RiskScoring\scripts\construct_risk_bands_chimerge.py
cd HeterogeneousGraphBuilding\RiskScoring\scripts\experiments
python run_all_experiments.py
```

**These take no command-line arguments.** Configuration is module-level constants, and three need
editing for our setup. See the [RiskScoring README](HeterogeneousGraphBuilding/RiskScoring/README.md).

## Exporting data

```powershell
# class balance and filter rates, writes nothing
python FeatureExtraction\ml_data_filter.py `
  --repo-owner apache --repo-name kafka --db-name prrisk_kafka --analyze

# any collection to CSV
python tools\export_collection_to_csv.py `
  --db-name prrisk_kafka --collection ML_Features_apache_kafka --out-file kafka.csv
```

## Documentation

`docs/` holds **our** documents, one folder per kind: analysis of the inherited code
(`inherited/`), the design for our extensions (`design/`), implementation research and status
(`impl/`), studies with their PDF editions (`studies/`), slide material (`presentations/`), and the
kit that builds the PDF reports (`report_kit/`). The analysis is a secondary source: accurate on
mechanism, but recording our reading rather than the original authors' intent. Every claim about
their code cites a file and a line.

Start with [docs/README.md](docs/README.md), which indexes every document and suggests a reading
order.

Also at the root:

- [ATTRIBUTION.md](ATTRIBUTION.md) — what came from where, with commit SHAs
- [KNOWN_ISSUES.md](KNOWN_ISSUES.md) — 26 inherited bugs we deliberately did not fix, ordered by how
  much damage each does while looking like nothing is wrong

**If a run finishes with zero buggy PRs, read issue 1 first.** The Jira REST path stores JSON where
every downstream reader expects CSV column names, so the bug corpus matches nothing and the positive
class comes out silently empty with no error raised.

## Status

The inherited pipeline is migrated, runnable and documented. Not yet started:

- **PR-SZZ**, to sit alongside the existing blame-based SZZ so the two can be compared on the same
  corpus
- **The multi-label risk head** and its annotation loop
- **The explanation component**

Design for all of these is in `docs/design/EXTENDING_THE_GNN.md` and `docs/design/EXPLAINABILITY.md`.
`method` and `ast` nodes in graph building, with a per-type pooled readout, are built
([S9 plan](docs/studies/S9_BUILD_PLAN.md)). They are being evaluated on Kafka.
