# Feature expansion and AST extraction: status report

This note describes the work done to extend the heterogeneous PR graph with code structure. It
covers what the existing feature set contained, the defects found in it, how the AST extraction was
built and tested, what the first full run over Apache Kafka produced, and what those results mean
for training the model on them.

**Update, November 2026.** The method and AST nodes are now in the graph (version 6), built from each PR's
real change with the fixed pipeline. Where this note and
[S9_BUILD_PLAN.md](../studies/S9_BUILD_PLAN.md) differ, the plan is what the code does.

## Concepts in plain language

- A **node feature** is a number attached to one item in the graph, such as a pull request, a
  commit, a file or an author. The model only sees numbers that reach a node.
- An **AST**, or abstract syntax tree, is the structure a compiler sees: a method contains a block,
  the block contains an `if`, the `if` contains a condition. It is what a plain text diff cannot see.
- A **tree diff** compares two ASTs and works out which node in the old version became which node in
  the new version. A text diff only compares lines.
- The **merge base** is the commit where a pull request branched away from the main branch. It is the
  "before" picture of the code the pull request changes.
- **Pruning** means keeping only the changed part of a syntax tree plus enough surrounding structure
  to make it readable, instead of the whole file.

## Part 1: what the existing feature set contains

An audit compared the published feature table in the previous team's report against the code that
produces the features and against the data actually stored in MongoDB.

| Measure | Count | Meaning |
|---|---:|---|
| Fields stored per pull request | 134 | What `Features_*` actually holds |
| Features listed in the report's table | 114 | What the table documents |
| Features marked as used in the graph | 17 | The blue-coloured entries in that table |
| Numeric features that actually reach the model | **41** | 13 on the PR node, 8 author, 10 commit, 10 file |
| Of those, computed from code structure | **0** | The finest detail available is file-level line counts |

Three gaps follow from this table.

**The report's table and its own text disagree.** The text describes four feature categories
including linked-issue features. The table lists five categories and omits linked-issue entirely.
That omission is 38 stored fields, about 28% of the dataset.

**The colour coding understates what is used.** Blue marks 17 features, but 41 reach the model. The
whole Commit Level and File Level rows are unmarked even though both are, by their own category
names, node features. Four more PR node features sit in an unmarked row. Reproducing the work from
the table alone would produce a materially smaller model.

**Nothing in the pipeline describes code.** Every one of the 134 fields is a property of a pull
request, an author, a commit or a whole file. There is no complexity measure, no nesting, no method
boundary and no syntax anywhere. This is the gap the AST work fills.

## Part 2: defects found and fixed

Four defects were found by measuring against the live database rather than by reading code. All four
are now fixed, and each entry is retained in the project issue log with the date and the change.

| Defect | Scale | Effect | Fix |
|---|---|---|---|
| The PR-level file list kept the **first** commit's version of each file | 26.3% of file rows | Every file embedding described an intermediate state of the file, not what the pull request proposes. On a 22-commit pull request this can be a different file | Aggregation now takes the last commit that touched each file, keeps the running totals, and nets the status across the pull request |
| `previous_filename` was dropped for renamed files | 1,419 rows | The before-version of a renamed file cannot be located, so a rename reads as a large addition | The field is now collected |
| `is_deleted` on the file node never fired | 1,846 rows | GitHub reports `removed`; the code tested for `deleted`. The flag was always zero, and removed files carried an invalid all-zero encoding | Both spellings are now accepted |
| `pr_auc` was computed by integrating the wrong variable | Every training run | The per-epoch validation figure was meaningless. Swapping the arguments does not fix it either, because the curve is returned in decreasing order | Replaced with the standard average precision function, which the test-set path already used |

The first and third of these change feature values, so results produced before and after are not
directly comparable. Both baselines will therefore be run in both configurations.

## Part 3: how the design options were decided

Four choices were settled by testing rather than by preference.

### Which parser

Two candidates were installed and run on the same source file.

| | tree-sitter | javalang |
|---|---|---|
| Line span per node | start **and** end, plus byte offsets | start only, and nothing at all for several node kinds |
| A file that does not parse | returns a partial tree; the method was still recovered | raises an error; the whole file is lost |
| Languages | Java and Scala | Java only |

