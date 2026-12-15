# Feature List for PR Risk Classification

This is the complete list of features found in the selected papers. It excludes the previous batch's PRISM report, which is kept in file 3.

The list follows the way the papers themselves group their features. There are three grouping schemes in the literature, and I keep all three:

- **Part A** uses the pull-request scheme: *Developer / Project / Pull request* characteristics (Gousios et al. 2014; Zhang et al. 2023).
- **Part B** uses the Just-In-Time defect prediction scheme: *Diffusion / Size / Purpose / History / Experience*, extended to 12 categories by the survey of Zhao et al. 2023.
- **Part C** lists the learned (not hand-crafted) representations, which the papers call *feature representations*.

Explanations for every entry are in file `2 - Feature Explanations.md`.

---

# PART A — Pull request level features

## A1. Developer characteristics

### A1.1 Contributor identity and profile

- `first_pr`
- `core_member`
- `main_team_member`
- `contrib_gender`
- `contrib_country`
- `contrib_affiliation`
- `account_creation_days`
- `followers`
- `contrib_perc_commit`
- `author_is_core_contributor` *(same idea as `core_member`; see file 2)*

### A1.2 Contributor track record

- `prev_pullreqs`
- `requester_succ_rate`
- `prior_interaction`

### A1.3 Integrator (reviewer) characteristics

- `prior_review_num`
- `first_response_time`
- `inte_affiliation`
- `integrator_availability`

### A1.4 Contributor–integrator relationship

- `same_user`
- `same_country`
- `same_affiliation`
- `social_strength`
- `contrib_follow_integrator`

### A1.5 Personality traits

Contributor traits:

- `contrib_open`
- `contrib_cons`
- `contrib_agree`
- `contrib_extra`
- `contrib_neur`

Integrator traits:

- `inte_open`
- `inte_cons`
- `inte_agree`
- `inte_extra`
- `inte_neur`

Differences between the two people:

- `open_diff`
- `cons_diff`
- `agree_diff`
- `extra_diff`
- `neur_diff`

### A1.6 Emotion features

- `perc_contrib_pos_emo`
- `perc_contrib_neg_emo`
- `perc_inte_pos_emo`
- `perc_inte_neg_emo`
- `contrib_first_emo`
- `inte_first_emo`

---

## A2. Project characteristics

### A2.1 Size and language

- `sloc`
- `language`

### A2.2 Age and activity

- `project_age`
- `pushed_delta`
- `pr_succ_rate`

### A2.3 Popularity

- `stars`
- `fork_num`

### A2.4 Team and openness

- `team_size`
- `perc_external_contribs` *(printed as `perc_ext_contribs` in Gousios Table 1)*

### A2.5 Workload

- `open_issue_num`
- `open_pr_num`

### A2.6 Test coverage proxies

- `test_lines_per_kloc`
- `test_cases_per_kloc`
- `asserts_per_kloc`

---

## A3. Pull request characteristics

### A3.1 Change size

- `num_commits`
- `src_churn`
- `churn_addition`
- `churn_deletion`
- `test_churn`
- `files_changed`
- `files_added`
- `files_deleted`

### A3.2 Change purpose and content

- `bug_fix`
- `test_inclusion`
- `description_length`
- `hash_tag`
- `at_tag`
- `forward_link`
- `reopen_or_not`

### A3.3 Area hotness

- `commits_on_files_touched` *(printed as `commits_files_touched` in Gousios Table 1)*

### A3.4 Timing

- `lifetime_minutes`
- `friday_effect`

### A3.5 Discussion and review

- `has_comments`
- `num_comments`
- `num_comments_con`
- `num_code_comments`
- `num_code_comments_con`
- `has_participants`
- `num_participants`
- `part_num_code`
- `core_comment`
- `contrib_comment`
- `inte_comment`
- `other_comment`
- `has_exchange`
- `comment_conflict`
- `conflict`
- `perc_pos_emotion`
- `perc_neg_emotion`

### A3.6 Continuous Integration

- `ci_exists`
- `ci_build_num`
- `ci_latency`
- `ci_test_passed`
- `ci_first_build_status`
- `ci_last_build_status`
- `ci_failed_perc`

---

## A4. Code review comment features

These describe one review comment, not the whole pull request.

### A4.1 Comment attributes

- `Comment_length`
- `Comment_type`
- `Core_team`
- `Link_inclusion`
- `Ping_inclusion`
- `Code_inclusion`
- `Ref_inclusion`
- `Sim_pr_title`
- `Sim_pr_desc`

