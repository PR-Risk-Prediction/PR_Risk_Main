# Phases 2 and 3: Triage, review and reproduce

Read this before you start reading the PR's code. It says where to spend effort, what to hunt for,
and what counts as evidence.

## Contents

1. Triage and plan
2. Treat every docstring as a claim to test
3. What to hunt for
4. Reproduce, and keep the evidence
5. What not to post

---

## 1. Triage and plan

1. List the changed files: `git diff --stat <base>...<head>`.
2. Sort them into groups and decide where effort goes.

| Group | Effort | Typical content |
|---|---|---|
| New modules | Most. Read every line at the head revision, not just the hunks. | New pipeline packages, new encoders |
| Fixes to existing files | Medium. Check the stated justification, and look for callers that still assume the old behaviour. | Bug fixes referenced in `KNOWN_ISSUES.md` |
| Tools and scripts | Medium. Focus on failure handling and on what they claim to measure. | `tools/*.py` |
| Docs moves and renames | Low. Skim. Check that code still points at the new paths. | `docs/**` |

3. Read the PR description and any design document it names (usually under `docs/impl/`). Note
   every **settled decision** it records, so you can check the code matches it. The standing list is
   in [project-context.md](project-context.md).
4. Read `KNOWN_ISSUES.md`. If a finding is already recorded there, reference its number instead of
   presenting it as new.

## 2. Treat every docstring as a claim to test

Much of this project's code was written with heavy AI help. Its docstrings are confident and
internally consistent, which makes them look like evidence. They are not. For each docstring or
comment that explains what code does or why, ask:

1. **Does the code actually do this?**
2. **Does the reasoning hold on its own merits,** however confidently it is written?
3. **Does it agree with the design documents?** A reviewer once called intended behaviour a bug
   because they checked the code but not the design. Check both.

Real examples from the first review, all confident and all false:

| The docstring said | What the code did |
|---|---|
| "A grammar update adds rows rather than renumbering them." | The list is sorted, so any new kind shifts every id after it. |
| "The caller emits zeroed measurements and a flag." | Nothing was zeroed and nothing checked the flag. |
| "Prefers the fetched ref, because a force-push moves the head and the ref follows." | The fetch tool skips refs that already exist, so the ref never follows. |
| "Computed here because the blob is already being fetched, so it costs nothing extra." | It fetched the blob a second time. |

## 3. What to hunt for

Go through this list for every file in the "new modules" and "fixes" groups.

### Correctness on realistic input

- Write tiny fixtures that match real edits: flip an operator (`<` to `<=`, `==` to `!=`), swap two
  statements, delete a statement, rename a method, add an overload, change a type or a modifier.
- For data code, ask which version of the data you get: first commit or last commit, per-commit
  patch or whole-PR patch, current branch tip or the tip when the PR was opened.

### Identity and keys

- Are things keyed by something that is not unique? Method names without parameter types collide for
  overloads and constructors. File paths collide across renames.
- Do two loops that should agree use different matching rules, one by name and one by mapping?

### Contracts between modules

- A flag or field is set in one module. Is it ever read downstream? (`degraded` was set and never
  read.)
- A docstring says "the caller decides". Can the caller actually tell the cases apart?

### Resource lifecycle

- Subprocesses, file handles, database clients: who closes them, and what happens on the error path?
- `functools.lru_cache` on a method stores `self` in a class-level cache, so the object is never
  garbage collected and `__del__` never runs.
- When a long-lived subprocess fails, is the old process killed and waited on, or just forgotten?

### Failure behaviour

Try each of these on purpose:

| Case | What to check |
|---|---|
| Malformed input (unparseable file, empty file) | A crash, silent garbage, or a clear flag? |
| Missing commit or object | A clean, specific exception? |
| Timeout | `subprocess.run(..., timeout=)` raises `TimeoutExpired`. Does anything catch it? |
| Partial read | Does a short read return truncated data as if it were complete? |
| One bad item in a long batch run | Does it end a multi-hour run before the summary is written? |

### Bounds and cutoffs

- What happens just above the cutoff? Run the same edit in a small file and in a file padded past the
  limit, and compare the output.
- Is the fallback flagged, so downstream code and measurement tools can tell?
- How many real inputs reach the limit? Measure it. A limit that 8 of 6,149 files reach is not a High
  finding.
- Measure runtime before claiming a performance problem. Do not raise one you have not measured.

### Feature vectors and fixed column orders

- Do the written keys match the declared column order exactly? Check by running the code.
- Would a renamed key fail loudly, or silently become an all-zero column (for example through
  `.get(name, 0.0)`)?
- Is a categorical id (like `type_id`) fed in as a continuous number?
- Is a flag you think is missing already a model feature somewhere else? Check before saying so.

### Dependencies

- Every new import must be declared in `requirements.txt` or `requirements-graph.txt`, and pinned
  where the output depends on the version.

### Tests

- Are there any? Do they cover the risky paths you found? If not, name the fixtures that would have
  caught the bugs.

## 4. Reproduce, and keep the evidence

- Put every reproduction script in your scratch folder, one per finding where practical.
- Record the exact input, the expected output and the actual output. A short version goes into the
  comment.
- Label each finding with how you know it. The build script enforces the last column.

| Evidence | Header label | Meaning | Allowed for |
|---|---|---|---|
| `reproduced` | ✅ Reproduced | You ran code and saw the problem. | Any severity |
| `read` | 🔍 Read in code, not run | You traced the logic but did not execute it. | Medium and below. For High or Critical, reproduce it or lower it. |
| `question` | ❓ Question | You are not sure. You are asking. | Suggestion |

- Measure the impact as well as the bug. How many PRs, files or projects does it touch in the data
  this project actually trains on? A bug that cannot affect the project being trained on is not
  High, however real it is.

## 5. What not to post

- Formatting, import order, naming taste.
- Anything that reopens a settled decision.
- Performance worries you have not measured.
- Speculation dressed up as a finding.
- Many small nits as separate comments. Put minor items in the "Minor notes" list in the review body.

If a file has nothing serious in it, **say so** in the review body. Do not invent something to fill
the space.
