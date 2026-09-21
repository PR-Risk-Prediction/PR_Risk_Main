# Feature Explanations

This file explains every feature listed in `1 - Feature List.md`.

It is organised by **paper**, because the meaning of a feature and the reason for using it both come from the paper that defined it. Some features appear in more than one paper. Those are marked, and there is a cross-reference table at the end (Section 13).

The PRISM report from last year's batch is not used here. It is covered in file 3.

---

## Papers used in this file

| # | Short name | Full reference |
|---|---|---|
| P1 | Gousios 2014 | Gousios, Pinzger, van Deursen. *An Exploratory Study of the Pull-based Software Development Model*. ICSE 2014 |
| P2 | Zhang 2023 | Zhang, Yu, Gousios, Rastogi. *Pull Request Decisions Explained: An Empirical Overview*. IEEE TSE 49(2), 2023 |
| P3 | Li 2017 | Li, Yu, Yin, Wang, Wang. *What Are They Talking About? Analyzing Code Reviews in Pull-Based Development Model*. JCST 32(6), 2017 |
| P4 | Lenarduzzi 2021 | Lenarduzzi, Nikkola, Saarimaki, Taibi. *Does code quality affect pull request acceptance? An empirical study*. JSS 171, 2021 |
| P5 | Fukushima 2014 | Fukushima, Kamei, McIntosh, Yamashita, Ubayashi. *An Empirical Study of Just-in-Time Defect Prediction using Cross-Project Models*. MSR 2014 |
| P6 | Cabral 2023 | Cabral, Minku. *Towards Reliable Online Just-in-time Software Defect Prediction*. IEEE TSE 49(3), 2023 |
| P7 | Zeng 2021 | Zeng, Zhang, Zhang, Zhang. *Deep Just-in-Time Defect Prediction: How Far Are We?* ISSTA 2021 |
| P8 | JITBot 2020 | Khanan et al. *JITBot: An Explainable Just-In-Time Defect Prediction Bot*. ASE 2020 |
| P9 | JITGNN 2024 | Keshavarz, Rodriguez-Perez. *JITGNN: A deep graph neural network framework for Just-In-Time bug prediction*. JSS 210, 2024 |
| P10 | ApacheJIT 2022 | Keshavarz, Nagappan. *ApacheJIT: A Large Dataset for Just-In-Time Defect Prediction*. MSR 2022 |
| P11 | Zhao 2023 | Zhao, Damevski, Chen. *A Systematic Survey of Just-in-Time Software Defect Prediction*. ACM CSUR 55(10), 2023 |
| P12 | JITLine 2021 | Pornprasit, Tantithamthavorn. *JITLine: A Simpler, Better, Faster, Finer-grained Just-In-Time Defect Prediction*. MSR 2021 |
| P13 | Guo 2024 | Guo, Gao, Jiang. *An Empirical Study on JIT Defect Prediction Based on BERT-style Model*. arXiv 2403.11158 |
| P14 | Xu 2021 | Xu, Wang, Ai. *Defect Prediction With Semantics and Context Features of Codes Based on Graph Representation Learning*. IEEE Trans. Reliability 70(2), 2021 |
| P15 | IVDetect 2021 | Li, Wang, Nguyen. *Vulnerability Detection with Fine-Grained Interpretations*. ESEC/FSE 2021 |
| P16 | Defectors 2023 | Mahbub, Shuvo, Rahman. *Defectors: A Large, Diverse Python Dataset for Defect Prediction*. MSR 2023 |

---

# 1. Gousios 2014 — pull request features

**What the paper does.** It studies 166,884 pull requests from 291 projects. It builds a Random Forest to predict two things: whether a pull request is merged, and how long the merge takes. It started with 25 candidate features and kept 15 after removing correlated ones (Spearman rho above 0.7).

**General rule for all its features.** Every feature is computed at the time the pull request is closed or merged. Features with a time window (`team_size`, `commits_on_files_touched`) are computed over the three months before the pull request was opened.

## 1.1 Pull request characteristics

| Feature | What it means | Why the paper uses it |
|---|---|---|
| `num_commits` | Number of commits in the pull request | The size of the patch affects both acceptance and acceptance time. Number of commits is one of the accepted ways to measure patch size |
| `src_churn` | Number of source lines changed (added + deleted) | Same reason. Code churn is the most common patch-size measure |
| `test_churn` | Number of test lines changed | Developers told the authors that the presence of tests raises their confidence to merge. So churn was split into source churn and test churn to test that claim |
| `files_changed` | Number of files touched | A third measure of patch size. Also merges the earlier `doc_files` and `src_files` features |
| `num_comments` | Number of discussion and code review comments | Discussion length is a proxy for how much doubt the change caused |
| `num_participants` | Number of people in the pull request discussion | Earlier work showed the number of participants influences the time taken by code review |
| `conflict` | Whether the word *conflict* appears in the pull request comments | From the authors' own experience, conflicts are often reported explicitly in the comments rather than in structured data |
| `forward_link` | Whether the pull request links to other pull requests | Also from their own experience: linked pull requests often mean duplicated or superseded work |

## 1.2 Project characteristics

These measure how receptive the project is to outside contributions.

| Feature | What it means | Why the paper uses it |
|---|---|---|
| `sloc` | Executable lines of code at merge time | A large project may be slower to process a pull request, because the impact of the change is harder to assess |
| `team_size` | Number of active core team members in the last 3 months | Measures the capacity of the project to review |
| `perc_ext_contribs` | Ratio of commits from external members over core team members in the last 3 months | If the process is open to outsiders, the ratio of external contributions should be higher |
| `commits_files_touched` | Number of commits on the files touched by the pull request, in the 3 months before it was created | This is the "yesterday's weather" idea. Changes cluster in time, so a pull request touching an actively developed area is more likely to be merged |
| `test_lines_per_kloc` | Test lines per 1000 source lines. A proxy for test coverage | Projects with many incoming contributors use testing as a safety net for changes from unknown developers |

## 1.3 Developer characteristics

| Feature | What it means | Why the paper uses it |
|---|---|---|
| `prev_pullreqs` | Number of pull requests the developer submitted before this one | The developer who wrote the patch influences the acceptance decision. This measures their track record, and it was identified as a strong indicator of pull request quality |
| `requester_succ_rate` | Percentage of the developer's earlier pull requests that were merged | Same reason. It is the quality half of the track record |
| `main_team_member` | Whether the submitter is a core team member. This appears in the importance plots but not in Table 1 | To test whether core members are treated differently from outsiders |

## 1.4 Features removed in this paper, and why

| Feature | Reason |
|---|---|
| `asserts_per_kloc` | Spearman rho above 0.92 with `test_lines_per_kloc` |
| `test_cases_per_kloc` | Spearman rho above 0.92 with `test_lines_per_kloc` |
| `followers` | Meant as a proxy for social reputation, but it cannot be computed reliably at the moment the pull request is made |
| `stars` | Same reason |
| `doc_files`, `src_files` | Merged into `files_changed` |

Two features were kept even though they correlate at rho 0.63: `src_churn` and `files_changed`. That is below the 0.7 cut-off.

## 1.5 Extra information you should know

- For the **merge time** task the paper had to drop `num_comments`, `num_commits` and `num_participants`, because none of them can be measured when the pull request arrives. This is the same restriction we will face if our tool must score a pull request the moment it opens.
- Feature importance for the **merge decision** (Mean Decrease in Accuracy, highest first): `commits_on_files_touched`, `sloc`, `test_lines_per_kloc`, `files_changed`, `team_size`, `perc_external_contribs`, `num_commits`, `num_participants`, `src_churn`, `prev_pullreqs`, `requester_succ_rate`, `forward_links`, `num_comments`, `test_churn`, `main_team_member`, `conflict`.
- Only three features are needed to reach the full result: `commits_on_files_touched`, `sloc`, `files_changed`, giving AUC 0.94 and accuracy 0.86.
- Feature importance for the **merge time** (highest first): `requester_succ_rate`, `sloc`, `test_lines_per_kloc`, `prev_pullreqs`, `perc_external_contribs`, `src_churn`, `team_size`, `commits_on_files_touched`, `main_team_member`, `files_changed`, `test_churn`, `conflict`, `forward_links`. At least six features are needed here.
- Useful negative result: the presence of test code did **not** change the merge decision or the merge time, even though developers said it would.
- The paper prints the feature as `perc_ext_contribs` and `commits_files_touched` in Table 1, but as `perc_external_contribs` and `commits_on_files_touched` in the importance plots. They are the same features.

