# `tools/` — collection export helpers

Two scripts for getting MongoDB collections out as CSV. Not part of any pipeline stage; run them by
hand when you need a flat file.

## Where they plug in

```
any collection  ──►  export_collection_to_csv          ──►  file.csv
ML_Label_Input_*  ──►  export_collection_to_csv_flatten  ──►  Multi-Label-pipeline/*.csv
```

The second one is the bridge into `Multi-Label-pipeline/`, which reads CSV rather than MongoDB.

## `export_collection_to_csv.py`

General purpose. Either name the collection outright, or give owner and repository and let it build
the default name.

```bash
python tools/export_collection_to_csv.py \
  --db-name prrisk_kafka --collection ML_Features_apache_kafka --out-file kafka.csv

python tools/export_collection_to_csv.py \
  --db-name prrisk_kafka --repo-owner apache --repo-name kafka --out-file kafka.csv
```

## `export_collection_to_csv_flatten.py`

Same, but flattens the nested `szz_origin_issues` field into columns so the multi-label pipeline can
read it. That field is a list of dictionaries, each with `issue_key`, `jira_url`, `issue_type`,
`priority`, `status` and `title`.

```bash
python tools/export_collection_to_csv_flatten.py \
  --db-name prrisk_kafka --collection ML_Label_Input_apache_kafka \
  --out-file Multi-Label-pipeline/ML_Label_Input_apache_kafka.csv
```

The output has to land inside `Multi-Label-pipeline/`, since that is where the loop resolves the path
from.

### One defect to know about

For PRs with **no** SZZ issues, `flatten_szz_issues()` returns a key named `szz_issues_json` instead
of `szz_origin_issues`. The column is therefore simply absent for those rows, pandas reads it as
NaN, and the downstream `.isna()` filter in `run_selection.py` works **by accident rather than by
design**.

It happens to produce the right behaviour today. It will stop doing so the moment anything starts
reading that column for another purpose.

## Note

This script's input, `ML_Label_Input_*`, is produced by `prepare_labeling.py`, which is not on the
branch tip. It is recovered under [`recovered/attach_issue_ticket_features/`](../recovered/) and has
not been reviewed or run.
