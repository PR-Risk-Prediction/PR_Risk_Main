"""S10: map the later fixes back to exact lines in each buggy PR's final head.

The SZZ collection says which earlier commit last touched at least one deleted line of a fix. This
script repeats that line-level blame, then follows the same origin line into the frozen PR head. It
does not change MongoDB or the Kafka clone.

Writes one evidence row per PR-head line and fix link, plus one diagnostic row per SZZ link:

    study/data/kafka_damaged_lines.csv.gz
    study/data/kafka_damaged_line_links.csv.gz
    study/data/S10_damaged_lines_check.md

    python study/s10_damaged_lines.py --db-name prrisk_kafka
"""
from __future__ import annotations

import argparse
import difflib
import hashlib
import os
import re
import subprocess
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from pymongo import MongoClient

from common import DATA, KAFKA_DB, MONGO_URI, REPO, load_pr_table, read_csv, write_csv

SHA = re.compile(r"^\^?([0-9a-f]{40}) (\d+) (\d+)(?: (\d+))?$")
HUNK = re.compile(r"^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")
LINK_FIELDS = ("pr_number", "split", "bug_introducing_commit", "bug_fixing_commit", "issue_key",
               "path", "status", "deleted_lines", "blamed_to_bic", "mapped_to_pr_head")
LINE_FIELDS = ("pr_number", "split", "bug_introducing_commit", "bug_fixing_commit", "issue_key",
               "path", "line", "origin_path", "origin_line", "fix_parent_line", "line_sha256")


@dataclass(frozen=True)
class BlameLine:
    commit: str
    origin_line: int
    final_line: int
    origin_path: str
    text: str


def norm(path: str) -> str:
    return (path or "").replace("\\", "/")


def useful(text: str) -> bool:
    """The exact line filter used by PyDriller's native SZZ."""
    line = text.strip()
    return bool(line) and not line.startswith(("//", "#", "/*", "'''", '"""', "*"))


def parse_blame(text: str) -> list[BlameLine]:
    """Parse `git blame --line-porcelain`, including paths before a rename."""
    lines, out, i = text.splitlines(), [], 0
    while i < len(lines):
        match = SHA.match(lines[i])
        if not match:
            i += 1
            continue
        commit, origin, final = match.group(1), int(match.group(2)), int(match.group(3))
        i += 1
        filename, source = "", None
        while i < len(lines) and not SHA.match(lines[i]):
            if lines[i].startswith("filename "):
                filename = lines[i][9:]
            elif lines[i].startswith("\t"):
                source = lines[i][1:]
                i += 1
                break
            i += 1
        if source is not None:
            out.append(BlameLine(commit, origin, final, norm(filename), source))
    return out


def deleted_lines(diff: str) -> dict[int, str]:
    """Old-side line number to deleted text from a zero-context unified diff."""
    deleted, old_line, in_hunk = {}, 0, False
    for line in diff.splitlines():
        match = HUNK.match(line)
        if match:
            old_line, in_hunk = int(match.group(1)), True
            continue
        if not in_hunk:
            continue
        if line.startswith("-") and not line.startswith("---"):
            deleted[old_line] = line[1:]
            old_line += 1
        elif line.startswith("+") and not line.startswith("+++"):
            continue
        elif line.startswith(" "):
            old_line += 1
        elif line.startswith("\\ No newline"):
            continue
        elif line.startswith("diff --git"):
            in_hunk = False
    return deleted


