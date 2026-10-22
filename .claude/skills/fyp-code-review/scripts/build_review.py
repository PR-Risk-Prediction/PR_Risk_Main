"""
Build and check a pull request review from a folder of draft files.

This script never posts anything. It writes:
    payload.json   exactly what post_review.py will send to GitHub
    meta.json      repo, PR number, head and reviewer, for post_review.py
    preview.md     the same text, for the person to read before approving

Folder layout (see references/posting.md):
    review.md               the review summary, without header or disclaimer
    comments/NN-name.md     one file per inline comment

A comment file is a few header lines, a line with three dashes, then the body:
    path: HeterogeneousGraphBuilding/ast_pipeline/diff.py
    line: 167
    start_line: 160          optional, for a comment on a range of lines
    severity: critical       critical, high, medium, low, suggestion
    evidence: reproduced     reproduced, read, question
    category: Correctness
    ---
    > [!CAUTION]
    > **One-sentence summary.**
    ...

Usage:
    python build_review.py <draft-folder> --agent "<your product name>"
        --repo-path <clone> --base <sha or ref> --head <full head sha> --pr <number>
        [--icon-url <url>] [--repo owner/name]
"""

import argparse
import re
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_common as rc  # noqa: E402


def added_lines(repo_path, base, head):
    """path -> set of line numbers added on the head side, the only safe anchors."""
    diff = subprocess.run(
        ["git", "-C", repo_path, "diff", "-U0", "--no-color", f"{base}...{head}"],
        capture_output=True, text=True, encoding="utf-8",
    )
    if diff.returncode != 0:
        sys.exit(f"git diff failed: {diff.stderr.strip()}\nAre both commits fetched into {repo_path}?")
    result, path = {}, None
    for row in diff.stdout.splitlines():
        if row.startswith("+++ "):
            path = None if row.endswith("/dev/null") else row[6:]
            if path is not None:
                result.setdefault(path, set())
        elif row.startswith("@@") and path is not None:
            match = re.search(r"\+(\d+)(?:,(\d+))?", row)
            start, count = int(match.group(1)), int(match.group(2) or 1)
            result[path].update(range(start, start + count))
    return result


def main():
    rc.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("folder")
    ap.add_argument("--agent", help="your own product name, for example Codex")
    ap.add_argument("--icon-url", help="override the icon for this review")
    ap.add_argument("--repo-path", required=True)
    ap.add_argument("--base", required=True)
    ap.add_argument("--head", required=True, help="the full 40-character head SHA")
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--repo", default=rc.DEFAULT_REPO)
    args = ap.parse_args()

    folder = Path(args.folder)
    identity = rc.resolve_identity(args.agent, args.icon_url, folder.parent)
    errors, comments, rows, preview = [], [], [], []

    if not rc.is_full_sha(args.head):
        errors.append("--head must be the full 40-character SHA, because it becomes commit_id")
    if not (folder / "review.md").exists():
        sys.exit(f"{folder / 'review.md'} is missing. Write the review summary first.")

    anchors = added_lines(args.repo_path, args.base, args.head)
    files = sorted((folder / "comments").glob("*.md"))
    if not files:
        errors.append(f"no comment files in {folder / 'comments'}")

    for file in files:
        try:
            c = rc.parse_draft(file)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        where = f"{c['file']} ({c.get('path')}:{c.get('line')})"
        missing = [k for k in ("path", "line", "severity", "evidence", "category") if not c.get(k)]
        if missing:
            errors.append(f"{where}: header is missing {missing}")
            continue
        if c["severity"] not in rc.SEVERITY:
            errors.append(f"{where}: severity must be one of {sorted(rc.SEVERITY)}")
            continue
        if c["evidence"] not in rc.EVIDENCE:
            errors.append(f"{where}: evidence must be one of {sorted(rc.EVIDENCE)}")
            continue
        emoji, label, alert = rc.SEVERITY[c["severity"]]
        if not rc.opens_with_alert(c["body"], alert):
            errors.append(f"{where}: body must open with '> [!{alert}]' for {label}")
        if c["severity"] in ("critical", "high") and c["evidence"] != "reproduced":
            errors.append(f"{where}: {label} findings must be reproduced, or lowered to Medium")

        line = int(c["line"])
        start = int(c["start_line"]) if c.get("start_line") else None
        lines = range(start, line + 1) if start else [line]
        if c["path"] not in anchors:
            errors.append(f"{where}: file is not in the diff")
        else:
            outside = [n for n in lines if n not in anchors[c["path"]]]
            if outside:
                errors.append(
                    f"{where}: lines {outside} are not added lines in the diff (GitHub returns 422)"
                )

        header = (
            f"{identity['icon']} **{identity['name']} review** · {emoji} **{label}** · "
            f"{c['category']} · {rc.EVIDENCE[c['evidence']]}"
        )
        body = f"{header}\n\n{c['body']}\n\n{rc.marker('review-comment', identity)}\n"
        entry = {"path": c["path"], "line": line, "side": "RIGHT", "body": body}
        if start:
            entry.update({"start_line": start, "start_side": "RIGHT"})
        comments.append(entry)

        rows.append(
            f"| {len(rows) + 1} | {emoji} {label} | `{c['path']}:{line}` | {rc.summary_line(c['body'])} |"
        )
        preview.append(f"## {len(rows)}. `{c['path']}:{line}`\n\n{body}")

    summary_md = rc.read_text_file(folder / "review.md").strip("\n")
    disclaimer = (
        f"The comments in this review were generated by {identity['name']}. "
        "I read each one before posting it."
    )
    review_body = (
        f"{identity['icon']} **{identity['name']} review** · PR #{args.pr} · "
        f"head `{args.head[:7]}`\n\n> {disclaimer}\n\n{summary_md}\n\n"
        f"{rc.marker('review', identity)}\n"
    )

    rc.check_text("review body", review_body, errors)
    for c in comments:
        rc.check_text(f"comment {c['path']}:{c['line']}", c["body"], errors)

    payload = {"commit_id": args.head, "event": "COMMENT", "body": review_body, "comments": comments}
    rc.write_json(folder / "payload.json", payload)
    rc.write_json(folder / "meta.json", {
        "repo": args.repo, "pr": args.pr, "head": args.head, "agent": identity["name"],
    })
    (folder / "preview.md").write_text(
        "# Review body\n\n" + review_body + "\n---\n\n# Inline comments\n\n"
        + "\n---\n\n".join(preview),
        encoding="utf-8",
    )

    print(rc.describe_identity(identity))
    print(f"Posting to {args.repo} PR #{args.pr} at head {args.head[:7]}, event COMMENT\n")
    print("| # | Severity | Anchor | Summary |\n|---|---|---|---|")
    print("\n".join(rows))
    print(f"\n{len(comments)} comments. Wrote payload.json, meta.json and preview.md in {folder}")
    rc.report_errors(errors)


if __name__ == "__main__":
    main()
