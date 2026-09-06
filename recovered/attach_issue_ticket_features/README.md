# Multi-label dataset preparation

This folder contains tools to create a MongoDB collection suitable for manual multi-labeling.

Main script:

- `prepare_labeling.py` — generic CLI utility to filter an existing ML dataset collection, attach issue details, optionally follow SZZ mappings to include additional issues, and write to a new collection or export to JSONL.

Quick examples

1) Create a filtered collection with only a few fields:

```bash
export MONGODB_CONNECTION_STRING="mongodb://bore.pub:47545/"
python prepare_labeling.py \
  --mongo-uri "$MONGODB_CONNECTION_STRING" \
  --db-name apache_kafka \
  --src-collection ML_Features_apache_kafka \
  --dst-collection ML_Label_Input_apache_kafka \
  --keep-fields pr_number,title,summary,files_changed,labels \
  --batch-size 1000
```

2) Attach issue details from an `issues` collection and include SZZ-derived issues:

```bash
python prepare_labeling.py \
  --mongo-uri "$MONGODB_CONNECTION_STRING" \
  --db-name apache_kafka \
  --src-collection ML_Features_apache_kafka \
  --dst-collection ML_Label_Input_apache_kafka \
  --keep-fields pr_number,title,summary,files_changed \
  --include-issue-details --issue-collection issues \
  --include-szz --szz-collection SZZ_Results --szz-pr-field buggy_pr --szz-issue-field issue_key
```

Notes

- The script tries to be schema-flexible. If your source docs use different field names, supply them via the CLI flags.
- If your network runs through a tunnel (bore.pub) expect higher latency; consider exporting to JSONL and writing locally later.
