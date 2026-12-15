# Can we build the AST from what the pipeline collects?

> **Status: research only.** No implementation decisions are committed here. This document answers
> one question with measured evidence, lays out the options, and ends with the choices that need to
> be made before an implementation plan can be written.
>
> **Update, November 2026.** Section 7 below proposes the merge base as the before version. Graph builds do
> not use it any more. S4 found that the stored file lists of 1,085 of 4,395 PRs hold files the PR never
> changed. S9 finds the base and head from the PR's own commits and reads the changed files from
> `git diff -M base head` (`ast_pipeline/source_provider.py`, `PRClone`, and decision D1 of
> [S9_BUILD_PLAN.md](../../studies/S9_BUILD_PLAN.md)).
>
> Design context: [EXTENDING_THE_GNN.md §5](../../design/EXTENDING_THE_GNN.md#5-idea-2--one-unified-graph).
> Everything measured below came from the live `prism_kafka_test` database and the local clones under
> `Seniors/Prism_Backup_Final/repos/`, on 2026-09-14.

---

## Contents

1. [The short answer](#1-the-short-answer)
2. [Is the premise right?](#2-is-the-premise-right)
3. [What the pipeline actually stores](#3-what-the-pipeline-actually-stores)
4. [Squash merge, and what it does and does not break](#4-squash-merge-and-what-it-does-and-does-not-break)
5. [Four defects found while checking](#5-four-defects-found-while-checking)
6. [The four gaps](#6-the-four-gaps)
7. [Where the before and after come from](#7-where-the-before-and-after-come-from)
8. [Choosing the parser](#8-choosing-the-parser)
9. [Marking the changed nodes](#9-marking-the-changed-nodes)
10. [Pruning](#10-pruning)
11. [Building the method and ast nodes](#11-building-the-method-and-ast-nodes)
12. [What the edit script gives you, and how a line gets back](#12-what-the-edit-script-gives-you-and-how-a-line-gets-back)
13. [Where the new work goes](#13-where-the-new-work-goes)
14. [What re-collection actually costs](#14-what-re-collection-actually-costs)
15. [Decisions taken, and what is still open](#15-decisions-taken-and-what-is-still-open)

---

## 1. The short answer

**No. The pipeline collects roughly a third of what a GumTree diff needs, and the third it does
collect has a bug in it.**

| Needed | Present today | |
|---|---|---|
| The list of changed files per PR | **yes** | `files[].filename`, `status`, `additions`, `deletions` |
| Which lines changed | **yes, 80% of rows** | `files[].patch`, a unified diff with three lines of context |
| A pointer to the file **after** the change | **yes, but wrong commit** | `files[].blob_url`, see [defect 1](#defect-1-the-blob_url-points-at-the-first-commit-not-the-last) |
| A pointer to the file **before** the change | **no** | no base sha is stored anywhere |
| File **content**, either side | **no** | only fetched transiently at graph build time, and only one side |
| Old path for renamed files | **no** | `previous_filename` is dropped, 1,419 renamed rows affected |
| A Java or Scala parser | **no** | no parsing dependency anywhere in the repo |
| A tree differencing implementation | **no** | `AST/fetching_ast_and_prune.py` exists in the seniors' history and is 0 lines in every commit |

The good news is that the expensive-sounding part is already paid for. **The pipeline already
requires a local git clone** for the SZZ step, and those clones exist on disk for eight projects. Git
can serve any file at any commit for free. The work is plumbing, not acquisition.

The bad news is that **the local clones do not contain the PR commits**, which the design document
currently assumes they do. That is [defect 2](#defect-2-the-design-doc-assumes-pydriller-can-see-pr-commits-it-cannot),
and [Section 4](#4-squash-merge-and-what-it-does-and-does-not-break) works out why: Kafka squash
merges almost everything, so the PR commits never become part of main's history. They are still on
GitHub under `refs/pull/N/head` and one fetch away.

---

## 2. Is the premise right?

You said, and I am quoting so we can be precise about what survives:

> this need the before and after PR snapshots of the repo IMO

**The core of that is right and it is the thing the current pipeline gets wrong.** You need two
versions of each changed file, not one. Today the graph builder fetches exactly one version, and
everything downstream inherits that limit.

Three refinements, in increasing order of how much they change the plan.

### 2.1 Not snapshots of the repo, just the changed files

A repo snapshot for Kafka is about 18,000 commits of history and a working tree of tens of thousands
of files. You need the files the PR touched, which is a median of **5 files** and a 90th percentile
of **79**. Two versions of those. Framing it as a repo snapshot makes the problem sound about a
thousand times larger than it is, and it would push you toward solutions like checking out two
worktrees per PR, which is far more expensive than asking git for two blobs.

### 2.2 Do not store the content, store what you derive from it

Content is a transient. Extrapolating from the measured file counts, Kafka alone has on the order of
**170,000 file rows**, of which about 88% are Java or Scala, so roughly **300,000 blobs** across both
sides. Storing those as text is gigabytes per project and buys nothing, because nothing downstream
reads raw source. What downstream reads is the pruned subtree, which is small.

So the shape is: fetch content, parse, diff, prune, **persist the pruned subtree and the method
measurements, discard the source**. If a re-parse is ever needed, git still has the content.

### 2.3 The definition of "before" is a real decision with a train and serve consequence

This is the part worth arguing about, because there are three defensible anchors and they are not
equivalent.

| Anchor | "Before" | "After" | Available when a PR opens? |
|---|---|---|---|
| **A. PR range** | `merge-base(main, head)` | PR head commit | **yes** |
| **B. Merge commit** | `merge_commit_sha^` | `merge_commit_sha` | no, it does not exist yet |
| **C. Commit range** | first commit's parent | last commit | yes, but see below |

**A is the only correct choice, and the reason is decisive.** The model runs on a pull request that
has just been opened. At that moment there is no merge commit. If we train on B, we train on a view
of the change that will never be available at inference, which is train and serve skew in its purest
form. It would also quietly leak the reviewer's influence into the training data, because what lands
on main is the change **after** review comments were addressed, and the whole point of the tool is to
predict before that happens.

C looks equivalent to A and is not. `first_commit^` is where the contributor branched, which for a
long-lived branch can be months of main-branch history behind the merge base. The diff would then
include everyone else's work. And 32 out of 800 sampled PRs have a commit list that is not ordered by
date, because rebases and cherry-picks rewrite author dates, so "first" and "last" by date are not
reliable either.

**So: base is the merge base, after is the PR head.** [EXTENDING_THE_GNN.md §3](../../design/EXTENDING_THE_GNN.md)
currently says "parent commit" and "merge commit" for the two sides. That table needs correcting.

### 2.4 The thing you did not ask, which may matter more

You framed this as a data availability question. There is a prior question hiding under it:
**do we need a full GumTree edit script at all?**

The design commits to a five-way edit action per node, which requires tree matching between two
trees. But if all we need is a binary "this node was touched", we already have the changed line
ranges in `patch`, and intersecting those with node line spans gives the answer from **one** parse of
**one** side. That halves the acquisition cost and removes an entire dependency.

What the second side buys, concretely, is in [Section 9](#9-marking-the-changed-nodes). It is not
nothing, but it is worth deciding on purpose rather than inheriting.

---

## 3. What the pipeline actually stores

Verified by reading one document out of `prism_kafka_test.PRs_With_Files_apache_kafka`, not by
reading the code that writes it.

```
PR document
  pr_number, url, title, author, state,
  createdAt, updatedAt, closedAt, mergedAt,
  merge_commit_sha, body, collected_at

  commits[]                       <- GraphQL, first 100, topological order
    sha, author_name, author_email, date,
    message, additions, deletions, total,
    files[]                       <- REST /commits/{sha}, per commit

  files[]                         <- aggregated across commits, one row per filename
    filename, status, additions, deletions, changes,
    patch, blob_url
```

### Coverage, measured

| | Value |
|---|---|
| PRs in `PRs_With_Files_apache_kafka` | 6,993 |
| of those, with **no files at all** | **2,594 (37%)** |
| with at least one file | 4,399 |
| file rows carrying a non-empty `patch` | **79.6%** (64,246 of 80,746) |
| files per PR | median **5**, mean 45.1, p90 **79**, max **1,456** |
| `.java` + `.scala` share of file rows | **88.3%** (43,163 Java, 16,590 Scala) |
| `status` distribution | modified 56,323, added 8,953, renamed 1,419, removed 941 |

Two numbers stand out. **37% of PRs have no file data**, which is a coverage problem that exists
independently of the AST work and will silently shrink the AST corpus. And **Scala is 28% of the JVM
files**, which is too large to wave away as a rounding error when choosing a parser.

### The local clones

`SZZAnalysis/szz_orchestrator.py` takes a `repo_path` and PyDriller traverses it, so a local clone is
already a hard prerequisite of step 3. Eight clones exist under `Seniors/Prism_Backup_Final/repos/`.
The Kafka one is 315 MB of `.git` with 18,019 commits reachable from HEAD.

That clone can serve any blob at any commit it contains, for free, with no rate limit. Which commits
it contains is the catch, and it is the next section.

---

## 4. Squash merge, and what it does and does not break

You asked whether the missing PR commits are a squash-merge effect, whether that also explains the
`blob_url` bug, and whether GitHub still gives us the commits afterwards. Measured answers: **yes,
no, and yes.**

### 4.1 Yes, squash merge is why the commits are not in the clone

**First, the part that does not depend on merge strategy at all.** A pull request is opened from a
fork, its commits live on that fork, and a normal `git clone` fetches only the project's own branches
and tags. So a pull request's code is never in our clone **while the pull request is open**, which is
exactly when we need to score it. No merge strategy changes that.

Squash merging explains the second half: why the commits are still missing after the pull request has
been merged, which is the state all our training data is in.

Kafka almost never uses a real merge commit. **Only 42 of the last 2,000 commits on `trunk` have more
than one parent.** Everything else is a squash or a rebase, which creates brand new commits on main
and leaves the originals unreachable from any branch.

**And this is not a Kafka quirk, though it is also not universal.** Counting commits with more than
one parent in the first 3,000 commits of each clone:

| Project | Multi-parent commits |
|---|---:|
| flink | 0 of 3,000 |
| hbase | 0 of 3,000 |
| kafka | 0 of 3,000 |
| spark | 0 of 3,000 |
| hadoop | 1 of 3,000 |
| hibernate-orm | 2 of 3,000 |
| camel | 10 of 3,000 |
| **wildfly** | **1,260 of 3,000, 42%** |

Seven of eight projects are effectively squash-or-rebase only. WildFly is the exception and would
keep its pull request commits reachable from main. **The conclusion to draw is not that everyone
squashes, but that merge strategy varies by two orders of magnitude across one corpus and is
therefore not something a pipeline can depend on.** The `refs/pull` fetch works for all of them,
merged or not.

The distinction shows up cleanly when you test both cases:

| Merge strategy | What lands on main | PR head reachable from main? | In the clone? |
|---|---|---|---|
| **True merge** | a 2-parent commit | **yes, it is the second parent** | **yes** |
| **Squash** | one new single-parent commit | no, a new object with a new sha | **no** |
| **Rebase** | new commits, rewritten shas | no | **no** |

Verified both ways. Taking a real 2-parent merge, its second parent is present and its history walks
normally:

```
merge=92529ac6...  second parent=b887eeb7...
$ git cat-file -t b887eeb7...
commit                                    # the PR head is right there
```

Taking eight squash-merged PRs that SZZ flagged as bug-introducing, the squash commit is present and
the PR head is gone, 8 times out of 8:

```
PR#11797  squash_commit=commit  pr_head=MISSING
PR#21457  squash_commit=commit  pr_head=MISSING
PR#10427  squash_commit=commit  pr_head=MISSING
...
```

So your reasoning was right. To be exact about the mechanism, there are two layers: a squash makes
the PR commits unreachable **from main**, and a default clone separately does not fetch
`refs/pull/*`. For a true merge the second layer does not bite, because the commits arrive as
ancestors of main anyway. For a squash, both bite.

### 4.2 No, it is not why the blob_url is wrong

This part of the hypothesis does not hold, and it is worth separating because the two problems have
different fixes.

The per-commit file rows are **correct**. Every `commits[i].files[].blob_url` points at its own
commit:

```
PR 2708, core/src/main/scala/kafka/utils/Json.scala
  commit[0]  sha=97c0a4d1fc   blob_url sha=97c0a4d1fc   match=True
  commit[4]  sha=5aa7f4b3af   blob_url sha=5aa7f4b3af   match=True
  commit[5]  sha=2f36f0bc2e   blob_url sha=2f36f0bc2e   match=True
  commit[6]  sha=ec7881ba72   blob_url sha=ec7881ba72   match=True
  commit[10] sha=019ab70750   blob_url sha=019ab70750   match=True

  PR-LEVEL blob_url sha = 97c0a4d1fc                    <- commit[0]
```

GitHub returned the right thing every time. The wrong value is introduced afterwards, by the
first-writer-wins aggregation in `prepare_prs_with_files.py`. It is a local code bug, it has nothing
to do with merge strategy, and **the correct data is already sitting in the same document** under
`commits[].files[]`. That last point matters: fixing defect 1 for already-collected PRs may not need
a re-fetch at all, just a re-aggregation pass.

### 4.3 Squash is not an uncovered scenario in the mapping

The seniors handled it. `Mapping/pr_commit_mapper.py` joins on both keys, with the reason in a
comment:

```python
# Check both: individual commits AND merge commit (for squash merges)
query = {"$or": [{"commits.sha": commit_sha}, {"merge_commit_sha": commit_sha}]}
```

And it earns its place. Sampling 600 of Kafka's 6,966 unique bug-introducing commits:

| How the SZZ commit matched a PR | Share |
|---|---|
| only via `merge_commit_sha` (squash or rebase) | **46.8%** |
| only via `commits.sha` (true merge) | 10.3% |
| via both | 12.3% |
| no PR matched at all | **30.5%** |

Without the `merge_commit_sha` arm, roughly **47% of the buggy label set would silently vanish**. So
this is a case where the inherited pipeline is right and we should not touch it.

The 30.5% that match nothing is a separate coverage question. Candidates are direct pushes to main,
PRs outside the collected window, and the 100-commit GraphQL page limit. Not investigated here.

### 4.4 Yes, GitHub still serves the commits after a squash

This was your last question and it is the one that makes the plan work. `refs/pull/N/head` is created
when the PR opens and **survives the merge regardless of strategy**. Checked against five
squash-merged PRs:

```
PR#11797 refs/pull/11797/head -> 4584555616f3563358b7e49cd8af1f5b33d38f7f
PR#21457 refs/pull/21457/head -> 6a0613cf404bfc707a764f3703563ba4b32583cf
PR#10427 refs/pull/10427/head -> 853361bdc10df26f93fd564ffffc041bf50a76e5
PR#14570 refs/pull/14570/head -> 52ae4d40ff42bea94315ac17ac4fc65610e1b215
PR#8187  refs/pull/8187/head  -> abbb2e38df0ff7c250e3b77588c7cc62b22bb4de
```

Every one of those resolves to exactly the `commits[-1].sha` already stored in MongoDB. So the head
commit we want is identified in our own data, and one `git fetch` of `refs/pull/*` makes it local.
Nothing is lost, it is simply not fetched yet.

### 4.6 Why the current graph builder never hits this

Worth answering directly, because the graph already has commit nodes and they work.

**Commit nodes carry no code.** `CommitNodeEncoder` emits exactly ten numeric features: additions,
deletions, total changes, commit position in the PR, time since the PR opened, and the five
file-status counts. Every one of those is already in the MongoDB document, put there by the GitHub
API at collection time. Nothing about a commit node needs a blob, a parse or a clone.

More broadly, **`HeterogeneousGraphBuilding/` never touches a local clone at all.** Grepping the whole
package for PyDriller, `Repository(`, GitPython or a git subprocess returns nothing. The single match
for "repository" is a string inside a GraphQL query. The clone is used by `SZZAnalysis/` and by
nothing else.

Where the graph builder does need file content, for the CodeBERT embedding on the `file` node, it
goes to `raw.githubusercontent.com` over HTTP. That path reaches PR commits fine, because GitHub
serves fork blobs through the base repository.

So the clone gap is **not a defect in the current implementation**. It is a constraint on a route the
current implementation never takes. That also reframes what the `refs/pull` fetch is for: it is not a
workaround for something broken, it is a cheaper substitute for an HTTP path that already exists and
already works. The reason to want it is the roughly 300,000 request estimate in
[option 2](#option-2-derive-the-base-fetch-both-sides-from-rawgithubusercontent), not correctness.

### 4.5 The consequence for the anchor decision

Squash merging also kills anchor B outright for the case we care most about. `merge_commit_sha` is
populated only for merged PRs:

| PR state | Count | `merge_commit_sha` is null |
|---|---|---|
| MERGED | 13,790 | 1 |
| CLOSED | 8,813 | **all of them** |
| OPEN | 505 | **all of them** |

**40% of Kafka's PRs have no merge commit at all**, and the OPEN ones are precisely the inference
case. A design that anchors "before" on the merge commit cannot run on an open pull request, which is
the only situation the product exists for. That is the same conclusion as
[§2.3](#23-the-definition-of-before-is-a-real-decision-with-a-train-and-serve-consequence), reached
from a second direction.

---

## 5. Four defects found while checking

These are all verified, not suspected. They are listed because each one changes the implementation.

### Defect 1: the blob_url points at the first commit, not the last

`prepare_prs_with_files.py` aggregates per-commit file lists into a PR-level list:

```python
if filename not in all_files_map:
    all_files_map[filename] = file.copy()      # first commit wins, keeps its blob_url
else:
    all_files_map[filename]['additions'] += ...  # later commits only add counts
```

So for a file touched by several commits, the PR-level `blob_url` is the file as it looked after the
**first** commit that touched it. Tested on six PRs where a file was touched more than once, and it
was the first commit every time:

```
PR#2708 core/src/main/scala/kafka/utils/Json.scala
        touched by commits [0, 4, 5, 6, 10] of 11, blob_url is commit 0
PR#2267 clients/src/main/java/.../...
        touched by commits [0, 2, 12] of 22, blob_url is commit 0
```

`build_hetero_graph_bottom_up.py` feeds that URL to `FileContentFetcher` and embeds the result with
CodeBERT. **So the file embeddings in every graph built so far describe an intermediate state of the
file, not the state the PR proposes.** For a 22-commit PR that is potentially a completely different
file.

This is a pre-existing bug in the inherited code, it affects the current binary model, and it has to
be fixed before AST work regardless of which acquisition option is chosen. Worth adding to
[KNOWN_ISSUES.md](../../../KNOWN_ISSUES.md).

**It is not caused by squash merging**, and the correct per-commit values are still present in the
same document, so the fix is probably a re-aggregation rather than a re-fetch. See
[§4.2](#42-no-it-is-not-why-the-blob_url-is-wrong).

### Defect 2: the design doc assumes PyDriller can see PR commits, it cannot

[EXTENDING_THE_GNN.md §3](../../design/EXTENDING_THE_GNN.md) says:

> Both versions of a file at a PR's boundary are available from the local clones you already have
> under `repos/` ... PyDriller's `ModifiedFile` exposes `source_code` and `source_code_before`
> directly.

That is **false for PR commits**. A default clone fetches `refs/heads/*` and `refs/tags/*`. Pull
request commits live on the contributor's fork and are reachable only through `refs/pull/N/head`,
which is not fetched. Tested directly:

```
$ git cat-file -t 440445e7...        # merge_commit_sha for PR 639
commit                                # present
$ git cat-file -t f3876cd9...        # commits[0].sha for PR 639
fatal: git cat-file: could not get object info
```

So PyDriller over the current clone can see the **merged** result and not the PR itself. The claim is
true for anchor B in [§2.3](#23-the-definition-of-before-is-a-real-decision-with-a-train-and-serve-consequence)
and false for anchor A, which is the one we want. Fixable in one command, see
[option 1](#option-1-fetch-refspull-into-the-existing-clones-recommended).

The mechanism is squash merging plus the default clone refspec, and it is worked through in
[§4.1](#41-yes-squash-merge-is-why-the-commits-are-not-in-the-clone). Note the claim happens to hold
for the 2% of Kafka PRs that landed as true merge commits, which is exactly the kind of partial truth
that would have made this fail confusingly in testing rather than immediately.

### Defect 3: renames lose the old path

`dual_api_fetcher.py` copies seven fields out of the GitHub response and `previous_filename` is not
one of them. Measured: **1,419 rows have `status == "renamed"` and zero of them carry a previous
path.**

For a rename, the before-side file lives at the old path. Without it we cannot pair the two versions,
so every renamed file either gets treated as a pure addition, which fabricates a large fake edit
script, or gets dropped. Both are wrong. The field is free to collect, it is already in the API
response being parsed.

### Defect 4: 37% of PRs have no file data

2,594 of 6,993 PRs in `PRs_With_Files_apache_kafka` have an empty or absent `files` array.

**Downgraded after checking the resume logic.** The guard that decides what to skip on a re-run is:

```python
prs_with_files_coll.find({'files': {'$exists': True, '$ne': []}}, {'pr_number': 1})
```

A PR with an empty `files` array does **not** match, so it is not counted as done and a re-run
retries it automatically. That points at an interrupted or rate-limited original run rather than a
logic defect, and the likely fix is to run the script again. It is still a 37% sample loss today, so
it has to be closed before the AST corpus is counted, but it is a completed-run problem rather than a
design problem.

---

## 6. The four gaps

Stripping out the defects, the genuinely missing capabilities are:

| # | Gap | Size of the work |
|---|---|---|
| **G1** | No base commit identified for any PR | small, one field or one git call |
| **G2** | No way to read file content at two commits | small if option 1, large if option 3 |
| **G3** | No parser for Java or Scala | medium, and a real dependency choice |
| **G4** | No tree differencing and no pruning | the actual research work |

G1 and G2 are collection concerns. G3 and G4 are graph-building concerns. They are separable, and
G1 plus G2 can be done and validated on their own before any parser exists, which is a useful
property for sequencing.

---

## 7. Where the before and after come from

Five options. Costs are for Kafka, extrapolated from measured per-PR file counts.

### Option 1: fetch refs/pull into the existing clones (recommended)

Git can fetch pull request head refs explicitly:

```bash
git fetch origin '+refs/pull/*/head:refs/remotes/origin/pr/*'
```

Kafka's origin advertises **23,457** such refs. After one fetch, every PR head commit is local and
everything else is free:

```bash
git merge-base origin/trunk <pr_head>      # the base
git show <base>:<path>                     # before
git show <pr_head>:<path>                  # after
```

| | |
|---|---|
| **Network** | one fetch per repo, then zero |
| **Rate limits** | none, git protocol |
| **Correctness** | exact, and it is anchor A |
| **Forks** | **never contacted.** The clone has one remote, `apache/kafka`. GitHub keeps fork objects in the base repository's store and exposes them as `refs/pull/N/head` there |
| **Disk** | **measured, about 30 KiB per pull request after repacking.** See below |
| **Mitigation** | fetch only the refs for PRs in the working set, rather than all of them |

#### Measured disk cost

200 pull request refs, sampled across the whole number range, were fetched into the Kafka clone and
then deleted, restoring the original object count exactly.

| | Pack size | Objects |
|---|---:|---:|
| before | 311.49 MiB | 562,441 |
| after fetching 200 refs | 339.09 MiB | 595,670 |
| **after `git gc`** | **317.45 MiB** | 582,629 |

The marginal cost after repacking is **5.96 MiB for 200 pull requests, roughly 30 KiB each**. A pull
request's head commit shares almost its entire tree with main, so delta compression leaves only the
changed blobs as genuinely new objects.

| Scope | Estimate |
|---|---:|
| the 4,399 Kafka PRs that have file data | about 130 MB |
| the 6,993 PRs in `PRs_With_Files` | about 210 MB |
| all 23,457 Kafka PR refs | about 700 MB |

**Repack after fetching.** Unpacked, the same 200 refs occupy 27.6 MiB, four and a half times the
repacked figure. A bulk fetch followed by `git gc` is the right sequence, and gc on this clone took
13 seconds.

This is almost certainly the right answer. The clone is already a prerequisite, the marginal cost is
one fetch, and it removes the GitHub API from the critical path entirely.

### Option 2: derive the base, fetch both sides from raw.githubusercontent

Keep the existing `FileContentFetcher`, add the base side. Needs the base sha, which GraphQL gives as
`baseRefOid` by adding one line to the existing PR query.

| | |
|---|---|
| **Network** | about **300,000** requests for Kafka alone, both sides, JVM files only |
| **Rate limits** | 5,000/hour/token, three tokens, so roughly **20 hours of wall clock for one project** |
| **Correctness** | anchor A if `baseRefOid` is used, though that is the branch tip at collection time rather than the true merge base |
| **Risk** | high. It is the slowest path, it is flaky, and it burns the token budget the rest of the pipeline needs |

Viable as a fallback for repos we have not cloned. Not a primary plan.

### Option 3: reverse-apply the stored patch

Fetch only the after side, then reconstruct before by reversing the unified diff in `patch`. Halves
option 2's cost.

**It does not work, for two reasons.** GitHub patches carry three lines of context, which is enough
to locate a hunk but not to reconstruct the parts of the file the diff never mentions, so you can
only reverse-apply if you have the complete after-file, which means you have paid for a fetch anyway
and saved only the second one. And **20% of file rows have no patch at all**, so a fifth of the
corpus fails outright.

Recorded because it looks clever on first reading and is not.

### Option 4: use the merge commit from the clone

Zero new infrastructure. `merge_commit_sha` is present in the clone, verified. `git show sha^:path`
and `git show sha:path` give both sides immediately.

**Rejected on train and serve skew**, per [§2.3](#23-the-definition-of-before-is-a-real-decision-with-a-train-and-serve-consequence).
Also note Kafka squash-merges: only 42 of the last 2,000 main-branch commits are merges, so
`merge_commit_sha` is usually a single-parent squash. That happens to make `sha^` a clean base, but
it does not rescue the skew argument.

Worth keeping as a **fallback for unmerged PRs** whose fork has since been deleted, where nothing
else can reach the content.

### Option 5: GitHub compare API

`/repos/{o}/{r}/compare/{base}...{head}` returns the merge base and the file list in one call, which
is elegant for G1. It still returns patches rather than content, so it does not solve G2.

Useful as a cheap way to get the true merge base if we stay on the API. One call per PR.

### Recommendation

**Option 1 as the primary, option 4 as the fallback, option 5 if we ever need the base without a
clone.** The decision to validate first is the fetch size in option 1, which is one measurement on
one repo.

---

## 8. Choosing the parser

There is no parser in the repo today. Requirements confirm it: neither `requirements.txt` nor
`requirements-graph.txt` mentions any parsing library.

| | Java | Scala | Error tolerant | Runtime | Notes |
|---|---|---|---|---|---|
| **tree-sitter** | yes | **yes, Scala 2 and 3** | **yes** | pure Python wheels | `tree-sitter-java`, `tree-sitter-scala`, both on PyPI with prebuilt wheels |
| **javalang** | yes | **no** | no | pure Python | would drop 28% of the corpus |
| **JavaParser / Spoon** | yes, best fidelity | no | no | JVM subprocess | full type resolution, needs the classpath to be useful |
| **srcML** | yes | no | partial | native binary | XML output, awkward to consume |

**tree-sitter is the clear choice.** The reasoning changed once Scala was measured across the whole
corpus rather than on Kafka alone, and the corrected version is below.

#### Scala across the corpus, measured

An earlier draft of this document said Scala was "28% of the corpus, too large to drop". **That
generalised from one project and was wrong.** Counting file touches across the last 4,000 commits of
every local clone:

| Repository | Java | Scala | Scala share of JVM |
|---|---:|---:|---:|
| camel | 19,191 | **0** | 0.0% |
| hadoop | 24,587 | **0** | 0.0% |
| hbase | 25,105 | **0** | 0.0% |
| hibernate-orm | 28,402 | **0** | 0.0% |
| wildfly | 7,692 | **0** | 0.0% |
| flink | 27,568 | 2,389 | 8.0% |
| **kafka** | 18,804 | 4,211 | **18.3%** |
| **spark** | 808 | 10,403 | **92.8%** |

**Five of eight repositories contain no Scala at all.** Not a small amount, zero. Only two have
meaningful quantities, and Kafka is one of them, which is why measuring Kafka alone gave a misleading
answer.

Now weight that by which projects actually have usable labels:

| Project | Buggy PRs | Scala share | Usable? |
|---|---:|---:|---|
| kafka | 4,053 | 18.3% | yes, the best |
| camel | 1,727 | **0%** | yes |
| hadoop | 228 | 0% | thin |
| flink | 52 | 8.0% | thin |
| wildfly | 35 | 0% | thin |
| hibernate | 0 | 0% | no |
| spark | n/a | 92.8% | **no**, `SZZ_SPARK` is empty and there is no `Features_apache_spark` |

The one Scala-dominant project is the one we cannot use. Scala therefore matters, in practice, for
**Kafka and nothing else**.

#### The recommendation: separate the parser choice from the language scope

These are two decisions and an earlier draft ran them together.

**Choose tree-sitter regardless.** Scala support then costs one extra package and one grammar handle,
so the door stays open for the price of nothing. `javalang` would close it permanently, and the cost
of being wrong about that is a re-implementation.

#### The Scala argument collapsed, so the choice was re-tested against the two things that matter

The original case for tree-sitter was "Scala is 28% of the corpus". That argument is gone. Rather
than keep asserting the conclusion, both parsers were installed and run on the design document's own
worked example. **Two results, and each is on its own sufficient.**

**1. Line spans. javalang cannot provide them, and we need them for every node.**

```
tree-sitter                              javalang
  if_statement     L3-5  b51-109           IfStatement          pos=(line=3, column=9)
  binary_expression L3-3  b55-75           BinaryOperation      pos=None
  method_invocation L3-3  b55-67           MethodInvocation     pos=(line=3, column=13)
  type_identifier   L2-2  b18-24           ReferenceType        pos=None
```

tree-sitter gives **start line, end line, start byte and end byte for every node**. javalang gives a
**start position only, no end**, and returns `pos=None` outright for several node kinds including
`BinaryOperation` and `ReferenceType`.

Line-level explanation needs `(start_line, end_line)` per node
([§12.4](#124-the-chain-from-mask-to-annotation)). javalang cannot supply `end_line` for any node,
and supplies nothing at all for some. **This alone decides it**, and it decides it for the Java-only
scope as much as for a bilingual one.

**2. Error tolerance, measured rather than assumed.** Given a Java file with an unbalanced
parenthesis:

```
tree-sitter :  has_error=True, 2 ERROR nodes, tree still returned,
               1 method_declaration still recovered
javalang    :  raises JavaSyntaxError, whole file lost, no partial tree
```

We parse arbitrary historical revisions, including mid-refactor states and code that never compiled.
One unparseable file degrading to `parse_ok = 0` is acceptable; one unparseable file aborting a
batch is not.

#### Node kind names differ across all three references, and this will bite

Verified by running both parsers on the same source:

| Construct | tree-sitter | javalang | Eclipse JDT, which Xu 2021 uses |
|---|---|---|---|
| method | `method_declaration` | `MethodDeclaration` | `MethodDeclaration` |
| if | `if_statement` | `IfStatement` | `IfStatement` |
| `a > b` | `binary_expression` | `BinaryOperation` | `InfixExpression` |
| name reference | `identifier` | `MemberReference` | `SimpleName` |
| statement | `expression_statement` | `StatementExpression` | `ExpressionStatement` |
| parameter | `formal_parameter` | `FormalParameter` | `SingleVariableDeclaration` |
| type | `type_identifier` | `ReferenceType` | `SimpleType` |
| file root | `program` | `CompilationUnit` | `CompilationUnit` |

Two consequences we have to handle rather than discover later.

**Xu's AST-path recipes need translating.** Paths such as
`MethodDeclaration-SingleVariableDeclaration-SimpleType-SimpleName` are Eclipse JDT class names.
Under tree-sitter the same path is
`method_declaration > formal_parameter > type_identifier`. The recipes are still usable, but as
patterns to re-derive rather than strings to copy.

**[EXTENDING_THE_GNN §5.2](../../design/EXTENDING_THE_GNN.md#the-ast-node)'s worked example is in javalang
names and needs relabelling.** It says its numbers were "produced by actually parsing the code with
`javalang`", and its node table lists `BinaryOperation`, `MemberReference`, `StatementExpression`
and `BlockStatement`. Under tree-sitter those become `binary_expression`, `identifier`,
`expression_statement` and `block`. The table also shows a line span for every node, including
`BinaryOperation` at line 14, which **javalang could not have produced**, since that node returns
`pos=None`. Those spans were illustrative rather than measured.

**Scope the implementation to Java first.** That gives 100% AST coverage on camel, hadoop, hbase,
hibernate and wildfly, and 92% on flink. For the stated goal of a tool for **Java** rather than a tool
for Apache, a Java parser evaluated on five pure-Java projects is a cleaner generalisability claim
than one tool half-covering two languages.

**One tension to be aware of, because it couples Q1 and Q4.** You chose Kafka as the first project on
data completeness, and Kafka is the project where Java-only leaves an 18% hole, concentrated in
`core/`. Missing non-randomly is worse than missing. Three ways out, in order of how much I would
recommend them:

1. **Java only, Kafka first, report the hole.** Files with no method or AST nodes fall back to the
   existing `file`-level representation, which is what the model has today, so nothing regresses.
   Report AST coverage as a dataset property.
2. **Java only, Camel first.** Camel has the second-largest buggy set at 1,727 and is 100% Java, so
   coverage is total and the generalisability story is cleaner. Costs whatever Kafka-specific
   groundwork already exists.
3. **Add Scala for Kafka.** Defensible, and the marginal cost is the node-kind vocabulary mapping
   rather than the parser. Only worth it if Kafka stays primary and the 18% turns out to matter.

Option 1 is the default I would proceed on unless you say otherwise, since it keeps Q4 intact and
costs nothing to reverse.

Error tolerance matters more than it sounds. We are parsing arbitrary historical revisions, some of
which will not compile. tree-sitter returns a tree with error nodes rather than raising, which means
one bad file degrades instead of killing the batch.

The cost of tree-sitter is that its node kinds are grammar-specific, so `method_declaration` in the
Java grammar and `function_definition` in the Scala grammar mean the same thing and are different
strings. We need a small mapping layer to a shared vocabulary of node kinds, which is also what feeds
the `type_embedding` in the design. That mapping is a piece of work worth naming now, because it is
easy to underestimate.

**Separately:** `lizard` is needed for `cyclomatic_before` and `cyclomatic_after` on the `method`
node. It supports Java and Scala and runs on source text, so it fits the same two-sided fetch.

---

## 9. Marking the changed nodes

Two approaches, and this is the decision I flagged in [§2.4](#24-the-thing-you-did-not-ask-which-may-matter-more).

### 9a. Line range intersection, one side

Take the `+` line ranges from `patch`, parse the after-side file, mark every AST node whose line span
intersects a changed range.

| | |
|---|---|
| Parses needed | **one per file** |
| Content needed | **after side only** |
| Determinism | total |
| Dependencies | none beyond the parser |
| Gives you | a binary changed flag |
| Cannot give you | insert vs update vs move, and anything about deleted code |

### 9b. Tree differencing, two sides

Parse both sides, match the trees, read the edit script.

| | |
|---|---|
| Parses needed | **two per file** |
| Content needed | both sides |
| Determinism | GumTree's matching is deterministic given the same inputs |
| Dependencies | a differ, see below |
| Gives you | the five-way edit action the design specifies |
| Also gives you | before-side measurements, which the `method` node needs anyway |

### What the second side is actually worth

Three things, and only the third is decisive.

1. **Move detection.** A method moved between classes is one move in GumTree and a large
   delete plus insert under line intersection. Refactors are a known source of SZZ label noise, and
   being able to see "this is a move" is exactly the signal that would let the model discount them.
2. **Update versus insert.** Changing a condition inside an existing `if` reads as an update to one
   node, rather than as a changed span covering the whole statement.
3. **The `method` node needs the before side regardless.** `cyclomatic_before`, `nloc_before` and
   every `_delta` field in [the design's method node table](../../design/EXTENDING_THE_GNN.md#the-method-node)
   are computed from the before-side file. So **we are fetching both sides whether or not we run a
   tree diff.**

Point 3 collapses the cost argument. If both sides are already in hand, 8a saves one parse per file
and nothing else. That is a weak reason to give up the edit action.

**So the recommendation is 9b**, but the sequencing should be 9a first: line intersection is a
half-day of work, it produces a usable pruned subtree immediately, and it is the natural baseline to
measure the edit action against in an ablation. Building 9a is not throwaway work, it is experiment
arm one.

### Differ options

| | What it is | Verdict |
|---|---|---|
| **Official GumTree** | the reference implementation, JVM, CLI with a JSON edit script | highest fidelity, adds a JVM to the pipeline, and **Scala is not among its supported languages** |
| **`code-diff`** (`cedricrupb/code_diff`) | Python reimplementation of GumTree on top of tree-sitter | same parser we already want, but its own README warns the edit script "might significantly differ" from GumTree's |
| **Implement the matching ourselves** | GumTree's top-down plus bottom-up phases are a few hundred lines | full control, deterministic, matches our own node vocabulary, and it is defensible in a thesis because we can describe exactly what it does |

The Scala gap rules out official GumTree as a universal solution, which is awkward, because it is the
one everybody cites. A realistic answer is to implement the matching ourselves over tree-sitter trees
and **validate it against official GumTree on the Java subset**, where both can run. That gives a
citable correctness argument for the 72% of files where a reference exists, and a consistent
implementation across both languages. This is a research contribution in its own right and should be
written up as one.

---

## 10. Pruning

The design already settles this and I am not reopening it, only checking it is implementable.

[EXTENDING_THE_GNN.md §5.4](../../design/EXTENDING_THE_GNN.md#541-pruning-is-deterministic) specifies
**ancestors and descendants of changed nodes**, deliberately rejecting the reference study's Louvain
community detection because Louvain is stochastic and would make the same PR produce different graphs
across runs, which would contaminate the explanation stability experiments.

That is implementable directly from a tree-sitter tree with no extra machinery:

```
retain = {}
for each changed node n:
    retain |= ancestors(n)      # up to the enclosing method declaration
    retain |= descendants(n)    # the whole subtree under it
```

Two things to settle during implementation rather than now.

**Where the ancestor walk stops.** The design says the enclosing method. A change in a field
declaration or an import has no enclosing method, and Scala has top-level `object` members that are
not methods in the Java sense. Some fraction of changes will have no method ancestor and the rule
needs a defined answer for them.

**No cap.** [§5.4.2](../../design/EXTENDING_THE_GNN.md#542-does-it-need-bounding-at-all) is explicit that size
bounds were invented and removed, and that the plan is to measure the distribution first. The
measurement is cheap, it needs parsing and pruning only, no training, and it should be the first
number this work produces. The p90 of 79 files per PR and the max of 1,456 say the tail will be
dramatic.

---

## 11. Building the method and ast nodes

The target shape, from [§5.2](../../design/EXTENDING_THE_GNN.md#52-the-two-new-node-types):

| Node type | One per | Carries |
|---|---|---|
| `method` | changed method | readable measurements, because these end up in the reviewer's report |
| `ast` | node of the pruned subtree | kind, edit action, line span |

| Edge | From | To |
|---|---|---|
| `child_of` | `ast` | `ast` |
| `in_method` | `ast` | `method` |
| `part_of` | `method` | `file` |

Three implementation notes that matter and are not obvious from the design.

**The `file` node index already exists and is reusable.** `build_hetero_graph_bottom_up.py` builds
`file_path_to_idx` from `curr_files`. `part_of` edges attach to that same index space, so method
nodes slot into the existing builder rather than needing a parallel path.

**`_dict_to_hetero_data` will drop the new bookkeeping.** `data_utils.py` copies only `x` and
`edge_index` per node type, which already loses `filenames`, `pr_numbers` and `identifiers`. Line
spans on `ast` nodes will be lost the same way, and line spans are the entire basis of line level
explanation. This is the roughly three line fix already recorded as blocking in the migration plan.
It has to land before or with this work, not after.

**Empty node types need a defined representation.** A PR that touches only `.json` and `.md` has zero
method and zero ast nodes. The per-type readout has to produce something for an empty type, and the
design's answer is presence flags. Worth confirming that the readout change lands before the node
types do, otherwise every non-JVM PR crashes.

---

## 12. What the edit script gives you, and how a line gets back

Two questions here. What is actually on an `ast` node once we run a full tree diff rather than a
changed flag, and how does a mask weight on that node become a line a reviewer can click.

### 12.1 The feature vector

From [EXTENDING_THE_GNN.md §5.2](../../design/EXTENDING_THE_GNN.md#52-the-two-new-node-types), and it is
deliberately small:

```
[ type_embedding(type_id) : 32 ]     learned, one vector per syntax kind, shared across occurrences
++ [ edit_action one-hot : 5 ]        inserted / deleted / updated / moved / unchanged
++ [ depth, n_children, sibling_index, subtree_size, is_leaf ]
```

About 42 dimensions, plus an optional 32-dim embedding of the identifier text on leaves that carry a
name or literal. The information is meant to live in the structure and the edges, not in wide
vectors.

**The kind is a categorical feature, not a node type.** Java has on the order of 88 syntax kinds.
Making each one a PyG node type would mean 88 input projections and a combinatorial explosion of
relations. Instead `type_id` indexes an `nn.Embedding`, so the model learns one representation of
what an if-statement means and reuses it everywhere.

### 12.2 What the five-way action buys over a changed flag

| Action | Reachable from line ranges alone? | What it tells a reviewer |
|---|---|---|
| `inserted` | yes | new code |
| `unchanged` | yes, by absence | retained context from pruning |
| **`deleted`** | **no** | code removed. Invisible to after-side line ranges entirely |
| **`updated`** | **no** | one node whose value changed, a renamed identifier or a changed literal, instead of a delete plus an insert |
| **`moved`** | **no** | relocated rather than rewritten |

**`moved` is the one that earns the tree diff.** Refactoring is the dominant SZZ label-noise source,
recorded as issue 2 in [KNOWN_ISSUES.md](../../../KNOWN_ISSUES.md), and a mass move that happens to be
the last toucher of a line gets attributed as bug-introducing. A model that can see "this was moved,
not written" has the feature it needs to discount that. A binary flag cannot express it at all, and
under line ranges a moved block reads as a large delete plus a large insert, which is the maximally
wrong signal.

Tree matching also produces the **node correspondence** between the two trees, not just the action
list. That is what lets a `method` node carry `cyclomatic_before` and `cyclomatic_after` for the same
method even when it was renamed or moved between classes.

### 12.3 One span is not enough

The design currently gives each `ast` node a single `start_line` and `end_line`. **With a five-way
action that is under-specified**, because the two trees have different line-number spaces:

| Action | In the before tree | In the after tree |
|---|---|---|
| `inserted` | no | yes |
| `deleted` | **yes** | **no** |
| `updated` | yes | yes |
| `moved` | yes, at the source | yes, at the destination |
| `unchanged` | yes | yes |

A deleted node has no after-side line at all. A moved node has two different ones, and the pair is
the interesting part. So the stored form has to be:

```
before_span : { path, start_line, end_line }  or null
after_span  : { path, start_line, end_line }  or null
```

with the invariant that at least one is non-null. This is a correction to
[§5.2](../../design/EXTENDING_THE_GNN.md#line-spans-are-stored-not-learned), which assumes one span.

Both stay **bookkeeping, never features**. A raw line number as a model input would let it learn
position artefacts.

### 12.4 The chain from mask to annotation

```
1.  mask weight lands on ast node i
2.  tightest-node descent            rho rule, EXPLAINABILITY.md selection Rule 2
3.  read after_span[i]               -> path, start_line, end_line
4.  dedupe by containment, cap at max_locations = 3
5.  SARIF result.locations[].physicalLocation
        artifactLocation.uri     = path
        region.startLine/endLine = span
6.  GitHub renders an inline annotation on the PR diff
```

Line numbers are **head-side absolute**, which is consistent with anchor A: the after tree is parsed
from the PR head commit, so its spans are line numbers in the head file, and that is exactly what
SARIF and the GitHub diff expect.

Three things can break this chain.

**(a) The loader drops the spans, and this is blocking.** `data_utils.py::_dict_to_hetero_data`
copies only `x` and `edge_index` per node type. Spans are correctly not features, so they live in a
parallel array that the loader discards, along with `filenames`, `pr_numbers` and `identifiers`
today. **Without this fix the whole chain is dead and line-level explanation is impossible.** It is
about three lines. Q3 is the reason it has to land before or with this work, not after.

**(b) Deleted nodes have nowhere to point.** GitHub annotates the head-side file, and a deleted node
only exists on the base side. Two options: anchor it at the nearest surviving after-side ancestor and
word it as "code removed near here", or keep deleted nodes out of `locations[]` entirely and surface
them in the finding's prose and measurements instead, where `nloc` going down already says it. **The
second is more honest**, because the first invents a location the evidence does not support, and
inventing locations is the exact failure the language rules exist to prevent.

**(c) Annotations only render on lines inside the diff.** An `unchanged` ancestor such as the
enclosing `MethodDeclaration` can span lines the PR never touched, and GitHub will not show an
annotation there on a PR check. This is precisely why the tightest-node rule exists: descend to the
node that actually changed. Worth an assertion in the emitter that every emitted span intersects a
diff hunk, falling back to a method-level finding with no location when it does not.

---

## 13. Where the new work goes

Sketch only, to show the work is separable.

```
collection side (G1, G2)
  DataCollection/PRCollection/github_pr_collector.py
      + baseRefOid, headRefOid in the GraphQL query
  HeterogeneousGraphBuilding/dual_api_fetcher.py
      + previous_filename in the copied field list
      + fix the first-commit-wins aggregation        <- defect 1
  new: tools/fetch_pr_refs.py
      one refs/pull fetch per repo, idempotent

graph side (G3, G4)
  new: HeterogeneousGraphBuilding/ast/
      source_provider.py   git show, with an API fallback
      parse.py             tree-sitter, Java and Scala, shared kind vocabulary
      diff.py              changed-node marking, 8a then 8b
      prune.py             ancestors and descendants
      nodes.py             method and ast node construction
  HeterogeneousGraphBuilding/graph_building/build_hetero_graph_bottom_up.py
      + the two new node types and three edge types
```

The collection side can be built and validated with no parser present. The graph side can be
developed against a handful of PRs whose refs have been fetched by hand. Neither blocks the other.

---

## 14. What re-collection actually costs

Short answer: **no, collection from the beginning is not needed.**

**None of the six pipeline steps change.** `run_pipeline.py` runs Jira issue collection, GitHub PR
collection, SZZ, PR-commit mapping, feature extraction and the ML filter. Not one of them writes a
field we need to add. The changes are all in `prepare_prs_with_files.py` and `dual_api_fetcher.py`,
which are **graph-side prep and are not part of the six steps**.

| Change needed | What it costs |
|---|---|
| base commit sha | **nothing.** Use `git merge-base` after the `refs/pull` fetch. No collection change at all, and no `baseRefOid` field either |
| [defect 24](#defect-1-the-blob_url-points-at-the-first-commit-not-the-last), the `blob_url` | **no network.** The per-commit rows are already correct, so this is a re-aggregation over documents we hold |
| [defect 26](#defect-3-renames-lose-the-old-path), `previous_filename` | a re-fetch of the file data. This is the API-heavy step, but it is resumable per PR |
| [defect 25](#defect-4-37-of-prs-have-no-file-data), the 37% | re-running the same script, which retries them automatically |

So the sequence is: copy `prism_*` to `prrisk_*`, then re-run one graph-side script. Everything
upstream carries over untouched.

On the namespace, the migrated tree is already pointed at it. `db_name.json` maps every project to
`prrisk_{project}`, so switching is configuration rather than code:

```json
{ "apache/kafka": "prrisk_kafka", "apache/camel": "prrisk_camel", ... }
```

**The one thing that is genuinely expensive** is the `previous_filename` re-fetch, because it means
re-running the file fetch for PRs that already have data. Two ways to soften it, worth deciding at
planning time rather than now:

- Re-fetch **only PRs that contain a renamed file**, which is a small subset. `status == "renamed"`
  is already stored, so the set is queryable without touching the network.
- Or accept renames as a known gap for the first iteration, treat renamed files as additions, and
  record the resulting bias. 1,419 rows out of roughly 67,600 is about 2%.

---

## 15. Decisions taken, and what is still open

Answered 2026-09-16. Recorded here so the reasoning behind each is on the record, not just the
outcome.

| | Question | Decision |
|---|---|---|
| **Q1** | Scala in or out? | **tree-sitter as the parser, Java-only as the scope.** See below |
| **Q2** | Which anchor for "before"? | **`merge-base(main, pr_head)` to the PR head.** [§2.3](#23-the-definition-of-before-is-a-real-decision-with-a-train-and-serve-consequence) and [§4.5](#45-the-consequence-for-the-anchor-decision) |
| **Q3** | Edit action or changed flag? | **Full five-way edit action**, built after a line-range baseline. [§12](#12-what-the-edit-script-gives-you-and-how-a-line-gets-back) |
| **Q4** | Which project first? | **Kafka** |
| **Q5** | Re-run collection? | **No.** One graph-side script, not the six pipeline steps. [§14](#14-what-re-collection-actually-costs) |
| **Q6** | Chase the 37%? | Folded into Q5. A re-run retries them automatically |

**On Q1**, the decision splits in two because the measurement showed the question was really two
questions. Choose tree-sitter now, because Scala then costs one package rather than a rewrite, and
because error tolerance matters when parsing arbitrary historical revisions. Scope to Java now,
because five of eight repositories contain no Scala at all and the one Scala-dominant project has no
usable labels. Full numbers in [§8](#8-choosing-the-parser).

**On Q2**, note that the design document said "parent commit" and "merge commit". Both were wrong and
[EXTENDING_THE_GNN.md](../../design/EXTENDING_THE_GNN.md) has been corrected in place with the evidence.

**On Q3**, the sequencing is the part worth keeping: build the line-range version first. It is not
throwaway work, it is the ablation baseline that says whether the edit action earned its cost.

### Still open

Three things that did not need answering to start, but will need answering before they are hit.

1. **Kafka plus Java-only leaves an 18% hole**, concentrated in `core/`. The default is to report it
   as a dataset property and let those files fall back to the existing `file`-level representation,
   so nothing regresses. Revisit if AST coverage turns out to correlate with the label.
2. **Where the ancestor walk stops** for changes with no enclosing method, such as field declarations,
   imports, and Scala top-level `object` members. Needs a defined answer, not a default.
3. **How renames are handled in the first iteration.** Re-fetch only the PRs containing a renamed
   file, or accept about 2% bias and record it. [§14](#14-what-re-collection-actually-costs).

---

## What I would do next

Now that Q1 to Q6 are settled, the remaining unknowns are all measurements rather than decisions.

1. ~~Measure the `refs/pull` fetch size on Kafka.~~ **Done 2026-09-21.** About 30 KiB per pull
   request after repacking, so roughly 210 MB for our working set and 700 MB for every ref.
   [Option 1](#option-1-fetch-refspull-into-the-existing-clones-recommended) is affordable and is
   confirmed as the plan.
2. **Fetch refs for 20 Kafka PRs**, pull both sides of every changed Java file from git, and confirm
   the merge base gives a clean diff. This is the proof that the acquisition plan works end to end.
3. **Parse those files with tree-sitter and report the node count distribution.** This is the number
   [§5.4.3](../../design/EXTENDING_THE_GNN.md#543-what-we-do-instead) says must exist before any size bound is
   considered, and it is also the first evidence of whether the tail is as bad as the 1,456-file
   maximum suggests.
4. **Re-run `prepare_prs_with_files.py` on the 2,594 empty PRs** to confirm the diagnosis in
   [defect 4](#defect-4-37-of-prs-have-no-file-data). Cheap, and it either closes the issue or turns
   it into a real one.

Steps 1 and 4 are independent of everything else and could run first. That slice is small enough to
be worth doing before an implementation plan is written, because its numbers are inputs to the plan.