### A4.2 Text representation of a comment

- TF-IDF token vector of the cleaned comment
- Placeholder tokens: `cmmcode`, `cmmlink`, `cmmtalk`
- Regular-expression inspection rules (about 7.5 per category)
- `VP` (vector of possibilities produced by stage 1 and passed to stage 2)

### A4.3 Review comment taxonomy labels

Level 1 → Level 2:

- Code correctness (L1-1) → Style checking (L2-1), Defect detecting (L2-2), Code testing (L2-3)
- PR decision-making (L1-2) → Value affirming (L2-4), Solution disagreeing (L2-5), Further questioning (L2-6)
- Project management (L1-3) → Road-map managing (L2-7), Reviewer assigning (L2-8), Convention checking (L2-9)
- Social interaction (L1-4) → Politely responding (L2-10), Contribution encouraging (L2-11)
- Others

---

## A5. Static analysis (code quality) features

One feature per static analysis rule. The value is the count of violations that the pull request introduces.

### A5.1 Structure

- 253 distinct PMD rules, one count feature per rule
- Rules can also be grouped by PMD priority: P1, P2, P3, P4, P5
- Priority counts in the data: P1 = 16 rules, P2 = 22, P3 = 197, P4 = 18, P5 = 0

### A5.2 The 15 most frequent rules

- `LawOfDemeter`
- `MethodArgumentCouldBeFinal`
- `CommentRequired`
- `LocalVariableCouldBeFinal`
- `CommentSize`
- `JUnitAssertionsShouldIncludeMessage`
- `BeanMembersShouldSerialize`
- `LongVariable`
- `ShortVariable`
- `OnlyOneReturn`
- `CommentDefaultAccessModifier`
- `DefaultPackage`
- `ControlStatementBraces`
- `JUnitTestContainsTooManyAsserts`
- `AtLeastOneConstructor`

### A5.3 Other rules named in the importance table

- `UnnecessaryFullyQualifiedName`
- `AvoidDuplicateLiterals`
- `SignatureDeclareThrowsException`
- `AvoidInstantiatingObjectsInLoops`
- `FieldNamingConventions`

### A5.4 Rules violated only in rejected pull requests

- `AvoidCallingFinalize`
- `DontCallThreadRun`
- `DontUseFloatTypeForLoopIndices`
- `FinalizeOverloaded`
- `FinalizeShouldBeProtected`
- `LocalHomeNamingConvention`
- `LocalInterfaceSessionNamingConvention`
- `NonCaseLabelInSwitchStatement`
- `ReplaceEnumerationWithIterator`
- `StringBufferInstantiationWithChar`
- `UselessOperationOnImmutable`

### A5.5 Rule violated only in accepted pull requests

- `MethodWithSameNameAsEnclosingClass`

### A5.6 Rules named as examples of harmful quality issues

- `Avoid Using Hard-Coded IP`
- `Loose Coupling`
- `Base Class Should be Abstract`
- `Coupling Between Objects`
- `Cyclomatic Complexity`
- `Data Class`
- `Excessive Class Length`
- `Excessive Method Length`
- `Excessive Parameter List`
- `God Class`
- `Law of Demeter`
- `Loose Package Coupling`
- `Comment Size`

---

# PART B — Change (commit) level features for defect prediction

The survey of Zhao et al. 2023 groups all Just-In-Time features into 12 categories. Categories 1 to 5 are the classic Kamei set. I keep that structure.

## B1. Category 1 — Diffusion

- `NS`
- `ND`
- `NF`
- `Entropy`

## B2. Category 2 — Size

- `LA`
- `LD`
- `LT`
- `Churn`

## B3. Category 3 — Purpose

- `FIX`

## B4. Category 4 — History

- `NDEV`
- `AGE`
- `NUC`

## B5. Category 5 — Experience

- `EXP` *(also written `aexp`)*
- `REXP` *(also written `arexp`)*
- `SEXP` *(also written `asexp`)*

## B6. Category 6 — Code Churn

- Code churn metrics of Liu et al., used as the effort measure `Churn = LA + LD`

## B7. Category 7 — Change Context

- Lines of code surrounding the changed lines in a software change

## B8. Category 8 — Indentation

- Number of indentations of a change

## B9. Category 9 — File-Level Process Metrics

- File-level change characteristics

## B10. Category 10 — Commit Message