class GitEvidence:
    def __init__(self, repo: Path):
        self.repo = Path(repo).resolve()
        self._commits, self._changes, self._fix_blame = {}, {}, {}
        self._paths, self._files, self._hunks, self._line_maps = {}, {}, {}, {}

    def git(self, *args, check=True) -> str:
        result = subprocess.run(["git", *map(str, args)], cwd=self.repo, capture_output=True, text=True,
                                encoding="utf-8", errors="replace")
        if check and result.returncode:
            message = result.stderr.strip().splitlines()[-1] if result.stderr.strip() else "git failed"
            raise ValueError(message)
        return result.stdout

    def has_commit(self, commit: str) -> bool:
        if commit not in self._commits:
            self._commits[commit] = subprocess.run(
                ["git", "cat-file", "-e", commit], cwd=self.repo,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        return self._commits[commit]

    def changed_paths(self, fix: str) -> dict[str, str]:
        """SZZ's stored path to the path passed to blame at fix^ (renames use the old path)."""
        if fix in self._changes:
            return self._changes[fix]
        mapping = {}
        text = self.git("diff", "--name-status", "-M", f"{fix}^", fix, "--")
        for line in text.splitlines():
            parts = line.split("\t")
            if not parts:
                continue
            status = parts[0]
            if status.startswith("R") and len(parts) == 3:
                mapping[norm(parts[2])] = norm(parts[1])
            elif len(parts) == 2:
                mapping[norm(parts[1])] = norm(parts[1])
        self._changes[fix] = mapping
        return mapping

    def fix_blame(self, fix: str, stored_path: str) -> tuple[dict[int, str], list[BlameLine]] | None:
        key = fix, stored_path
        if key in self._fix_blame:
            return self._fix_blame[key]
        old_path = self.changed_paths(fix).get(stored_path)
        if not old_path:
            self._fix_blame[key] = None
            return None
        diff = self.git("diff", "--unified=0", "--no-ext-diff", "-M", f"{fix}^", fix, "--",
                        old_path, stored_path)
        removed = deleted_lines(diff)
        blame = []
        numbers = sorted(removed)
        if numbers:
            start, end = numbers[0], numbers[-1]
            blame.extend(parse_blame(self.git("blame", "-w", "--line-porcelain",
                                              "-L", f"{start},{end}", f"{fix}^", "--", old_path)))
        self._fix_blame[key] = removed, blame
        return self._fix_blame[key]

    def file_lines(self, commit: str, path: str) -> list[str] | None:
        key = commit, path
        if key not in self._files:
            result = subprocess.run(["git", "show", f"{commit}:{path}"], cwd=self.repo,
                                    capture_output=True, text=True, encoding="utf-8", errors="replace")
            self._files[key] = result.stdout.splitlines() if result.returncode == 0 else None
        return self._files[key]

    def has_path(self, commit: str, path: str) -> bool:
        key = commit, path
        if key not in self._paths:
            self._paths[key] = subprocess.run(
                ["git", "cat-file", "-e", f"{commit}:{path}"], cwd=self.repo,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0
        return self._paths[key]

    def map_line(self, older: str, old_path: str, newer: str, new_path: str,
                 old_line: int) -> int | None:
        """Map one unchanged line between snapshots, including squash-merge PRs.

        Kafka's SZZ BIC is commonly the squash-merge commit, which is not an ancestor of the
        separately fetched GitHub PR head. For the usual same path, zero-context hunks give an
        exact edit map without loading or aligning the rest of the file. Renames use equal blocks.
        """
        if not self.has_path(older, old_path) or not self.has_path(newer, new_path):
            return None
        if old_path == new_path:
            key = older, newer, old_path
            if key not in self._hunks:
                diff = self.git("diff", "--unified=0", "--no-ext-diff", older, newer, "--", old_path)
                self._hunks[key] = [
                    (int(match.group(1)), int(match.group(2) or 1),
                     int(match.group(3)), int(match.group(4) or 1))
                    for line in diff.splitlines() if (match := HUNK.match(line))
                ]
            delta = 0
            for old_start, old_count, _, new_count in self._hunks[key]:
                if old_line < old_start or (old_count == 0 and old_line == old_start):
                    return old_line + delta
                if old_count and old_line < old_start + old_count:
                    return None
                delta += new_count - old_count
            return old_line + delta
        key = older, old_path, newer, new_path
        if key not in self._line_maps:
            before, after = self.file_lines(older, old_path), self.file_lines(newer, new_path)
            mapping = {}
            for match in difflib.SequenceMatcher(None, before, after).get_matching_blocks():
                for offset in range(match.size):
                    mapping[match.a + offset + 1] = match.b + offset + 1
            self._line_maps[key] = mapping
        return self._line_maps[key].get(old_line)

    def line_evidence(self, bic: str, fix: str, stored_path: str, head: str, pr_path: str):
        if not self.has_commit(bic) or not self.has_commit(fix):
            return "commit_missing", 0, [], []
        fixed = self.fix_blame(fix, stored_path)
        if fixed is None:
            return "fix_path_missing", 0, [], []
        removed, blame = fixed
        candidates = [line for line in blame if line.final_line in removed and line.commit == bic
                      and useful(removed[line.final_line])]
        if not removed:
            return "no_deleted_lines", 0, [], []
        if not candidates:
            return "no_bic_lines", len(removed), [], []
        origin_files = {line.origin_path: self.file_lines(bic, line.origin_path) for line in candidates}
        if all(lines is None for lines in origin_files.values()):
            return "bic_path_missing", len(removed), candidates, []
        head_lines = self.file_lines(head, pr_path)
        if head_lines is None:
            return "pr_path_missing", len(removed), candidates, []
        mapped = []
        for line in candidates:
            head_line = self.map_line(bic, line.origin_path, head, pr_path, line.origin_line)
            origin_lines = origin_files[line.origin_path]
            if (head_line is not None and origin_lines is not None
                    and line.origin_line <= len(origin_lines) and head_line <= len(head_lines)
                    and origin_lines[line.origin_line - 1] == head_lines[head_line - 1]):
                mapped.append(BlameLine(line.commit, line.origin_line, head_line, pr_path,
                                        head_lines[head_line - 1]))
        return ("mapped" if mapped else "no_head_mapping"), len(removed), candidates, mapped


def source_tables():
    real = defaultdict(list)
    for row in read_csv(DATA / "kafka_real_change.csv.gz"):
        real[int(row["pr_number"])].append(row)
    damaged = {(int(row["pr_number"]), norm(row["filename"]))
               for row in read_csv(DATA / "kafka_pr_files.csv.gz") if row["damaged"] == "1"}
    return real, damaged


def shown_path(path: Path) -> str:
    """How the committed report names a path: relative to the repository when it is inside it, else by
    its folder name alone, so that no local user folder ends up in the report."""
    path = Path(path).resolve()
    try:
        return path.relative_to(REPO.resolve()).as_posix()
    except ValueError:
        return path.name


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--db-name", default=KAFKA_DB)
    parser.add_argument("--repo", type=Path, default=REPO / "repos/kafka_repo")
    parser.add_argument("--out", type=Path, default=DATA / "kafka_damaged_lines.csv.gz")
    parser.add_argument("--links-out", type=Path, default=DATA / "kafka_damaged_line_links.csv.gz")
    parser.add_argument("--report", type=Path, default=DATA / "S10_damaged_lines_check.md")
    parser.add_argument("--prs", help="optional comma-separated PRs for a diagnostic run")
    parser.add_argument("--workers", type=int, default=min(8, os.cpu_count() or 1),
                        help="parallel read-only Git workers (default: up to 8)")
    args = parser.parse_args()
    if args.workers < 1:
        parser.error("--workers must be at least 1")

    table, (real, s3_damaged) = load_pr_table(), source_tables()
    wanted = set(table) if not args.prs else {int(n) for n in args.prs.split(",")}
    unknown = wanted - set(table)
    if unknown:
        raise SystemExit(f"Unknown PRs: {sorted(unknown)}")
    db = MongoClient(MONGO_URI)[args.db_name]
    if db.SZZ_KAFKA_enhanced.estimated_document_count() == 0 or db.Buggy_PRs_apache_kafka.estimated_document_count() == 0:
        raise SystemExit(f"{args.db_name} has no Kafka SZZ or buggy-PR rows")

    prs_by_bic = defaultdict(set)
    for row in db.Buggy_PRs_apache_kafka.find({"pr_number": {"$in": list(wanted)}},
                                               {"_id": 0, "pr_number": 1, "bug_introducing_commit": 1}):
        n, bic = int(row["pr_number"]), row.get("bug_introducing_commit")
        if bic and table.get(n, {}).get("label") == 1:
            prs_by_bic[bic].add(n)
    links = []
    for row in db.SZZ_KAFKA_enhanced.find({"bug_introducing_commit": {"$in": list(prs_by_bic)}},
                                           {"_id": 0, "bug_introducing_commit": 1, "bug_fixing_commit": 1,
                                            "issue_key": 1, "file_path": 1}):
        for n in prs_by_bic[row["bug_introducing_commit"]]:
            links.append((n, row["bug_introducing_commit"], row["bug_fixing_commit"],
                          row.get("issue_key", ""), norm(row.get("file_path"))))
    links = sorted(set(links))

    real_paths = {n: {norm(row["path"]) for row in rows} for n, rows in real.items()}
    derived_damaged = {(n, path) for n, _, _, _, path in links if path in real_paths.get(n, set())}
    expected_damaged = {(n, path) for n, path in s3_damaged if n in wanted and path in real_paths.get(n, set())}
    s3_only = sorted(expected_damaged - derived_damaged)
    db_only = sorted(derived_damaged - expected_damaged)

    git = GitEvidence(args.repo)
    line_rows, link_rows = [], []
    print(f"Processing {len(links):,} SZZ links for {len(wanted):,} PRs "
          f"with {args.workers} workers", flush=True)

    def process(link):
        n, bic, fix, issue, path = link
        base = {"pr_number": n, "split": table[n]["split"], "bug_introducing_commit": bic,
                "bug_fixing_commit": fix, "issue_key": issue, "path": path}
        if path not in real_paths.get(n, set()):
            return ({**base, "status": "not_real_change", "deleted_lines": 0,
                     "blamed_to_bic": 0, "mapped_to_pr_head": 0}, [])
        head = f"refs/prrisk/pr/{n}"
        status, n_deleted, candidates, mapped = git.line_evidence(bic, fix, path, head, path)
        link_row = {**base, "status": status, "deleted_lines": n_deleted,
                    "blamed_to_bic": len(candidates), "mapped_to_pr_head": len(mapped)}
        candidate_by_origin = {(line.commit, line.origin_line): line for line in candidates}
        rows = []
        for line in mapped:
            original = candidate_by_origin[(line.commit, line.origin_line)]
            rows.append({**base, "line": line.final_line, "origin_path": original.origin_path,
                         "origin_line": original.origin_line, "fix_parent_line": original.final_line,
                         "line_sha256": hashlib.sha256(line.text.encode("utf-8")).hexdigest()})
        return link_row, rows

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for i, (link_row, rows) in enumerate(pool.map(process, links), 1):
            link_rows.append(link_row)
            line_rows.extend(rows)
            if i % 100 == 0:
                print(f"{i}/{len(links)} links, {len(line_rows)} line rows", flush=True)

    write_csv(args.out, line_rows, LINE_FIELDS)
    write_csv(args.links_out, link_rows, LINK_FIELDS)
    by_status = defaultdict(int)
    for row in link_rows:
        by_status[row["status"]] += 1
    unique = {(row["pr_number"], row["path"], row["line"]) for row in line_rows}
    mapped_prs = {row["pr_number"] for row in line_rows}
    report = ["# S10 damaged-line check", "",
              f"Database `{args.db_name}`. Clone `{shown_path(args.repo)}`. {len(links):,} SZZ links for {len(wanted):,} selected PRs.", "",
              f"The cached S3 artifact and this database agree on "
              f"{len(expected_damaged & derived_damaged):,} damaged files in the real PR change. "
              f"There are {len(s3_only):,} S3-only and {len(db_only):,} database-only files; "
              "the line rows use the named database and preserve this difference rather than hiding it.", "",
              f"{len(line_rows):,} evidence rows, {len(unique):,} unique PR-head lines, {len(mapped_prs):,} PRs with at least one mapped line.", "",
              "| Link outcome | Links |", "|---|---:|",
              *[f"| {key} | {value:,} |" for key, value in sorted(by_status.items())], "",
              "Line numbers are one-based in the frozen PR head. Every row keeps the introducing commit, fixing commit, issue, origin line and fix-parent line.", "",
              "Blank and comment-only deleted lines are excluded by the same filter as the native PyDriller SZZ run.", ""]
    args.report.parent.mkdir(parents=True, exist_ok=True)
    args.report.write_text("\n".join(report), encoding="utf-8")
    print("\n".join(report))


if __name__ == "__main__":
    main()
