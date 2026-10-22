# Glossary for comments

Copy these definitions into a comment's **Terms used** section when you use the term. Add new ones
here when you write a definition that others will need again.

| Term | Plain definition |
|---|---|
| AST (abstract syntax tree) | The tree a parser builds from source code. Each node is a piece of syntax such as a method, an `if` or an identifier. |
| Node kind | The type of an AST node, such as `if_statement` or `identifier`. |
| Named and anonymous nodes | In tree-sitter, named nodes are meaningful syntax (`identifier`, `binary_expression`). Anonymous nodes are punctuation, keywords and operators such as `<`, `==` or `public`. |
| tree-sitter | The parser library this project uses to turn Java into ASTs. |
| Edit script | The list of changes (insert, delete, update, move) that turns the old tree into the new one. |
| GumTree | A well-known algorithm for computing an edit script between two ASTs. `ast_pipeline/diff.py` follows its approach. |
| Merge base | The newest commit that two branches have in common. |
| PR head | The latest commit on the pull request's branch. |
| Real (true) merge commit | A commit with two parents, created by "Create a merge commit". Squash and rebase merges do not create one. |
| Squash merge | All PR commits combined into one new commit on the main branch. The original PR commits are not on the main branch. |
| First parent (`M^1`) | For a merge commit, the branch that was merged into. |
| Pull ref (`refs/pull/N/head`) | Where GitHub keeps each PR's head commit, even for PRs from forks. |
| Blob | Git's stored copy of one file's content at one point in history. |
| SZZ | The algorithm that finds which earlier commits introduced a bug, used here to label risky PRs. |
| Heterogeneous graph | A graph with more than one type of node and edge. |
| Feature vector | The list of numbers that describes one node to the model. Column order must never change. |
| Embedding | A learned vector for a category, looked up by an integer id. If the ids shift, every row silently means something else. |
| lizard | The tool used to measure per-method complexity. |
| Cyclomatic complexity | The number of independent paths through a method. More branches means a higher number. |
| NLOC | Lines of code in a method, not counting blank lines and comments. |
| `lru_cache` | A Python decorator that remembers function results. On a method it also remembers `self`, which keeps the object alive. |
| HTTP 422 | GitHub's "cannot process this" error. For reviews it usually means a comment points at a line not in the diff. |