- Bag-of-words of the commit message
- Commit message length
- Commit message content features
- Commit message detail level

## B11. Category 11 — ITS (Issue Tracking System) features

- Code reviews
- Issue reports
- Change requests
- Discussions
- Issue type (metadata)
- Issue creation time (metadata)

## B12. Category 12 — Static Analysis

- Static analysis warning messages
- Warning density (warnings divided by product size)

## B13. Derived and normalised forms of the above

- Relative churn: `(LA + LD) / LT`
- Average file size: `LT / NF`
- Normalised entropy: entropy divided by `log2 n`
- Change defect density: `Y(c) / Churn(c)`
- `P(c) / LT(c)`
- `1 / Churn(c)`
- `Σ p_i(c) / Churn(c)`
- `Σ b_i(c) / LT(c)`
- Log transform: `ln(x + 1)`
- Z-score: `z(x) = (x − μ) / σ`
- Min–max: `z(x_ij) = (x_ij − min(x_j)) / (max(x_j) − min(x_j))`

## B14. Review process metrics

- Review metrics from McIntosh and Kamei, added to the commit metrics in the OpenStack dataset (individual names are not printed in the papers I read)

---

# PART C — Learned feature representations

These are not hand-crafted. The model builds them from raw text or from code structure.

## C1. Code token features

- Bag-of-Tokens of the changed lines (frequency of each code token in a commit)
- Placeholder tokens: `<NUM>` for numeric literals, `<STR>` for string literals
- Placeholder tokens in the JITGNN ablation: `<STR>`, `<NUM>`, `<OPE>`

## C2. Commit text features

- Commit message tokens
- Commit code tokens (the diff text)
- Added/removed code labels (`added_code` / `removed_code`, maximum 10 per commit)

## C3. Abstract Syntax Tree features

- Node tokens (node type, plus node value when one exists)
- Node change status (1 if the node was changed, 0 otherwise)
- Node type identifier (88 Java AST node types)
- Change subtree (changed nodes plus their parents, children and siblings)
- Pre-change subtree embedding
- Post-change subtree embedding
- Program change embedding

## C4. Code concept features

Semantic parts extracted from the Abstract Syntax Tree:

- class name
- member variable type
- member variable name
- method name
- formal parameter type
- formal parameter name
- method return type
- variable name

Context parts extracted from the project and the pull request:

- `PROJECT_NAME`
- `PROJECT_OWNER`
- `PROJECT_DESCRIPTION`
- `PROJECT_LABEL`
- `PROJECT_LANGUAGE`
- `SHA_FIXED`
- `SHA_BUG`
- `DIFF_CODE`
- `COMMIT_DESCRIPTION`
- `COMMIT_TIME`
- `OLD_CONTENT`
- `NEW_CONTENT`
- `OLD_PATH`
- `NEW_PATH`
- `PR_TITLE`
- `PR_DESCRIPTION`

## C5. Statement level features from a Program Dependence Graph

- Sequence of sub-tokens of a statement
- Code structure of a statement (its AST sub-tree)
- Variables and their static types
- Data-dependency context
- Control-dependency context

## C6. Pre-trained language model inputs

- Commit code (truncated to 512 tokens)
- Commit message (truncated to 512 tokens)

## C7. Raw dataset columns available for building features

- `datetime`
- `commit`
- `repo`
- `filepath`
- `content`
- `methods`
- `induce_bug`

---

# PART D — Baseline static code metrics

Used as a comparison feature set, not as the main proposal.

- 21 static file-level metrics computed by the `ck` tool, made of the CK metrics plus:
  - number of methods
  - number of fields
  - quantity of returns
  - quantity of loops

---

# PART E — Features that papers collected but then removed

Worth knowing, because the reason for removal is itself useful.

- `asserts_per_kloc` — removed for high correlation with `test_lines_per_kloc`
- `test_cases_per_kloc` — removed for high correlation with `test_lines_per_kloc`
- `followers` — removed because it cannot be computed reliably at pull request time
- `stars` — removed for the same reason
- `doc_files` and `src_files` — merged into `files_changed`
- `ND` — removed for high correlation with `NF`
- `LA` and `LD` as raw values — replaced by relative churn
- `LT` as a raw value — replaced by `LT / NF`
- `NDEV`, `AGE`, `NUC`, `EXP`, `REXP`, `SEXP` — removed in the cross-project setting
- `num_code_comments` — removed for a variance inflation factor of 5 or more
- `bug_fix` — removed because 99.3% of its values were empty