The span column decided it. Reporting a finding at line level needs an end line for every node, and
javalang cannot supply one. Error tolerance matters because the corpus contains fifteen years of
historical revisions, some of which never compiled.

### Which language scope

Kafka contains both Java and Scala, which initially suggested that Scala support was required.
Measuring all eight project clones showed the opposite.

| Project | Java files touched | Scala files touched | Scala share |
|---|---:|---:|---:|
| camel, hadoop, hbase, hibernate, wildfly | 19,191 to 28,402 each | **0** | 0% |
| flink | 27,568 | 2,389 | 8% |
| kafka | 18,804 | 4,211 | 18% |
| spark | 808 | 10,403 | 93% |

Five of eight projects contain no Scala at all. The one Scala-dominant project, Spark, has no usable
defect labels. Scala therefore matters for Kafka and almost nowhere else. The parser choice and the
language scope were separated: tree-sitter is used because it keeps Scala available for one extra
package, while the implementation targets Java only.

### Which two commits to compare

Three anchors were possible. The merge commit was rejected on measurement: it does not exist when a
pull request is opened, which is when the model has to run, and **40% of Kafka pull requests have no
merge commit at all** because the field is empty for every open and every closed-unmerged request.
Training on it would also include changes made in response to review, which is the thing the tool is
meant to predict ahead of. The chosen anchor is the merge base to the pull request head.

A related finding: pull request commits are not present in a normal clone, because a pull request is
opened from a fork. After merging, whether they appear depends on the merge strategy, and that
varies by two orders of magnitude across the corpus, from 0 of 3,000 commits in four projects to
1,260 of 3,000 in WildFly. Merge strategy is therefore not something the pipeline can rely on.
GitHub retains every pull request head separately, and one fetch per project makes them local at a
measured cost of about 30 KB per pull request.

### What to keep from a newly added file

A modified file yields about 28 retained nodes: the change plus context. A newly added file has no
before version, so every node counts as inserted and the entire tree is retained, about 880 nodes.

| Category | Files | AST nodes | Share |
|---|---:|---:|---:|
| added | 312 | 274,678 | **91.2%** |
| removed | 3 | 2,759 | 0.9% |
| modified | 841 | 23,592 | 7.8% |

27% of files were producing 91% of the nodes. Those nodes carry little information: an AST node earns
its place by showing change relative to what was there, and a new file has nothing to be relative to.
The fact that the file is new is already recorded elsewhere in the graph.

Added files therefore emit method nodes but no AST nodes, which removes 91% of the node volume while
keeping every readable measurement, since a new method still gets its complexity, size, nesting depth
and parameter count. The behaviour is controlled by a single flag so it can be reversed if the AST
channel underperforms.

### How the changed region is selected

The reference study prunes using a community-detection algorithm, which is random. The same pull
request would then produce different graphs on different runs, and any later experiment on
explanation stability would be measuring that randomness rather than the thing under test. A fixed
rule is used instead: keep the changed nodes, their ancestors up to the enclosing method, and their
descendants.

## Part 4: results of the first full extraction run

The extraction was run over every Apache Kafka pull request that has file data.

| | |
|---|---|
| Pull requests processed | 4,399 |
| With at least one Java file | 3,329 (75.7%) |
| File versions parsed | **147,817** |
| **Parse failures** | **0 (0.000%)** |
| Run time | 188.7 minutes |
| AST nodes produced | 5,060,644 |
| Method nodes produced | 272,145 |

Zero parse failures across 147,817 real file versions, covering fifteen years of history, indicates
the parsing stage is not a source of loss.

### Size distribution

| | median | 90th | 99th | max |
|---|---:|---:|---:|---:|
| AST nodes per pull request | 468 | 4,045 | 13,751 | 97,769 |
| AST nodes per method | 23 | 136 | 462 | 9,189 |
| Method nodes per pull request | 18 | 210 | 1,009 | 2,639 |

The distribution is heavily skewed but the extreme is rare: only **11 pull requests out of 3,329
exceed 20,000 nodes**, and exactly one exceeds 50,000. The largest 10% of pull requests hold 54.7% of
all nodes.

