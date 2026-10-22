"""
Build and check replies to a posted review, from a folder of draft files.

This script never posts anything. It only reads the review's comment ids from
GitHub. It writes:
    replies.json   exactly what post_replies.py will send
    preview.md     the same text, for the person to read before approving

Folder layout (see references/replies.md):
    summary.md              the summary comment, without header or disclaimer (optional)
    replies/NN-name.md      one file per thread being answered

A reply file is a few header lines, a line with three dashes, then the body:
    comment_id: 4110424022   the review comment being answered
    severity: critical       the finding's severity
    status: fixed            fixed, partly, differently, deferred, not-fixed, question
    issue: 29                only with status deferred: the KNOWN_ISSUES number
    ---
    > [!CAUTION]
    > **One-sentence outcome.**
    ...

Usage:
    python build_replies.py <draft-folder> --agent "<your product name>"
        --pr <number> --review-id <id> --sha <short sha of the pushed fix commit>
        [--icon-url <url>] [--repo owner/name]
"""

import argparse
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_common as rc  # noqa: E402


def outcome(status, sha, issue):
    return {
        "fixed": f"✅ Fixed in {sha}",
        "partly": f"✅ Fixed in {sha}, one part not followed",
        "differently": f"✅ Fixed differently in {sha}",
        "deferred": f"\U0001F4CC Recorded as KNOWN_ISSUES #{issue}",
        "not-fixed": "❌ Not fixed",
        "question": "❓ Question",
    }[status]


def main():
    rc.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("folder")
    ap.add_argument("--agent", help="your own product name, for example Codex")
    ap.add_argument("--icon-url", help="override the icon for these replies")
    ap.add_argument("--pr", required=True, type=int)
    ap.add_argument("--review-id", required=True, type=int)
    ap.add_argument("--sha", required=True, help="short SHA of the pushed fix commit")
    ap.add_argument("--repo", default=rc.DEFAULT_REPO)
    args = ap.parse_args()

    folder = Path(args.folder)
    identity = rc.resolve_identity(args.agent, args.icon_url, folder.parent)
    errors, replies, rows, preview, seen = [], [], [], [], set()

    if not rc.is_short_sha(args.sha):
        errors.append("--sha must be a commit SHA in lowercase hex, written without backticks")

    valid_ids = set(rc.gh_lines([
        "api", f"repos/{args.repo}/pulls/{args.pr}/comments", "--paginate",
        "--jq", f".[] | select(.pull_request_review_id == {args.review_id}) | .id",
    ]))
    if not valid_ids:
        errors.append(f"review {args.review_id} has no inline comments on PR #{args.pr}")

    for file in sorted((folder / "replies").glob("*.md")):
        try:
            meta = rc.parse_draft(file)
        except ValueError as exc:
            errors.append(str(exc))
            continue
        name = meta["file"]
        missing = [k for k in ("comment_id", "severity", "status") if not meta.get(k)]
        if missing:
            errors.append(f"{name}: header is missing {missing}")
            continue
        cid = int(meta["comment_id"])
        severity, status = meta["severity"], meta["status"]
        if cid not in valid_ids:
            errors.append(f"{name}: {cid} is not a comment of review {args.review_id}")
        if cid in seen:
            errors.append(f"{name}: a second reply to {cid}")
        seen.add(cid)
        if severity not in rc.SEVERITY:
            errors.append(f"{name}: severity must be one of {sorted(rc.SEVERITY)}")
            continue
        if status not in rc.STATUSES:
            errors.append(f"{name}: status must be one of {list(rc.STATUSES)}")
            continue
        if status == "deferred" and not meta.get("issue"):
            errors.append(f"{name}: a deferred reply needs 'issue: <KNOWN_ISSUES number>'")
            continue

        emoji, label, alert = rc.SEVERITY[severity]
        if not rc.opens_with_alert(meta["body"], alert):
            errors.append(f"{name}: body must open with '> [!{alert}]' for {label}")
        if f"`{args.sha}" in meta["body"]:
            errors.append(f"{name}: the SHA is inside backticks, so GitHub will not link it")

        label_text = outcome(status, args.sha, meta.get("issue"))
        full = (
            f"{identity['icon']} **{identity['name']} review** · reply · "
            f"{emoji} **{label}** · {label_text}\n\n{meta['body'].strip()}\n\n"
            f"{rc.marker('reply', identity)}\n"
        )
        replies.append({"comment_id": cid, "file": name, "body": full})
        rows.append(f"| {len(rows) + 1} | {Path(name).stem} | {emoji} {label} | {label_text} |")
        preview.append(f"## {Path(name).stem}\n\n{full}")

    summary_body = None
    summary_file = folder / "summary.md"
    if summary_file.exists():
        disclaimer = (
            f"The replies in this follow-up were generated by {identity['name']}. "
            "I read each one before posting it."
        )
        summary_body = (
            f"{identity['icon']} **{identity['name']} review** · PR #{args.pr} · "
            f"follow-up · fixes in {args.sha}\n\n> {disclaimer}\n\n"
            + rc.read_text_file(summary_file).strip()
            + f"\n\n{rc.marker('summary', identity)}\n"
        )

    rc.check_text("summary", summary_body or "", errors)
    for r in replies:
        rc.check_text(r["file"], r["body"], errors)

    rc.write_json(folder / "replies.json", {
        "repo": args.repo, "pr": args.pr, "review_id": args.review_id, "sha": args.sha,
        "agent": identity["name"], "summary": summary_body, "replies": replies,
    })
    (folder / "preview.md").write_text(
        ("# Summary comment\n\n" + summary_body + "\n---\n\n" if summary_body else "")
        + "# Replies\n\n" + "\n---\n\n".join(preview),
        encoding="utf-8",
    )

    print(rc.describe_identity(identity))
    print(f"Replying on {args.repo} PR #{args.pr}, review {args.review_id}, fixes in {args.sha}\n")
    print("| # | Reply | Severity | Outcome |\n|---|---|---|---|")
    print("\n".join(rows))
    print(f"\n{len(replies)} replies, {len(valid_ids - seen)} threads without one, "
          f"summary {'included' if summary_body else 'not included'}.")
    print(f"Wrote replies.json and preview.md in {folder}")
    rc.report_errors(errors)


if __name__ == "__main__":
    main()