---

# 2. Zhang 2023 — the complete catalogue of pull request decision factors

**What the paper does.** It ran a systematic literature review over 26 papers, collected 94 factors, added one new factor of its own (`same_user`), and tested them on 3,347,937 closed pull requests from 11,230 projects. The model is a mixed-effects logistic regression with the project as a random effect. For every factor it reports the odds ratio and the **percentage of explained variance**, which is the best importance measure available to us.

**General rule for all its features.** All metrics are relative to a referenced pull request in a project. Factors that change over time (for example the core team) are measured using the previous three months of development activity in the project.

## 2.1 Developer characteristics

| Feature | What it means | Why it is in the catalogue |
|---|---|---|
| `first_pr` | First pull request? yes/no | Newcomers behave differently from returning contributors |
| `core_member` | Core member? yes/no | The coreness of the contributor is one of the most studied factors in the literature |
| `contrib_gender` | Gender, male or female | Earlier work reported gender bias in pull request acceptance |
| `same_country` | Same country for contributor and integrator? yes/no | Geographical location was reported to affect how contributions are evaluated |
| `same_affiliation` | Same affiliation for contributor and integrator? yes/no | Company affiliation affects how contributions are handled |
| `contrib_open`, `contrib_cons`, `contrib_agree`, `contrib_extra`, `contrib_neur` | The five personality traits of the contributor: openness, conscientiousness, agreeableness, extraversion, neuroticism | Personality traits were shown to affect pull request acceptance |
| `inte_open`, `inte_cons`, `inte_agree`, `inte_extra`, `inte_neur` | The same five traits for the integrator | Same reason, from the reviewer side |
| `open_diff`, `cons_diff`, `agree_diff`, `extra_diff`, `neur_diff` | Absolute difference in each personality trait between contributor and integrator | How similar two people are may matter more than either person alone |
| `social_strength` | Fraction of team members the contributor interacted with in the last three months | Social closeness to the team affects whether a patch is merged |
| `followers` | Number of followers at pull request creation time | A proxy for social reputation |
| `prev_pullreqs` | Number of previous pull requests | Experience of the developer, measured as a count |
| `contrib_perc_commit` | Percentage of the contributor's previous commits | Another way to measure how much of the project the contributor wrote |
| `prior_review_num` | Number of previous reviews the integrator made in the project | The integrator's experience. Turned out to be the third most important factor overall |
| `first_response_time` | Minutes from pull request creation to the reviewer's first response | Response speed of the integrator |
| `contrib_country` | Country of residence | Basic geographic information about the developer |
| `prior_interaction` | Number of interactions with the project in the last three months | How connected the contributor already is to the project |
| `contrib_affiliation`, `inte_affiliation` | Affiliation (company) of the contributor and of the integrator | Companies differ in how they treat contributions |
| `perc_contrib_pos_emo`, `perc_contrib_neg_emo`, `perc_inte_pos_emo`, `perc_inte_neg_emo` | Percentage of positive or negative emotion in the comments of the contributor or of the integrator | Emotion during the review was shown to affect the decision |
| `contrib_first_emo`, `inte_first_emo` | Emotion in the first comment of the contributor or of the integrator | The tone at the start of the discussion may set the direction |
| `contrib_follow_integrator` | Did the contributor follow the integrator before the pull request was created? yes/no | Another measure of social closeness |
| `same_user` | Same contributor and integrator? yes/no. **New in this paper** | It adds meaning to `same_country`, `same_affiliation` and all the personality-difference factors, which only make sense when the two people are different. It turned out to be the single most important factor |
| `account_creation_days` | Days from the contributor's account creation to the pull request creation | Account age, a simple experience proxy |
| `requester_succ_rate` | Past pull request success rate | Same as in Gousios 2014 |

## 2.2 Project characteristics

| Feature | What it means | Why it is in the catalogue |
|---|---|---|
| `sloc` | Executable lines of code | Project size |
| `language` | Programming language | Language communities have different practices |
| `project_age` | Months from project start to pull request creation | Project maturity |
| `pushed_delta` | Seconds between the two latest pull requests being opened | Project activeness |
| `pr_succ_rate` | Pull request acceptance rate of the project | The project's general openness |
| `stars` | Number of stars | Project popularity |
| `test_cases_per_kloc` | Test cases per 1000 lines of code | Test coverage proxy |
| `perc_external_contribs` | Percentage of external pull request contributions | Openness to outsiders |
| `team_size` | Active core team members in the last three months | Review capacity |
| `open_issue_num` | Number of open issues | Project openness measured by backlog |
| `open_pr_num` | Number of open pull requests | Reviewer workload |
| `fork_num` | Number of forks | Project popularity |
| `test_lines_per_kloc` | Test lines per 1000 lines of code | Test coverage proxy |
| `integrator_availability` | Latest activity of the two most active integrators | Whether anyone is around to review |
| `asserts_per_kloc` | Assertions per 1000 lines of code | Test coverage proxy |

## 2.3 Pull request characteristics

| Feature | What it means | Why it is in the catalogue |
|---|---|---|
| `churn_addition` | Number of added lines of code | Size of the change |
| `churn_deletion` | Number of deleted lines of code | Size of the change |
| `src_churn` | Number of lines changed (added + deleted) | Size of the change |
| `test_churn` | Lines of test code changed (added + deleted) | Whether the contributor also updated tests |
| `num_commits` | Number of commits | Size of the change at commit level |
| `files_added`, `files_deleted`, `files_changed` | Number of files added, deleted, touched | Size of the change at file level |
| `bug_fix` | Does the pull request fix a bug? yes/no | The nature of the change |
| `test_inclusion` | Is a test case included? yes/no | The nature of the change |
| `description_length` | Length of the pull request description | A proxy for the complexity of the pull request |
| `hash_tag` | Does a "#" tag exist? yes/no | References to issues or other pull requests |
| `at_tag` | Does an "@" tag exist? yes/no | Someone was pinged into the discussion |
| `comment_conflict` | Does the keyword "conflict" appear in the comments? yes/no | Same idea as `conflict` in Gousios 2014 |
| `reopen_or_not` | Was the pull request reopened? yes/no | Reopened pull requests behave differently |
| `friday_effect` | Was the pull request submitted on a Friday? yes/no | Comes from the old observation that Friday changes are riskier |
| `commits_on_files_touched` | Number of commits on the files touched | Area hotness, the "yesterday's weather" idea |
| `lifetime_minutes` | Minutes from pull request creation to the latest close time | How long the pull request stayed open |
| `has_comments` | Does the pull request have a comment? yes/no | Whether any discussion happened at all |
| `num_comments` | Number of comments | How much discussion happened |
| `num_comments_con` | Number of contributor comments | Who did the talking |
| `num_code_comments` | Number of code comments | Inline review activity |
| `num_code_comments_con` | Number of the contributor's code comments | Who did the inline talking |
| `has_participants` | Does the pull request have a participant? yes/no | Whether anyone else joined |
| `num_participants` | Number of participants in the pull request comments | Discussion breadth |
| `part_num_code` | Number of participants in pull request and commit comments | Discussion breadth including commit comments |
| `core_comment` | Is there a core member comment? yes/no | Who reviewed |
| `contrib_comment` | Is there a contributor comment? yes/no | Whether the author answered |
| `inte_comment` | Is there an integrator comment? yes/no | Whether the merger spoke |
| `other_comment` | Is there a non-contributor, non-core-team comment? yes/no | End users and outsiders joining the discussion |
| `has_exchange` | Are there both contributor and integrator comments? yes/no | Whether a real two-way conversation happened |
| `perc_pos_emotion`, `perc_neg_emotion` | Percentage of positive or negative emotion in the comments | Tone of the review |
| `ci_exists` | Does the pull request use Continuous Integration? yes/no | CI changes the whole review process |
| `ci_build_num` | Number of CI builds | How many times the contributor had to retry |
| `ci_latency` | Minutes from pull request creation to the first CI build finishing | How fast feedback arrived |
| `ci_test_passed` | Did all CI builds pass? yes/no | The build outcome |
| `ci_first_build_status` | Result of the first CI build | The build outcome at the start |
| `ci_last_build_status` | Status of the last CI build | The build outcome at the end |
| `ci_failed_perc` | Percentage of CI builds that failed | The build outcome as a ratio |

