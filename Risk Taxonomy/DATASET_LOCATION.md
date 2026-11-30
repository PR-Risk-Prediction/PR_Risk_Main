# Taxonomy dataset location

Generated taxonomy datasets are stored outside Git to prevent repository growth.

- Current candidate version: `prrt-20261125-v0.2.0`
- Snapshot date: 25 November 2026
- Status: `passed_with_review_gate` (28/28 automated checks passed)
- Google Drive folder: [Taxonomy Dataset](https://drive.google.com/drive/folders/1aS-iT-_n9Q1_cMaKGAUxif4Uaeb35tR5)

The Drive folder contains:

- `prrt-20261125-v0.2.0-core.zip`: canonical episodes, Jira–PR links, splits, exclusions, human-review worklists, reports, schemas, configuration, and reproduction scripts.
- `prrt-20261125-v0.2.0-raw-snapshot.zip`: relationship-scoped curated Jira, PR, and SZZ source snapshots.
- Standalone README, manifest, preparation report, validation report, project inventory, and archive SHA-256 checksums.

The current version contains 13,410 provisional episodes derived from 23,235 review-eligible Jira–PR relationships across Beam, Camel, Flink, Hadoop, HBase, and Kafka. All eligible links remain pending human review; this is not yet a frozen ground-truth dataset.