This has a practical consequence. Grouping pull requests for training by a fixed count would let one
outlier dominate a group. Grouping by a total node budget instead keeps every group bounded, and the
measurement shows that almost nothing is excluded by doing so. Node count also does not follow file
count: one pull request produced 43,377 nodes from 7 Java files, while another produced 24,149 from
619 files, so limiting files per pull request would miss the real driver.

### What the tree diff adds over a text diff

| Action | Count | Share |
|---|---:|---:|
| inserted | 2,094,622 | 41.4% |
| unchanged | 1,662,651 | 32.9% |
| deleted | 1,145,101 | 22.6% |
| **moved** | **82,316** | **1.6%** |
| updated | 75,954 | 1.5% |

The moved and updated categories are the ones a text diff cannot express. A relocated block appears
to a text diff as a large deletion plus a large insertion, which is the most misleading possible
reading for refactoring changes, and refactoring is the main known source of noise in the defect
labels. 82,316 detected moves is 82,316 opportunities to avoid mistaking a refactor for a rewrite.

## Part 5: what the measurements mean for the model

The extraction works. The next question is whether what it produces can actually be learned from,
and the same measurements answer that. Three findings here matter more than anything in Part 4.

### How much the graph grows

Counted per graph, against the four node types that exist today.

| | median | p90 | p99 | max | total |
|---|---:|---:|---:|---:|---:|
| nodes, 4 node types | 14 | 278 | 840 | 1,766 | 250,749 |
| nodes, with method and ast | 542 | 4,224 | 14,120 | 98,965 | 5,332,789 |
| directed edges, 4 node types | 34 | 588 | 1,782 | 3,648 | 535,644 |
| directed edges, new | 2,046 | 16,526 | 55,742 | 393,468 | 20,786,866 |

That is **22 times the nodes and 40 times the edges**. The median graph grows by a factor of 33.

### Estimated training cost

Calculated from those counts at the current hidden width of 128 and two message-passing layers.
This is an estimate from node and edge counts, not a timed run.

| | 4 node types | 6 node types | factor |
|---|---:|---:|---:|
| nodes per epoch | 250,749 | 5,583,538 | 22.3x |
| edges per epoch | 535,644 | 21,322,510 | 39.8x |
| multiply-accumulates per epoch | 8.35 G | 188.42 G | **22.6x** |
| activation memory, batch of 16, mean graph | about 1.2 MB | about 27.8 MB | 23x |
| worst single graph | | about 102 MB | |

A one-minute epoch becomes roughly 23 minutes. Across eight comparison arms and five seeds that is
the difference between an afternoon and about two weeks of shared GPU time.

Most of that cost is avoidable. The dominant term is the per-node transform, which scales with the
square of the hidden width. An ast node carries 11 features and is being widened to 128, so a
16,384-operation transform runs five million times to carry eleven numbers. Giving the ast node type
its own narrower width and widening only where it joins the method node cuts the dominant term by
roughly 16 times, which brings 22.6x down to about 3x.

### The size confound

Buggy pull requests are bigger than clean ones. This was already true before any of this work, and
the ast node count mostly restates it.

| Signal | buggy median | clean median | ratio |
|---|---:|---:|---:|
| files touched | 11 | 4 | 2.75x |
| commits | 4 | 2 | 2.00x |
| churn, lines added plus deleted | 509 | 116 | **4.39x** |
| **ast nodes** | 895 | 309 | **2.90x** |
| ast nodes **per file** | 82 | 74 | **1.11x** |
| ast nodes **per unit of churn** | 3 | 3 | **0.78x** |

76.1% of all ast nodes belong to buggy pull requests, which looks like a strong signal until it is
normalised. Once divided by file count or by churn the difference disappears. The raw 2.90x is a
size effect that the existing graph already carries, more strongly, through churn.

**The volume of AST data is therefore not new information.** Whatever the AST channel earns has to
come from which kinds of node changed and how they are arranged, never from how many there are. Any
comparison that shows a gain must be checked against a baseline that already contains churn and file
count, or the gain cannot be told apart from a size artefact.

