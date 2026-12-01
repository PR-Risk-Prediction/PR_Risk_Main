# S10 damaged-line check

Database `prrisk_kafka`. Clone `C:\Users\theek\Downloads\Projects\FYP\PR_Risk_Main\repos\kafka_repo`. 10,769 SZZ links for 4,399 selected PRs.

The cached S3 artifact and this database agree on 6,859 damaged files in the real PR change. There are 4 S3-only and 59 database-only files; the line rows use the named database and preserve this difference rather than hiding it.

47,996 evidence rows, 47,395 unique PR-head lines, 2,296 PRs with at least one mapped line.

| Link outcome | Links |
|---|---:|
| mapped | 10,218 |
| not_real_change | 551 |

Line numbers are one-based in the frozen PR head. Every row keeps the introducing commit, fixing commit, issue, origin line and fix-parent line.

Blank and comment-only deleted lines are excluded by the same filter as the native PyDriller SZZ run.