## 2.4 Correlated groups, and which feature the paper kept

This is directly useful, because it tells us which feature to keep when two of them say the same thing.

| Correlated group | Kept | Reason given |
|---|---|---|
| `test_lines_per_kloc`, `test_cases_per_kloc`, `asserts_per_kloc` | `test_lines_per_kloc` | Used in a previous study |
| `src_churn`, `churn_addition`, `churn_deletion` | `src_churn` | Frequency in the literature |
| `num_comments`, `at_tag`, `num_participants`, `num_comments_con` | `num_comments` | Frequency |
| `core_member`, `perc_external_contribs`, `social_strength`, `requester_succ_rate` | `core_member` | Frequency |
| `stars`, `fork_num`, `inte_affiliation` | `stars` | Frequency |
| `prev_pullreqs`, `prior_interaction` | `prev_pullreqs` | Frequency |
| `num_code_comments`, `part_num_code`, `num_code_comments_con` | `num_code_comments` | Frequency |
| `open_pr_num`, `fork_num` | `open_pr_num` | Frequency |
| `ci_latency`, `ci_build_num` | `ci_latency` | Promising performance |
| `sloc`, `language` | `sloc` | Promising performance |
| `has_comments`, `has_participants`, `core_comment`, `contrib_comment`, `inte_comment`, `has_exchange` | `has_comments` | It is broader and more informative |
| `prior_review_num`, `inte_affiliation` | `prior_review_num` | Data availability |
| `open_issue_num`, `inte_affiliation` | `open_issue_num` | Data availability |
| `same_country`, `contrib_country` | `same_country` | It takes the relationship between the two people into account |
| `ci_failed_perc`, `ci_test_passed`, `ci_first_build_status`, `ci_last_build_status` | `ci_failed_perc` | Discussion between authors |

Also: `num_code_comments` was later removed for a variance inflation factor of 5 or more, and `bug_fix` was removed because 99.3% of its values were empty.

## 2.5 Preconditions between features

Some features only make sense if another feature has a certain value. This matters for us, because a model that uses them blindly will produce nonsense.

| These only make sense | If this holds |
|---|---|
| `perc_pos_emotion`, `perc_neg_emotion`, `first_response_time` | `has_comments` = yes |
| `perc_contrib_pos_emo`, `perc_contrib_neg_emo` | `contrib_comment` = yes |
| `perc_inte_neg_emo`, `perc_inte_pos_emo` | `inte_comment` = yes |
| `ci_latency`, `ci_failed_perc` | `ci_exists` = yes |
| `same_country`, `same_affiliation`, `contrib_follow_integrator`, `open_diff`, `cons_diff`, `extra_diff`, `agree_diff`, `neur_diff` | `same_user` = no |

## 2.6 Extra information you should know

- Explained variance of the top factors: `same_user` 31.17%, `lifetime_minutes` 21.10%, `prior_review_num` 13.53%, `has_comments` 11.97%, `core_member` 5.29%. The top five explain about 83%. The top ten explain about 95%. The remaining 36 factors explain about 5% together.
- By family: developer factors explain about 52%, pull request factors about 46%, project factors only about 1 to 2%. **Who is involved matters far more than what the project looks like.**
- In the special case where Continuous Integration is used, `ci_failed_perc` jumps to third place with 18.28%.
- In the special case where the pull request has comments, `perc_pos_emotion` matters (3.14%) but `perc_neg_emotion` does not.
- Importance moves with context: `prior_review_num` grew from 6% to 17% as projects matured, while `commits_on_files_touched` fell from 7% to almost 0%. If our dataset spans many years, this drift is real.
- Table 9 of the paper gives a ready-made list of **control factors** per context. That is a good starting feature set for us.
- Warning for a risk model: many of the strongest factors (`lifetime_minutes`, `has_comments`, `num_comments`) are only known **after** the pull request has been discussed. They are excellent for explaining a decision but unusable for scoring a pull request at the moment it opens.

---

# 3. Li 2017 — code review comment features

**What the paper does.** It builds a two-level taxonomy of what reviewers talk about in pull requests, and a classifier called TSHC that assigns those labels automatically. The dataset is 27,339 pull requests and 147,367 review comments from Rails, Elasticsearch and Angular.js.

**Granularity warning.** These features describe **one review comment**, not a whole pull request. To use them for pull request risk we would have to aggregate them, for example "number of defect-detecting comments in this pull request".

## 3.1 Composed features (stage 2 of TSHC)

| Feature | What it means | Why the paper uses it |
|---|---|---|
| `Comment_length` | Total number of characters in the comment after preprocessing | Long comments are likely to argue about pull request appropriateness and code correctness |
| `Comment_type` | Inline comment or issue (general) comment | An inline comment tends to talk about solution detail. An issue comment is more likely to talk about high-level issues such as the pull request decision and project management |
| `Core_team` | Whether the comment author is a core member or an external contributor | Core members pay more attention to pull request appropriateness and project management |
| `Link_inclusion` | Whether the comment contains hyperlinks | Links are used to provide evidence for a point of view, or to offer guidelines when helping someone |
| `Ping_inclusion` | Whether the comment contains a ping, in the form `@user-name` | Pings mark reviewer assignment |
| `Code_inclusion` | Whether the comment contains code elements | Comments about solution detail tend to contain code |
| `Ref_inclusion` | Whether the comment quotes someone else | A reference indicates a reply, which often reflects further suggestion or disagreement |
| `Sim_pr_title` | Similarity between the comment text and the pull request title, measured as common words divided by union words | Comments similar to the title are likely about the value of the pull request |
| `Sim_pr_desc` | Similarity between the comment text and the pull request description, measured the same way | Same reason |

## 3.2 Text features (stage 1 of TSHC)

- The comment text is tokenized and each token is stemmed. Punctuation is removed. English stop words are **kept**, because common words carry meaning in short texts.
- TF-IDF is used to build the feature vector, then an SVM classifier per category in a one-versus-all setup.
- Three placeholders replace referenced material, to cut vocabulary noise but keep the information that a reference existed:
  - `cmmcode` replaces source code
  - `cmmlink` replaces a hyperlink
  - `cmmtalk` replaces a quoted statement of someone else
- Regular-expression **inspection rules** are applied, about 7.5 per category. Four examples from the paper:
  - `(blank|extra) (line|space)s?`
  - `(looks|seem)s? (good|great|useful)`
  - `(cc:?|wdyt|defer to|\br\?) (@\w+ *)+`
  - `thanks?|thxs?|:(\w+)?heart:`
- The output of stage 1 is `VP`, a vector of possibilities, one value per category. It is passed into stage 2 together with the composed features.

## 3.3 The taxonomy itself

| Level 1 | Level 2 | Meaning |
|---|---|---|
| Code correctness | Style checking (L2-1) | Extra blank lines, wrong indentation, inconsistent naming |
| | Defect detecting (L2-2) | Runtime program errors or evolvability defects |
| | Code testing (L2-3) | Asking for a test case, reporting test results |
| PR decision-making | Value affirming (L2-4) | Satisfied with the pull request, agreeing to merge |
| | Solution disagreeing (L2-5) | Rejecting the pull request as duplicate or unwanted |
| | Further questioning (L2-6) | Confused about the purpose, asking for details or use cases |
| Project management | Road-map managing (L2-7) | Which kinds of change a version is expected to take |
| | Reviewer assigning (L2-8) | Pinging other reviewers |
| | Convention checking (L2-9) | Asking to squash commits, fix messages, follow conventions |
| Social interaction | Politely responding (L2-10) | Thanks, apologies |
| | Contribution encouraging (L2-11) | Agreeing, complimenting |
| Others | — | Short sentences without a clear meaning |

A comment can carry more than one label.

## 3.4 Extra information you should know

