"""
Post the review that build_review.py wrote, then check it landed correctly.

Run this only after the person has read preview.md and said to post. It:
    1. refuses if this folder's review was already posted (posted_review.json)
    2. checks the PR head has not moved since the review was built
    3. posts payload.json as one review, event COMMENT
    4. verifies every comment landed on its line, none is outdated, and the
       colour boxes rendered

Usage:
    python post_review.py <draft-folder> --dry-run     checks only, posts nothing
    python post_review.py <draft-folder>               posts
    python post_review.py <draft-folder> --verify-only <review id>
"""

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import review_common as rc  # noqa: E402


def review_comments(repo, pr, review_id):
    """Every inline comment of one review, with its rendered HTML."""
    return rc.gh_lines([
        "api", f"repos/{repo}/pulls/{pr}/comments", "--paginate",
        "-H", "Accept: application/vnd.github.full+json",
        "--jq", f".[] | select(.pull_request_review_id == {review_id}) "
                "| {id, path, line, side, position, body_html}",
    ])


def verify(repo, pr, review_id, payload=None):
    """Print what landed. Returns a list of problems, empty when all is well."""
    problems = []
    landed = review_comments(repo, pr, review_id)
    print(f"\nVerifying review {review_id}: {len(landed)} inline comments found")
    # GitHub nulls line (and position) once a comment's line has changed.
    for c in landed:
        c["outdated"] = c["line"] is None or c["position"] is None
        print(f"  {c['path']}:{c['line']} side={c['side']} {'outdated' if c['outdated'] else 'ok'}")

    if payload is not None:
        expected = {(c["path"], c["line"]) for c in payload["comments"]}
        got = {(c["path"], c["line"]) for c in landed}
        if len(landed) != len(payload["comments"]):
            problems.append(f"expected {len(payload['comments'])} comments, found {len(landed)}")
        if expected - got:
            problems.append(f"not found on their lines: {sorted(expected - got)}")
    outdated = [c["path"] for c in landed if c["outdated"]]
    if outdated:
        problems.append(f"outdated (the lines moved): {outdated}")
    no_alert = [f"{c['path']}:{c['line']}" for c in landed
                if "markdown-alert" not in (c.get("body_html") or "")]
    if no_alert:
        problems.append(f"colour box did not render: {no_alert}")
    return problems


def main():
    rc.utf8_console()
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("folder")
    ap.add_argument("--dry-run", action="store_true", help="run every check, post nothing")
    ap.add_argument("--verify-only", type=int, metavar="REVIEW_ID",
                    help="only verify a review that is already posted")
    args = ap.parse_args()

    folder = Path(args.folder)
    meta = json.loads((folder / "meta.json").read_text(encoding="utf-8"))
    repo, pr = meta["repo"], meta["pr"]
    payload_file = folder / "payload.json"
    payload = json.loads(payload_file.read_text(encoding="utf-8")) if payload_file.exists() else None

    if args.verify_only:
        problems = verify(repo, pr, args.verify_only, payload)
        rc.report_errors(problems)
        return

    posted_file = folder / "posted_review.json"
    if posted_file.exists():
        done = json.loads(posted_file.read_text(encoding="utf-8"))
        sys.exit(f"Already posted as review {done['id']} ({done['url']}). Not posting again.")

    head = rc.gh_run(["pr", "view", str(pr), "--repo", repo,
                      "--json", "headRefOid,state", "--jq", ".headRefOid + \" \" + .state"]).split()
    if head[0] != payload["commit_id"]:
        sys.exit(f"The PR head moved: built for {payload['commit_id'][:7]}, now {head[0][:7]}. "
                 "Re-fetch, re-check the anchors, rebuild, and get approval again.")
    if head[1] != "OPEN":
        print(f"Note: PR #{pr} is {head[1]}. GitHub still accepts the review.")

    print(f"Repo {repo}, PR #{pr}, head {head[0][:7]} (unchanged), reviewer {meta['agent']}")
    print(f"{len(payload['comments'])} inline comments plus the review body, event {payload['event']}")
    if args.dry_run:
        print("\nDry run: nothing was posted.")
        return

    try:
        out = rc.gh_run(["api", "--method", "POST", f"repos/{repo}/pulls/{pr}/reviews",
                         "--jq", "{id: .id, state: .state, user: .user.login, url: .html_url}"],
                        input_file=payload_file)
    except RuntimeError as exc:
        sys.exit(f"GitHub rejected the review, so nothing was posted:\n{exc}\n"
                 "See the error table in references/posting.md.")
    done = json.loads(out)
    rc.write_json(posted_file, done)
    print(f"\nPosted review {done['id']} as {done['user']}: {done['url']}")

    rc.report_errors(verify(repo, pr, done["id"], payload))


if __name__ == "__main__":
    main()