### Signal dilution, and why the readout answers it

This is a property of the model as it stands today, not of the extracted data. It is recorded here
because it is the reason one particular design change cannot be postponed.

Today the model reads its answer from a single node, the pull request node, after two rounds of
message passing. Information has to travel there, and every step on the way averages over its
inputs. Averages chain, so one ast node's influence on the final answer is the product of the fan-in
at each step along `ast` to `method` to `file` to `commit` to `pr`.

| | share of the final prediction held by one ast node, **current model** |
|---|---|
| best case, 90th percentile | 1 in 56 |
| **median** | **1 in 556** |
| 10th percentile | 1 in 4,281 |
| worst | 1 in 97,769 |
| one **file** node, for comparison | 1 in 7 |

A real defect is a few nodes: a deleted null check, a flipped comparison, a changed bound. At 1 part
in 556 it cannot compete with a size signal, which is already correlated with the label and passes
through averaging unharmed.

**The planned readout removes this.** The design already specifies that each node type is pooled
separately and the pooled vectors are joined together, rather than reading from the pull request node
alone:

```
z = [ h_pr_main | mean(h_pr) | mean(h_commit) | mean(h_file)
      | mean(h_author) | mean(h_method) | max(h_method) | mean(h_ast) | max(h_ast) ]
```

Two things follow, and together they settle the table above.

**The chain is bypassed.** An ast node no longer has to travel to the pull request node to be heard.
It reaches the answer through its own type's pool, so the four fan-ins never multiply. Depth inside
the syntax tree stops mattering for whether a node is heard at all.

**The maximum does not divide.** The pool keeps a maximum as well as an average for the method and
ast types. An average of 468 nodes gives each one about 1 part in 468. A maximum gives the single
strongest node the whole slot. So one alarming node survives no matter how many ordinary nodes sit
beside it.

The figures in the table therefore describe what happens without that change, which is why it is
treated as required rather than optional. They are not a reason to alter anything else about how the
graph is wired.

None of this is caused by class imbalance. Kafka's trainable set is 53.1% positive, which is close to
balanced.

### How ast nodes attach to their method

Each ast node connects directly to the method that contains it, not only the top node of each
changed region. The reasoning was that a leaf would otherwise have to climb the tree to reach its
method, so the number of message-passing steps needed would depend on how deep the tree happens to
be, and that depth is not knowable in advance.

**That reasoning holds, and these edges stay.** They are also not what makes a deep node reach the
answer. Reaching the answer is the readout's job, described above. These edges decide something
narrower: what the method node itself ends up knowing about its own contents.

One effect is worth recording. A method node summarises its ast nodes by averaging them, and
averaging many things makes them converge. Methods hold between 1 and 9,189 ast nodes, median 23 and
99th percentile 462. A method with five nodes averages to something distinctive. A method with nine
thousand averages to roughly the same thing as every other large method, in the way that the average
of all the words in a long book is just ordinary prose while the average of a short poem still has
character.

That matters because large complicated methods are where defects tend to live, and this is exactly
where the method representation goes quiet. Taking the strongest method in the pull request does not
rescue it either: if the large methods have all converged to a similar bland vector, the strongest
one will be a small distinctive method instead.

The fix is small and local. Each edge type already gets its own aggregation setting in the model, so
the method can take the strongest value across its ast nodes rather than the average, without
changing anything else. A method then answers "is there anything alarming inside me" instead of
"what does my typical node look like", and one alarming node survives however many ordinary ones
surround it.

This affects the method channel only. It is a refinement, not a blocking problem, and it does not
change how the graph is wired.

## Part 6: data quality issues found

Five issues affect how the extracted data can be used. None is caused by the extraction itself.

**A quarter of pull requests contain no Java.** 1,070 of 4,399, or 24.3%. These produce no method and
no AST nodes. The current graph loader discards a graph entirely when any expected node type is
empty, so without a defined policy for empty types this would silently remove a quarter of the
training set.