- The ablation shows the **regular-expression rules contribute more than the composed features**. Rules alone improved the weighted F-measure by 7.24%, 5.19% and 8.96% on the three projects. Composed features alone improved it by 2.90%, 1.30% and 3.00%.
- Final weighted average F-measure: Rails 0.78, Elasticsearch 0.82, Angular.js 0.75, against a text-only baseline of 0.69, 0.77 and 0.67.
- **Defect detecting is the biggest category**: 42.5% of comments in Rails, 50.6% in Elasticsearch, 33.1% in Angular.js. This is a direct signal of risk in the review text.
- Convention-violation comments concentrate on external contributors (83.9%, 60.1%, 80.7% of such comments) and on a contributor's **first five submissions** (68.4%, 75.1%, 91.9%). This is strong support for using contributor experience as a risk feature.
- Comment length statistics: minimum 1 word, maximum 1,527 words, average 32 words.

---

# 4. Lenarduzzi 2021 — static analysis (code quality) features

**What the paper does.** It checks whether the code-quality problems a pull request introduces affect whether the pull request is accepted. 28 Java projects, 36,344 pull requests, 4,703,146 PMD rule violations across 253 distinct rules.

## 4.1 How a feature is built

- PMD is run with the **default Java rule set** on the pull request branch.
- The violations are filtered so only the ones **introduced by the pull request** are kept. The filter uses the diff from the GitHub API, comparing the pull request branch against master.
- One feature per PMD rule. The value is an **integer count** of how many times that rule was violated by the introduced code.
- The dependent variable is binary: 1 if the pull request was accepted, 0 if not.
- Pull requests with no source code (documentation, images, HTML, CSS) were excluded.
- No normalisation is applied. There is no per-line or per-file scaling.
- Rules can also be grouped by **PMD priority** (P1 to P5) and modelled at that level.

## 4.2 What the rules mean

Each rule name is a PMD check. A few examples with the paper's own descriptions:

| Rule | What it checks |
|---|---|
| `LawOfDemeter` | Objects should only talk to their immediate neighbours (Fowler's Inappropriate Intimacy) |
| `MethodArgumentCouldBeFinal` | A method argument that is never reassigned should be declared final |
| `CommentRequired` | Required documentation comments are missing |
| `LocalVariableCouldBeFinal` | A local variable that is never reassigned should be declared final |
| `CommentSize` | The comment is too long |
| `AvoidCallingFinalize` | Avoid calling `finalize()` explicitly |
| `DontCallThreadRun` | Do not call `Thread.run()` explicitly, use `Thread.start()` |
| `DontUseFloatTypeForLoopIndices` | Do not use floating point for loop indices; use double if you must |
| `FinalizeOverloaded` | Finalize methods should not be overloaded |
| `FinalizeShouldBeProtected` | If you override `finalize()`, make it protected |
| `LocalHomeNamingConvention` | The Local Home interface of a Session EJB should be suffixed by LocalHome |
| `LocalInterfaceSessionNamingConvention` | The Local Interface of a Session EJB should be suffixed by Local |
| `NonCaseLabelInSwitchStatement` | A non-case label was present in a switch statement |
| `ReplaceEnumerationWithIterator` | Consider replacing this Enumeration with the newer `java.util.Iterator` |
| `StringBufferInstantiationWithChar` | Do not instantiate a StringBuffer or StringBuilder with a char |
| `UselessOperationOnImmutable` | An operation on an immutable object will not change the object itself |
| `MethodWithSameNameAsEnclosingClass` | Classes should not have non-constructor methods with the same name as the class |

## 4.3 Why the paper uses these features

The reasoning is that PMD rules map onto known harmful design problems. Table 1 of the paper links rules to the quality characteristic they damage: for example `God Class` and `Excessive Class Length` are linked to change proneness and faultiness, `Cyclomatic Complexity` and `Coupling Between Objects` to maintainability, and `Comment Size` to faultiness.

## 4.4 Extra information you should know — this is a negative result

This is why the paper is useful to us.

- Chi-square on the contingency matrix: **0.12**, not significant. Grouping by priority gives 0.08 to 0.14.
- Eight models (Logistic Regression, Decision Tree, Bagging, Random Forest, ExtraTrees, AdaBoost, GradientBoost, XGBoost) all reached **AUC between 49.83% and 51.30%**, which is random guessing.
- **Matthews Correlation Coefficient was about 0.00** in every model.
- Drop-column importance: **no rule reached an importance above 1%**.
- Manual inspection of 1,705 rejected and 1,929 accepted pull requests: **none was rejected for quality reasons**.
- Distribution: 197 of the 253 rules are priority 3. No priority-5 issue appeared at all.

**The lesson for our project.** Static analysis violations do not predict pull request **acceptance**. That does not mean they are useless for **defect risk**, which is a different target. The survey of Zhao 2023 reports that Trautsch et al. found static analysis warning density among the **top 10 most important features for defect prediction**. So the choice of feature must follow the target variable.

---

# 5. The Kamei change metrics — the core Just-In-Time feature set

These 14 metrics appear in almost every Just-In-Time defect prediction paper. I explain them once here, then note which paper uses which variant.

**Papers that use them:** Fukushima 2014 (P5), Cabral 2023 (P6), Zeng 2021 (P7), JITBot 2020 (P8), JITGNN 2024 (P9), ApacheJIT 2022 (P10), Zhao 2023 (P11), and indirectly JITLine 2021 (P12).

## 5.1 Diffusion — how spread out the change is

| Metric | What it means | Why (rationale as printed in Fukushima 2014) |
|---|---|---|
| `NS` | Number of modified subsystems | Changes modifying many subsystems are more likely to be defect-prone. The defect probability of a change increases with the number of modified subsystems |
| `ND` | Number of modified directories | Changes that modify many directories are more likely to be defect-prone. The higher the number of modified directories, the higher the chance that a change will induce a defect |
| `NF` | Number of modified files | Changes touching many files are more likely to be defect-prone. The number of classes in a module is a good predictor of post-release defects |
| `Entropy` | Distribution of modified code across each file | Changes with high entropy are more likely to be defect-prone, because a developer has to recall and track large numbers of scattered changes. Scattered changes are more likely to introduce defects |

How the path is split: for `org.eclipse.jdt.core/jdom/org/eclipse/jdt/core/dom/Node.java`, the subsystem is `org.eclipse.jdt.core`, the directory is `org.eclipse.jdt.core/jdom/.../dom`, and the file is the full path. Entropy is normalised by the maximum entropy `log2 n`, where `n` is the number of files in the change, so that changes touching different numbers of files can be compared.

## 5.2 Size — how big the change is

| Metric | What it means | Why |
|---|---|---|
| `LA` | Lines of code added | The more lines added, the more likely a defect is introduced. Relative code churn measures are good indicators of defective modules |
| `LD` | Lines of code deleted | The more lines deleted, the higher the chance of a defect |
| `LT` | Lines of code in a file before the change | The larger a file, the more likely a change introduces a defect. Larger modules contribute more defects |
| `Churn` | `LA + LD`, the total size of the change | Used as the standard measure of the effort needed to review a change |

## 5.3 Purpose — what the change is for

| Metric | What it means | Why |
|---|---|---|
| `FIX` | Whether the change is a defect fix | Fixing a defect means an error was made earlier, so this may indicate an area where errors are more likely. Changes that fix defects are more likely to introduce defects than changes adding new functionality |

How it is detected: commit messages are scanned for keywords such as "bug", "fix", "defect", "patch", and for defect identification numbers.

## 5.4 History — what happened to these files before

| Metric | What it means | Why |
|---|---|---|
| `NDEV` | Number of developers who changed the modified files | The larger the NDEV, the more likely a defect is introduced, because files revised by many developers contain different design thoughts and coding styles. Files previously touched by more developers contain more defects |
| `AGE` | Average time interval between the last change and the current change | The **lower** the AGE, that is the more recent the last change, the more likely a defect is introduced. More recent changes contribute more defects than older changes |
| `NUC` | Number of unique changes to the modified files | The larger the NUC, the more likely a defect is introduced, because the developer has to recall and track many previous changes |

## 5.5 Experience — who is making the change

| Metric | What it means | Why |
|---|---|---|
| `EXP` (also `aexp`) | Developer experience, measured as the number of changes the developer made before this one | More experienced developers are less likely to introduce a defect. Programmer experience significantly reduces the likelihood of introducing a defect |
| `REXP` (also `arexp`) | Recent developer experience | A developer who has often modified these files in recent months is less likely to introduce a defect, because they are familiar with recent developments |
| `SEXP` (also `asexp`) | Developer experience on the subsystem | Developers familiar with the subsystems the change touches are less likely to introduce a defect |

## 5.6 Which paper uses which subset

| Paper | Metrics used | Notes |
|---|---|---|
| Fukushima 2014 | All 14, then reduced to 6 | See 5.7 |
| Cabral 2023 | All 14, unchanged | Extracted with the **Commit Guru** tool. No removal, no normalisation, no derived features |
| Zeng 2021 | All 14, in Table 7 | Used as the `LR-JIT` baseline. Also tested one model per single metric |
| JITBot 2020 | Table 1 prints only 8: NS, ND, NF, Entropy, LA, LD, LT, FIX | But the LIME explanation screenshots also show SEXP, REXP, EXP, NDEV, AGE, NUC. So the deployed model appears to use the fuller set. Data comes from the **CommitGuru** API |
| JITGNN 2024 | Table 1 prints 12: la, ld, nf, nd, ns, ent, ndev, age, nuc, aexp, arexp, asexp | `lt` and `fix` are missing from the printed table, although the text claims 14 |
| ApacheJIT 2022 | 13 columns, listed in prose with no definitions | change date, lines added, lines deleted, files touched, directories touched, subsystems touched, change entropy, distinct developers, average time from last change, unique changes in files, author experience, author recent experience, author subsystem experience |

## 5.7 Removal and derivation in Fukushima 2014

This is the clearest worked example of feature cleaning in the whole set.

**Step 1 — cross-project removal.** Six metrics were removed because they are project-specific and cannot be measured for a project that has no change history yet: `NDEV`, `AGE`, `NUC`, `EXP`, `REXP`, `SEXP`.

**Step 2 — collinearity removal at Spearman rho above 0.8.**

| Problem | Action |
|---|---|
| `NS` and `ND` are highly correlated | Keep `NS`, drop `ND` |
| `LA` and `LD` are highly correlated | Replace both by relative churn `(LA + LD) / LT` |
| `LT` is highly correlated with `NF` | Replace by `LT / NF` |

**Final set of 6:** `NS`, `NF`, `Entropy`, `(LA + LD) / LT`, `LT / NF`, `FIX`.

The paper removed features by hand rather than using stepwise selection, because an automatic method may discard a fundamental metric such as `NF` in favour of a non-fundamental one such as `NS`.

Zhao 2023 reports the same removal decision from the other direction: Kamei et al. and Fukushima et al. found `NF` and `ND` highly correlated and removed `ND`, because prior studies have examined the relationship between `NF` and software defects. In other words, **keep the metric that is easier to interpret**.

## 5.8 Extra information you should know

- **Zeng 2021 tested every metric on its own.** `LA` alone gives a mean AUC of **0.7236**, which is slightly higher than all 14 metrics together (**0.7212**). Per project with `LA` only: QT 0.7343, OpenStack 0.7465, Go 0.7145, against 0.6872, 0.7247 and 0.6842 with all metrics. Their `LApredict` model is just `LA` plus logistic regression.
- **`NUC` does not transfer.** Within-project AUC 0.6214, cross-project AUC 0.4783. It is the least stable metric across projects.
- **Cabral 2023 shows the metrics drift over time.** As a project matures, `EXP`, `NDEV` and `NUC` all grow steadily, so a threshold learned early becomes meaningless later. Two learned rules that later failed badly:
  - Camel: `EXP <= 677.31 AND ND > 1.18 AND NDEV <= 10.27 AND REXP <= 960.1` → defect-inducing. Later 83.5% false alarms.
  - Tomcat: `NDEV > 3.1 AND LD <= 2679.4 AND ND > 1.82 AND LA <= 2062 AND NDEV <= 8.91` → defect-inducing. Later 85.6% false alarms.
- Cabral 2023 also quotes Catolino et al.: **`LA`, `LD`, `ND`, `NF`, `NUC` and `NDEV`** contribute most to identifying defect-inducing changes in mobile projects.
- **JITGNN 2024 ablation:** removing the commit metrics drops AUC from 0.79 to 0.76 on OpenStack v2 and from 0.81 to 0.80 on ApacheJIT. So the metrics still add value even when a graph model reads the code.
- Zhao 2023 warns that class rebalancing (for example SMOTE) can **shift the ranking of the most important metrics**, so if we want honest explanations we must be careful about where we rebalance.
- Zhao 2023 also warns that the most important metric of a merged cross-project model agrees with only **55%** of the individual projects' local models.

---

# 6. Zhao 2023 — the seven feature categories beyond Kamei

The survey groups all Just-In-Time features into 12 categories. Categories 1 to 5 are the Kamei set explained above. These are the other seven.

| Category | What it means | Why it is used | Source study named by the survey |
|---|---|---|---|
| **Code Churn** | The size of a code change | Used as the effort measure. `Churn = LA + LD` is the standard definition of the review effort of a change | Liu et al. |
| **Change Context** | Lines of code that surround the changed lines | The code around a change carries information that the changed lines alone do not | Kondo et al. |
| **Indentation** | Number of indentations of a change | Indentation is a cheap proxy for nesting depth and structural complexity | Kondo et al. |
| **File-Level Process Metrics** | File-level change characteristics | Moves the prediction to a finer granularity than the whole commit | Pascarella et al. |
| **Commit Message** | Bag-of-words of the message, message length, message content features, and a metric for the level of detail in the message | Adding a commit-message detail metric significantly improved AUC-ROC and the explanatory power of a model built on change metrics. Deep models also improved when commit messages were added | Tan et al., Barnett et al. |
| **ITS features** | Human discussion: code reviews, issue reports, change requests, discussions. Also metadata such as issue type and issue creation time | Models built on these features **in addition to** change metrics outperform models using change metrics alone | Tourani and Adams, Tessema and Abebe |
| **Static Analysis** | Static program analysis warning messages, and warning density, which is the number of warnings divided by the product size | These features are **among the top 10 most important features for defect prediction** | Trautsch et al. |

## 6.1 Extra information you should know

- **The detailed metric list for each of the 12 categories is in the survey's online supplement, not in the PDF.** If we want the full per-category list we have to fetch that supplement.
- Two practical caveats the survey raises about ITS features: many changesets have no matching issue report, and linking issue data to changesets is hard.
- Caveat on static analysis: a full static analysis is slow on a large code base, and would have to be run for every changeset. The survey suggests a partial, lightweight analysis instead.
- Preprocessing order recommended by the survey: **de-skew first, then remove correlated features**. De-skewing options are `ln(x + 1)`, z-score, or min-max. There is no strong evidence that one is better than the others.
- Effort-aware scores built from these metrics (Table 6 of the survey): `Y(c)/Churn(c)` (EALR, DEJIT), `Σ p_i(c)/Churn(c)` (EATT), `1/Churn(c)` (CCUM), `P(c)/LT(c)` (CBS+), `LT(c)` (CBS), `Σ b_i(c)/LT(c)` (TLEL), `LT(c)` or `AGE(c)` ascending (Yang et al.), `P(c)` (Deeper).
- Very simple metrics work surprisingly well for effort-aware ranking: `LT`, `AGE`, `NUC` and `Entropy` used alone can sometimes beat the supervised EALR model. The reason is that smaller modules are proportionally more defect-prone, so inspecting them first pays off.
- The survey's strongest quantitative finding is about the **project**, not a feature: F1 correlates with the ratio of defective changes at Spearman **0.986** (p = 0.000), and negatively with the number of changes at **-0.886** (p = 0.019). Change size and developers per file were not significant.

---

# 7. JITLine 2021 — code token features

**What the paper does.** It predicts defect-introducing commits and also ranks the individual lines inside a commit. It is the closest existing system to what we want to build, because it is accurate, fast, and explains itself at line level using LIME.

## 7.1 The features

JITLine joins two things:

1. **Bag-of-Tokens of the changed code.** The frequency of each code token in a commit.
2. **Commit-level metrics of McIntosh and Kamei.** The paper does **not** print these metric names. It says "the details of commit-level metrics are provided in the replication package". If we need the exact names we must download the Zenodo package (DOI 10.5281/zenodo.4433498).

## 7.2 How the Bag-of-Tokens is built — the exact recipe

This is the only paper in the set that fully specifies its tokenisation, so it is worth copying.

- Break each changed line into separate tokens.
- Parse the removed lines and the added lines into a sequence of tokens.
- Apply regular expressions to remove **non-alphanumeric characters**, for example semicolon `;` and equals sign `=`. The reason given: removing these characters stops the analysed tokens from being artificially repetitive.
- Replace numeric literals with `<NUM>` and string literals with `<STR>`, to reduce the vocabulary size.
- Extract token frequencies with `CountVectorizer` from scikit-learn.
- Do **not** lowercase, do **not** stem, do **not** lemmatise. The reason given: the studied languages are case-sensitive, and stemming would discard the meaning of code tokens.

Observed vocabulary sizes: OpenStack 32,000 unique tokens, Qt 81,000. The paper notes that Logistic Regression, kNN and SVM could not be trained on Qt because the feature space was too large.

Note: JITLine uses **only code tokens**. The commit message is not an input.

## 7.3 How the explanation works

- LIME is applied to each predicted commit. LIME returns an importance score between -1 and 1 for every token.
- The risk of a line is the **sum of the LIME importance scores of the tokens on that line**.
- Defect density is the predicted probability divided by the number of changed lines, used to rank commits by effort.

## 7.4 Extra information you should know

- Class imbalance is handled with SMOTE, whose `k` is tuned by Differential Evolution (search range 1 to 20, population 10, mutation 0.7, crossover 0.3, fitness is AUC).
- The classifier is a Random Forest with 300 trees. The paper says the result is not sensitive to the number of trees between 50 and 1,000.
- Important dataset statistic: only about **51% to 53% of the changed lines in a defective commit are actually defective**. This is the whole reason line-level ranking matters, and it is a strong argument for the explanation part of our project.
- The replication finding: CC2Vec needs the unlabelled test set during training. When that is removed, its F-measure drops by 38.5% and 45.7%, and its false alarm rate rises to 0.87 and 0.63.

---

# 8. Zeng 2021 and Guo 2024 — commit text inputs

## 8.1 Zeng 2021

**Inputs studied:**

| Input name | What it is |
|---|---|
| `CC2Vec_Code` | The CC2Vec code-change vector |
| `DeepJIT_Code` | The DeepJIT code-change vector |
| `DeepJIT_Msg` | The DeepJIT commit-message vector |

**The important discovery.** The published DeepJIT and CC2Vec code actually abstracts each changed file into the literal label `added_code removed_code`, with a maximum of 10 labels per commit. That means the "code change" input is effectively just **the number of changed files**. The paper shows a real record where the code change field is an array of seven identical `"added _ code removed _ code"` strings.

**Ablation results:**

| Input | QT | OpenStack | Mean |
|---|---|---|---|
| `CC2Vec_Code` alone | 0.4881 | 0.4849 | **0.4865** |
| `DeepJIT_Msg` alone | 0.7044 | 0.6833 | 0.6938 |
| `DeepJIT_Code` alone | 0.7126 | 0.7194 | 0.7160 |

`CC2Vec_Code` alone scores below random. The DeepJIT representations contribute more than the CC2Vec ones.

**Commit message words that matter.** Using Grad-CAM, the highest-contributing words were `task-number`, `fix`, `bug`, `failures` in QT, and `failures`, `resolves`, `fail`, `bugs` in OpenStack. This tells us the commit message carries real risk signal.

## 8.2 Guo 2024

**Inputs:** commit code and commit message only. There are **no hand-crafted features at all**.

- Each commit code input contains **four commit files**.
- Both inputs are truncated to **512 tokens**, the BERT input limit. The paper admits this loses information.
- The models are RoBERTa and CodeBERT, 12 stacked transformer encoder layers.

**What the paper tests, and why it is useful to us.** It compares four "feature extractor" networks placed on top of the encoder: FCN, CNN, LSTM, Transformer.

| Extractor | RoBERTaJIT mean AUC / F1 | CodeBERTJIT mean AUC / F1 |
|---|---|---|
| FCN | **0.73 / 0.38** | **0.75 / 0.49** |
| CNN | 0.73 / 0.37 | 0.74 / 0.49 |
| LSTM | 0.71 / 0.35 | 0.73 / 0.49 |
| Transformer | 0.71 / 0.34 | 0.71 / 0.45 |

The finding, in the paper's words: "Complex feature extractor will lead to poor model effectiveness."

**Other findings:** the **first encoder layer matters most** (freezing it drops mean F1 from 0.47 to 0.42 in RoBERTaJIT and 0.48 to 0.46 in CodeBERTJIT; freezing more layers changes almost nothing). AdamW with weight decay gives a small gain.

**A warning we must take seriously.** In Guo's comparison, `LApredict` reaches a competitive mean AUC of 0.72 but a mean F1 of only **0.13**, and F1 of **0** on QT. A single-feature model can rank well and still classify badly. So we should never judge a PR risk model on AUC alone.

---

# 9. JITGNN 2024 — Abstract Syntax Tree node features

**What the paper does.** It tests whether adding the structure of the changed code improves Just-In-Time prediction. The answer is no: it reaches the same AUC as JITLine.

## 9.1 Node features

| Feature | What it means | Why |
|---|---|---|
| **node tokens** | The node type, plus the node value when one exists, forming a text string. Examples: `NumberLiteral: 5`, `SimpleName: ticket`, `Modifier: static`, `QualifiedName: TimeUnit.MILLIS` | It gives the model the identity of each syntax element |
| **node change status** | 1 if the node was changed, 0 otherwise | It tells the model which part of the tree the commit actually touched |

**Encoding:** simple bag-of-words, concatenated with the change-status flag. The authors explicitly tried code2vec and CodeBERT embeddings and report that they **did not contribute positively**, while bag-of-words worked well. Vocabulary capped at the 100,000 most frequent tokens for ApacheJIT.

## 9.2 Graph-level embeddings

| Name | What it is |
|---|---|
| Change subtree | The nodes GumTreeDiff marks as changed, plus their parents, children and siblings |
| Pre-change subtree embedding | Weighted average of node embeddings from the pre-change graph, via an attention layer |
| Post-change subtree embedding | The same for the post-change graph |
| Program change embedding | The output of a Neural Tensor Network comparing the two |

The final vector is the program change embedding concatenated with the normalised commit-metric vector, then a feed-forward network with a Sigmoid.

## 9.3 The commit metrics it adds

`la`, `ld`, `nf`, `nd`, `ns`, `ent`, `ndev`, `age`, `nuc`, `aexp`, `arexp`, `asexp`. These are the Kamei metrics under different spelling. See Section 5.

## 9.4 Extra information you should know

- **Ablation:** removing the commit metrics drops AUC from 0.79 to 0.76 (OpenStack v2) and 0.81 to 0.80 (ApacheJIT). The metrics still help.
- **Token abstraction hurts most.** The "Special Token" variant, which replaces strings with `<STR>`, numbers with `<NUM>` and arithmetic operations with `<OPE>`, drops AUC to 0.70 and 0.75. This is the opposite of what JITLine found useful, and is worth noting: JITLine only abstracts literals, JITGNN abstracted more.
- **SMOTE moves the threshold, not the ranking.** Without SMOTE, F1 falls by 0.09 and recall by 0.32, while AUC barely moves.
- Cross-language transfer fails: training on Java and testing on Python gives AUC 0.65, F1 0.13.
- The authors explicitly recommend **LIME or PyExplainer** as future work, because their model cannot tell a developer which feature caused the prediction. That is the exact gap our project fills.
- JITGNN uses **no** pull request context: no PR title, no PR description, no commit message.

---

# 10. Xu 2021 — code concept and project context features

**What the paper does.** It represents a defect as a pruned Abstract Syntax Tree subtree plus "code concept" features, and classifies with a Graph Neural Network. It also releases the GHPR dataset, mined from GitHub pull requests.

## 10.1 Node attributes

| Attribute | What it means | Why |
|---|---|---|
| Node type | One of **88 Java AST node types** (such as MethodInvocation, IfStatement, SimpleName), mapped to a unique integer | Text cannot be given to the model directly, so a mapping encoder converts each type into an identifier |
| Changed / unchanged flag | Whether GumTree's tree edit distance marks the node as mismatched | It marks which nodes the fix touched |
| Code concept vector | The LDA topic vector of the module, shared by every node in the graph | It gives the model the meaning of the code, not only its shape |

Pruning uses the **Louvain community detection algorithm** to keep the changed nodes and the nodes closely connected to them.

## 10.2 Semantic parts extracted from the source code

The paper gives the exact AST path used to find each one.

| Data | AST path regulation |
|---|---|
| class name | CompilationUnit-TypeDeclaration-SimpleName |
| member variable type | CompilationUnit-TypeDeclaration-FieldDeclaration-VariableDeclarationFragment-SimpleType-SimpleName |
| member variable name | CompilationUnit-TypeDeclaration-FieldDeclaration-VariableDeclarationFragment-SimpleName |
| method name | MethodDeclaration-SimpleName |
| formal parameter type | MethodDeclaration-SingleVariableDeclaration-SimpleType-SimpleName |
| formal parameter name | MethodDeclaration-SingleVariableDeclaration-SimpleName |
| method return type | MethodDeclaration-SimpleType-SimpleName |
| variable name | VariableDeclarationStatement-VariableDeclarationFragment-SimpleName |

Names are split by CamelCase (`GetRequestToken` becomes `Get`, `Request`, `Token`). Stop words and programming keywords such as `main` and `args` are filtered out.

## 10.3 Project and pull request context fields (GHPR dataset)

**This is the only paper in the set that feeds pull request text into the model.** All 16 fields:

| Field | What it means |
|---|---|
| `PROJECT_NAME` | The name of the project |
| `PROJECT_OWNER` | The owner of the project |
| `PROJECT_DESCRIPTION` | The description of the project provided by the owner |
| `PROJECT_LABEL` | The label of the project provided by the owner |
| `PROJECT_LANGUAGE` | The programming language of the project |
| `SHA_FIXED` | The ID of the version after the defect was fixed |
| `SHA_BUG` | The ID of the version before the defect was fixed |
| `DIFF_CODE` | The defect-related code recognised from the content of the fixed file |
| `COMMIT_DESCRIPTION` | The description of the commit in the defect-related pull request |
| `COMMIT_TIME` | The time of the commit in the defect-related pull request |
| `OLD_CONTENT` | The content of the file before the defect was fixed |
| `NEW_CONTENT` | The content of the file after the defect was fixed |
| `OLD_PATH` | The old path of the changed files |
| `NEW_PATH` | The new path of the changed files |
| `PR_TITLE` | The title of the defect-related pull request |
| `PR_DESCRIPTION` | The description of the defect-related pull request |

## 10.4 How the concept features are built

The semantic parts (10.2) and the context parts (10.3) are merged into one document, then:

1. LDA (scikit-learn, online variational Bayes) extracts the topic. The number of topics is set to one per defective module. The top α highest-probability words represent the code concepts.
2. word2vec maps each topic word to a β-dimensional vector. The concept matrix `M` is α × β.
3. The concept feature vector is the column mean: `F = (1/α) Σ M`.
4. The same topic vector is attached to **every node** in the graph, because it describes the whole module.

## 10.5 Baseline feature set

21 static file-level metrics computed by the `ck` tool. The paper never names all 21. It says they are the **CK metrics** plus the **number of methods**, the **number of fields**, the **quantity of returns** and the **quantity of loops**.

## 10.6 Extra information you should know — this is the key ablation for us

Topic dimension 0 means no code concepts at all.

| Topic dimension | GIN | GCN | SGC | SAGE | GAT |
|---|---|---|---|---|---|
| 0 (no concepts) | 0.740 | 0.717 | 0.798 | 0.698 | 0.750 |
| 30 | 0.779 | 0.824 | 0.825 | 0.781 | 0.802 |
| **50** | **0.895** | **0.925** | **0.929** | 0.786 | **0.853** |
| 70 | 0.770 | 0.821 | 0.803 | 0.717 | 0.779 |
| 90 | 0.748 | 0.817 | 0.837 | 0.786 | 0.807 |

- Adding code concepts raises SGC from 0.798 to 0.929 and GCN from 0.717 to 0.925.
- The best size is **50 dimensions**. Larger sizes overfit, because the topic dictionary has fewer than 40,000 words.
- Wilcoxon p = 0.016, Cliff's delta 0.92, which is a large effect.
- **This means the pull request title and description, together with project information, add real predictive power on top of the code itself.** That directly supports using PR text in our model.
- Dataset collection rules: Java projects with at least 1,000 forks, pull requests in English, matched by regular expressions covering "bug", "defect" or "fix", closed and merged into master, and only **single-point defects** where one class file changed.

---

# 11. IVDetect 2021 — statement level features

**What the paper does.** It detects vulnerabilities and points to the specific statements responsible, by classifying a Program Dependence Graph with a Feature-Attention GCN and then running GNNExplainer on it. It is the best worked example of a feature set plus a graph model plus an explanation method in one pipeline.

## 11.1 The five statement features

The unit is a statement, which is a node in the Program Dependence Graph.

| # | Feature | What it means | How it is encoded |
|---|---|---|---|
| F1 | Sequence of sub-tokens of a statement | Tokenise the statement and keep only variable, method and class names. Split names by CamelCase or Hungarian convention. Remove one-character sub-tokens to avoid noise | GloVe for token vectors, then a GRU to summarise the sequence |
| F2 | Code structure of a statement | The AST sub-tree of that statement | Tree-LSTM |
| F3 | Variables and types | The names of the variables and their **static types** at that location, broken into sub-tokens. Example: variable `s_cmd` with static type `cross_ec_command` | GloVe plus GRU, applied separately to names and to types |
| F4 | Data-dependency context | The statements that have a data dependency with the current statement | GloVe plus GRU, with zero padding and a masking layer so the model skips the trailing zeros |
| F5 | Control-dependency context | The statements that have a control dependency with the current statement | Same as F4 |

An attention-based bidirectional GRU then learns a weight for each feature and combines them.

## 11.2 Why these features

The reasoning is that a vulnerable statement is rarely vulnerable on its own. Its danger comes from what feeds it (data dependency) and from what guards it (control dependency). The paper's conclusion after the ablation confirms this: "vulnerable code often involves the statements with control and/or data dependencies".

## 11.3 Extra information you should know — the ablation

Features are added one at a time. ST = sequence of tokens, SST = sequence of sub-tokens, AST = sub-AST, Var = variables, CD = control dependencies, DD = data dependencies.

| | ST | +SST | +AST | +Var | +CD | +DD (full) |
|---|---|---|---|---|---|---|
| nDCG@20 | 0.26 | 0.27 | 0.29 | 0.37 | 0.44 | **0.46** |
| MAP@20 | 0.09 | 0.11 | 0.13 | 0.19 | 0.26 | **0.28** |
| First rank @20 | 14 | 12 | 11 | 7 | 5 | **4** |
| Average rank @20 | 19.5 | 15 | 13.5 | 12.5 | 11.2 | **10.4** |
| AUC | 0.75 | 0.76 | 0.77 | 0.83 | 0.85 | **0.90** |

Reading of the table:

- **Tokens and AST alone are weak.** With tokens only, the first correct hit is at rank 14, and nDCG and MAP at the top 1, 5 and 10 are all zero. Adding the AST still leaves them at zero.
- **Variables and types give the first big jump.** First rank goes from 11 to 7. nDCG and MAP improve by 27.6% and 46.2% at the top 20. nDCG@10 and MAP@10 rise from 0 to 0.33 and 0.18.
- **Control dependencies give the next big jump.** First rank from 7 to 5, nDCG and MAP up 18.9% and 36.8%.
- **Data dependencies add a smaller final gain.** First rank from 5 to 4.
- In one worked example the candidate rank improved from 140 to 19 as features were added, with control dependencies alone worth **29 rank positions**.

Other points:

- The explanation is evaluated properly: accuracy is the fraction of cases where the explanation subgraph overlaps a real fix statement. With the top 5 statements, GNNExplainer reaches **0.67**, against 0.59 for attention and 0.59 for gradient. Mean first rank 3.5, against 4.8 and 4.2. **We should copy this evaluation design for our own explanations.**
- Even with only 60% of the training data, the model still beat every baseline trained on the full data.
- Cost: prediction takes 1 to 2 seconds per method, but generating the interpretation subgraphs for a whole dataset took 2 to 9 days.
- Limitations stated: it does not generalise to unseen vulnerability types; some statements are wrongly included only because they share a dependency with a truly vulnerable statement; it is evaluated only on C and C++.

---

# 12. Dataset papers — what they give us instead of features

## 12.1 ApacheJIT 2022

It contains no feature table. It ships the 13 Kamei-style metric columns with no definitions, pointing to Kamei et al. for those. Its value to us is the **labelling pipeline and the filters**, which decide how clean our target variable is.

Filters applied, with the number of commits each removed:

| Filter | Removed |
|---|---|
| Pairs where the bug-inducing commit date is after the issue report date | 5,048 |
| Suspicious fixing commits, where fixcount is above mean + standard deviation | 12,165 |
| Suspicious bug-inducing commits, where bugcount is above mean + standard deviation | 1,257 |
| Commits touching more than 100 files or more than 10,000 lines | 890 |
| Non-Java commits | 10,251 |
| AST-trivial changes, detected with GumTreeDiff | 274 |
| **Total** | **29,885** |

Result: 28,239 bug-inducing and 78,435 clean commits, 106,674 in total, 14 Apache Java projects. Tools used: PyDriller for SZZ, `git annotate`, the GitHub REST API, GumTreeDiff.

Stated limitation: it covers only intrinsic bugs. SZZ cannot find extrinsic bugs, which are caused by external factors such as an API change.

## 12.2 Defectors 2023

Also a dataset paper with no features and no model. Its value is that it is **Python**, and that it carries **line-level labels**, which makes it suitable for the explanation part of our project.

The dataset columns:

| Name | Type | Description |
|---|---|---|
| `datetime` | DateTime | Date and time with timezone from the committer |
| `commit` | string | Hash of the commit |
| `repo` | string | Name of the project repository |
| `filepath` | string | Path of a changed file in the commit |
| `content` | string | For Just-In-Time prediction, the commit diff. For file-level prediction, the content of the file after the commit |
| `methods` | list of string | Names of the methods in `filepath` that were changed in `commit` |
| `induce_bug` | list of int | Line numbers of the buggy code segment |

Its five noise filters:

1. Discard bug-inducing commits linked to more than **14** bug-fixing commits.
2. Discard bug-inducing commits with a fixer-count higher than **7**.
3. Discard commits with more than **1,000 changed lines** or more than **100 files**.
4. Discard commits that do not modify any Python file.
5. Discard trivial changes, found by comparing the AST before and after the commit.

Size: 213,419 instances, 93,668 defective (44%) and 119,751 defect-free (56%), 24 projects across 18 domains. The training split is balanced to about 1:1, while the validation and test splits keep the real distribution, which is about 7% defective files and 4% defective lines.

An important difference from other datasets: bug-fixing pull requests are found through **developer-assigned labels**, not through keyword matching on commit messages.

---

# 13. Cross-reference: features that appear in more than one paper

| Feature | Papers | Note |
|---|---|---|
| `prev_pullreqs` | Gousios 2014, Zhang 2023 | Same definition in both |
| `requester_succ_rate` | Gousios 2014, Zhang 2023 | Same definition. Zhang found it correlated with `core_member` and dropped it in favour of `core_member` |
| `sloc` | Gousios 2014, Zhang 2023 | Same |
| `team_size` | Gousios 2014, Zhang 2023 | Same |
| `perc_external_contribs` | Gousios 2014, Zhang 2023 | Gousios prints it `perc_ext_contribs` |
| `test_lines_per_kloc` | Gousios 2014, Zhang 2023 | Both kept it over `test_cases_per_kloc` and `asserts_per_kloc` |
| `test_cases_per_kloc`, `asserts_per_kloc` | Gousios 2014 (dropped), Zhang 2023 (dropped) | Both dropped them for correlation with `test_lines_per_kloc` |
| `commits_on_files_touched` | Gousios 2014, Zhang 2023 | **Grouped differently.** Gousios puts it under project characteristics, Zhang under pull request characteristics. Gousios found it the single most important feature for the merge decision; Zhang found its importance fell to almost zero as projects matured |
| `num_commits` | Gousios 2014, Zhang 2023 | Same |
| `src_churn` | Gousios 2014, Zhang 2023 | Same |
| `test_churn` | Gousios 2014, Zhang 2023 | Same |
| `files_changed` | Gousios 2014, Zhang 2023 | Same |
| `num_comments` | Gousios 2014, Zhang 2023 | Same |
| `num_participants` | Gousios 2014, Zhang 2023 | Same |
| `conflict` / `comment_conflict` | Gousios 2014, Zhang 2023 | Same idea, different name |
| `followers`, `stars` | Gousios 2014 (dropped), Zhang 2023 (kept) | Gousios dropped them because they cannot be computed at pull request time. Zhang kept them |
| `core_member` / `main_team_member` | Gousios 2014, Zhang 2023, Li 2017 (`Core_team`) | All three use the core-versus-external distinction |
| `NS`, `ND`, `NF`, `Entropy`, `LA`, `LD`, `LT`, `FIX` | Fukushima 2014, Cabral 2023, Zeng 2021, JITBot 2020, Zhao 2023, JITGNN 2024 (except `LT` and `FIX`), ApacheJIT 2022 | The Kamei core. Definitions agree across all of them |
| `NDEV`, `AGE`, `NUC` | Fukushima 2014 (dropped for cross-project), Cabral 2023, Zeng 2021, JITGNN 2024, ApacheJIT 2022, Zhao 2023 | Same |
| `EXP`, `REXP`, `SEXP` | Fukushima 2014 (dropped for cross-project), Cabral 2023, Zeng 2021, JITGNN 2024 (`aexp`, `arexp`, `asexp`), ApacheJIT 2022, Zhao 2023, JITBot 2020 (in the explanations) | Same |
| `Churn` = `LA + LD` | Zhao 2023, JITLine 2021 | Used as the effort measure |
| `<NUM>`, `<STR>` placeholders | JITLine 2021, JITGNN 2024 (which adds `<OPE>`) | JITLine found them useful, JITGNN found heavier abstraction harmful |
| Commit message as an input | Zeng 2021, Guo 2024, Zhao 2023 (category 10) | All three report it carries real signal |
| Pull request title and description as an input | Xu 2021 | Only Xu feeds them into the model. Zhang 2023 uses `description_length` only |
| AST structure | JITGNN 2024, Xu 2021, IVDetect 2021 | JITGNN found it does not help for Just-In-Time prediction. Xu and IVDetect found it does help in their settings |

---

# 14. Practical notes before we pick our feature set

1. **Match the feature to the target.** Static analysis violations fail completely for pull request acceptance (Lenarduzzi 2021) but are in the top 10 for defect prediction (Trautsch, via Zhao 2023). Acceptance and defect risk are different problems.
2. **Decide when the model runs.** Many of the strongest acceptance factors (`lifetime_minutes`, `has_comments`, `num_comments`, `ci_failed_perc`) are only known after review. If our tool must score a pull request the moment it opens, we can only use the features that Gousios kept for that case, plus the author and project history.
3. **Expect drift.** Cabral 2023 shows `EXP`, `NDEV` and `NUC` grow steadily as a project matures, so thresholds go stale. Zhang 2023 shows `commits_on_files_touched` lost all its importance over time. A model trained on old data will quietly decay.
4. **Simple beats complex more often than expected.** `LA` alone beats all 14 Kamei metrics on AUC (Zeng 2021). A fully connected network beats a Transformer as a feature extractor (Guo 2024). Bag-of-words beats CodeBERT for AST node tokens (JITGNN 2024). Bag-of-tokens plus a Random Forest beats deep learning (JITLine 2021).
5. **Do not judge by AUC alone.** `LApredict` has AUC 0.72 and F1 0.13 (Guo 2024). Report F1, MCC and the effort-aware metrics (Popt, Recall@20%, PCI@20, IFA) as well.
6. **Rebalancing changes explanations.** SMOTE moves the decision threshold much more than the ranking (JITGNN 2024), and balancing can shift which metrics look most important (Lin et al., via Zhao 2023). If explanation quality is our contribution, this needs care.
7. **Two feature lists are hidden in replication packages, not in the papers.** JITLine's commit-level metric names (Zenodo DOI 10.5281/zenodo.4433498) and Zhao's per-category metric lists (the survey's online supplement). If we want them, we have to fetch them.
