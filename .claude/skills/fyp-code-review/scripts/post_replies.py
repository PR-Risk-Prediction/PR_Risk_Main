"""
Post the replies.json that build_replies.py wrote: one reply per thread, then
the summary comment, then check they landed.

Run this only after the person has read preview.md and said to post.

Replies are separate API calls, so posting is not atomic. Every success is
written to posted.json at once, and anything already in posted.json is
skipped, so after a failure the run is fixed and started again without
posting anything twice.

Usage:
    python post_replies.py <draft-folder> --dry-run     checks only, posts nothing
    python post_replies.py <draft-folder> [--no-summary]
"""

import argparse
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_common as rc  # noqa: E402


def post(endpoint, body):
    with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False, encoding="utf-8") as f:
        json.dump({"body": body}, f, ensure_ascii=False)
        path = Path(f.name)
    try:
        out = rc.gh_run(["api", "--method", "POST", endpoint,
                         "--jq", "{id: .id, url: .html_url, reply_to: .in_reply_to_id}"],
                        input_file=path)
    finally:
        path.unlink(missing_ok=True)
    return json.loads(out)


def verify(repo, pr, sha, answered):
    """Replies landed in the right threads, rendered, and link the fix commit."""
    problems = []
    mine = rc.gh_lines([
        "api", f"repos/{repo}/pulls/{pr}/comments", "--paginate",
        "-H", "Accept: application/vnd.github.full+json",
        "--jq", '.[] | select(.in_reply_to_id != null and (.body | contains("'
                + rc.MARKER_PREFIX + ' kind=\\"reply\\""))) | {in_reply_to_id, body_html}',
    ])
    # A thread can hold replies from an earlier follow-up round; the newest is this run's.
    newest = {}
    for c in mine:
        if c["in_reply_to_id"] in answered:
            newest[c["in_reply_to_id"]] = c
    print(f"\nVerifying: replies found in {len(newest)} of the {len(answered)} threads answered")
    missing = set(answered) - set(newest)
    if missing:
        problems.append(f"no reply found in threads {sorted(missing)}")
    if not all("markdown-alert" in (c["body_html"] or "") for c in newest.values()):
        problems.append("a colour box did not render")
    linked = [c for c in newest.values()
              if "Fixed in" in c["body_html"] or "Fixed differently" in c["body_html"]]
    if not all(f"/commit/{sha}" in c["body_html"] for c in linked):
        problems.append(f"{sha} is not linked: push the commit to the PR, and never put it in backticks")
    return problems


def main():
    rc.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("folder")
    ap.add_argument("--no-summary", action="store_true")
    ap.add_argument("--dry-run", action="store_true", help="run every check, post nothing")
    args = ap.parse_args()

    folder = Path(args.folder)
    payload = json.loads((folder / "replies.json").read_text(encoding="utf-8"))
    repo, pr, sha = payload["repo"], payload["pr"], payload["sha"]
    log_file = folder / "posted.json"
    posted = json.loads(log_file.read_text(encoding="utf-8")) if log_file.exists() else []
    done = {entry["answers"] for entry in posted}

    # Rule: push the fix first. GitHub links a SHA only when the commit is on the PR.
    pr_commits = rc.gh_lines(["api", f"repos/{repo}/pulls/{pr}/commits", "--paginate",
                              "--jq", ".[].sha"])
    if not any(c.startswith(sha) for c in pr_commits):
        sys.exit(f"{sha} is not a commit on PR #{pr}. Push the fix first, then run this again.")

    todo = [r for r in payload["replies"] if r["comment_id"] not in done]
    with_summary = bool(payload.get("summary")) and not args.no_summary and "summary" not in done
    print(f"Repo {repo}, PR #{pr}, fixes in {sha} (on the PR), reviewer {payload['agent']}")
    print(f"{len(todo)} replies to post, {len(payload['replies']) - len(todo)} already posted, "
          f"summary {'to post' if with_summary else 'not posted'}")
    if args.dry_run:
        for r in todo:
            print(f"  would reply to {r['comment_id']} from {r['file']}")
        print("\nDry run: nothing was posted.")
        return

    def record(answers, out):
        posted.append({"answers": answers, **out})
        rc.write_json(log_file, posted)

    for reply in todo:
        try:
            out = post(f"repos/{repo}/pulls/{pr}/comments/{reply['comment_id']}/replies",
                       reply["body"])
        except RuntimeError as exc:
            sys.exit(f"FAILED on {reply['file']}: {exc}\nFix it and run again; "
                     f"the {len(posted)} already posted will be skipped.")
        record(reply["comment_id"], out)
        print(f"ok   {reply['file']:32s} reply {out['id']} to {out['reply_to']}")

    if with_summary:
        try:
            out = post(f"repos/{repo}/issues/{pr}/comments", payload["summary"])
        except RuntimeError as exc:
            sys.exit(f"FAILED on the summary: {exc}")
        record("summary", out)
        print(f"ok   summary {out['url']}")

    print(f"\n{len(posted)} comments posted in total. Log in {log_file}")
    rc.report_errors(verify(repo, pr, sha, {r["comment_id"] for r in payload["replies"]}))


if __name__ == "__main__":
    main()