**37% of pull requests have no file data at all.** 2,594 of 6,993 records have an empty file list, so
they contribute nothing downstream. The cause appears to be an interrupted or rate-limited collection
run rather than a logic fault, because the resume check correctly treats them as unfinished. Re-running
the collection would raise the usable Kafka set from 4,399 to about 6,993, a 59% increase in training
data.

**The defect labels are unbalanced across projects, but less so than the raw counts suggest.** The
raw label collections and the filtered set that training actually uses give different rates, and the
filtered set is the one that matters.

| Project | Buggy | Non-buggy | Raw rate | Filtered set | Positive | **Rate used in training** |
|---|---:|---:|---:|---:|---:|---:|
| kafka | 4,053 | 5,566 | 42.1% | 6,993 | 3,713 | **53.1%** |
| camel | 1,727 | 10,369 | 14.3% | 6,996 | 1,609 | **23.0%** |
| flink | 52 | 9,201 | 0.6% | 6,741 | 52 | **0.8%** |
| wildfly | 35 | 10,764 | 0.3% | 5,661 | 27 | **0.5%** |
| hibernate | 0 | 4,540 | 0% | 3,741 | 0 | **0%** |
| hadoop | 228 | 3,702 | 5.8% | not built | | |

Filtering raises the positive rate for every project, because it removes proportionally more clean
pull requests than buggy ones. For Kafka the clean set falls from 5,566 to 3,280 while the buggy set
falls only from 4,053 to 3,713.

Kafka at 53.1% is close to balanced and is not a difficulty. Camel at 23.0% is workable. Flink,
WildFly and Hibernate cannot support a classifier at under 1%. Work is therefore concentrated on
Kafka, with Camel as the second project for checking that results carry over. Camel has no file data
collected yet, so that check requires a collection run first.

Dropping the pull requests that contain no Java would shift this slightly. Of the 1,109 labelled
pull requests with no Java file, 484 are buggy and 625 are clean, so removing them moves the Kafka
rate from 53.2% to 56.4%. That is a distribution shift to record, not a problem in itself.

**Most method nodes come from added files.** 195,214 of 272,145, or 72%. Those nodes carry real
measurements and are not wasted, but any analysis of the method node population should account for the
fact that it is dominated by newly written code rather than modified code.

**Some linked-issue features may not be usable.** The stored data contains 38 linked-issue fields,
three of which name defect categories directly. The previous team's own selection code explicitly
discards exactly that subset, which suggests a known concern. Before these are used it must be
established whether the linked issue predates the pull request, and whether the same issue text was
used to produce the labels. If both go the wrong way the features would be circular.

## Conclusion

The AST extraction stage is complete and has been run over the full Kafka corpus without a single
parse failure. The measurements needed before setting any size limits now exist, and they support
grouping by node budget rather than capping tree size.

Four defects in the inherited feature pipeline have been fixed. Two of them change feature values, so
comparisons against previously reported numbers must be made in both configurations rather than
assumed equivalent.

The extraction is no longer the open question. The open question is whether the model can use what
the extraction produces. Two of the three things that would prevent it are already answered by the
planned design, and one is not:

- **Reaching the answer at all.** Reading the prediction from a single node leaves one ast node at
  about 1 part in 556 of the result. Pooling each node type separately, which the design already
  specifies, removes this by giving every type its own route to the answer and by keeping a maximum
  alongside the average. **Answered, provided that change is made before any arm is run.**
- **Cost.** The graph grows 22 times in nodes and 40 times in edges. **Answered** by giving the new
  node types a narrower width than the existing ones, which cuts the dominant term by roughly 16
  times.
- **The volume of AST data restates pull request size**, which the graph already captures more
  strongly through churn. **Not answered.** Any measured gain has to be checked against a size-aware
  baseline before it can be claimed, and this is the finding that most threatens the validity of the
  result.

Class balance is not among these constraints. At 53.1% positive, Kafka is close to balanced. The
difficulty is the amount of signal inside one positive example, not the number of positive examples.

The data constraints that remain are coverage rather than correctness. A quarter of pull requests
contain no Java, 37% have no file data pending a collection re-run, and only two of six projects with
a filtered set have a workable positive rate. These bound what any downstream experiment can show and
should be stated alongside its results rather than discovered afterwards.
