#!/usr/bin/env python3
"""
prepare_labeling.py

Utility to create a new MongoDB collection prepared for human labeling / multi-label pipeline.

Features:
- Read an existing ML features collection (e.g. ML_Features_apache_kafka)
- Filter documents to include only the requested fields
- Optionally lookup and attach issue details for linked issue keys in the documents
- Optionally follow SZZ mappings to find additional issue(s) related to the PR and include their details
- Write results to a new collection or export to JSONL

The script is intentionally generic and driven by CLI args so you can adapt it to your project's
collection names and field names without changing code.
"""
import argparse
import json
import logging
import os
import sys
from typing import Dict, Iterable, List, Optional

from pymongo import MongoClient, UpdateOne


LOG = logging.getLogger("prepare_labeling")


def get_mongo_client(uri: str) -> MongoClient:
    return MongoClient(uri, serverSelectionTimeoutMS=10000)


def infer_issue_field(doc: Dict) -> Optional[str]:
    """Try to guess an issue field name from a document (common names).
    Returns the field name if found, else None.
    """
    candidates = ["linked_issue", "issue_key", "issue", "jira_issue", "issueId"]
    for c in candidates:
        if c in doc:
            return c
    return None


def attach_issue_details(docs: Iterable[Dict], issue_coll, issue_key_field: str, dest_issue_field: str = "issue_detail"):
    """Lookup issue details for each doc and attach under dest_issue_field.
    `issue_key_field` is the field in the doc that holds the issue identifier.
    """
    for d in docs:
        key = d.get(issue_key_field)
        d[dest_issue_field] = None
        if not key:
            yield d
            continue
        issue = issue_coll.find_one({"issue_key": key}) or issue_coll.find_one({"key": key})
        if issue:
            # Convert ObjectIds and BSON to plain JSON-serializable dict for safety
            issue.pop("_id", None)
            d[dest_issue_field] = issue
        yield d


def follow_szz_and_attach(pr_ids: Iterable[int], szz_coll, szz_pr_field: str = "buggy_pr", szz_issue_field: str = "issue_key") -> Dict[int, List[str]]:
    """Given PR ids, query the SZZ collection to find linked issue keys.
    Returns a map pr_id -> list(issue_keys)
    Fields are configurable because different schemas may use different names.
    """
    mapping: Dict[int, List[str]] = {}
    for pr in pr_ids:
        q = {szz_pr_field: pr}
        found = szz_coll.find(q, {szz_issue_field: 1})
        issues = []
        for f in found:
            val = f.get(szz_issue_field)
            if isinstance(val, list):
                issues.extend(val)
            elif val:
                issues.append(val)
        if issues:
            mapping[pr] = list(dict.fromkeys(issues))
    return mapping


def build_jira_url(issue_key: str) -> str:
    """Build Jira browse URL from issue key (e.g., KAFKA-1234 -> https://issues.apache.org/jira/browse/KAFKA-1234)"""
    return f"https://issues.apache.org/jira/browse/{issue_key}"


def extract_comments_from_raw_data(raw_data: Optional[Dict]) -> List[str]:
    """Extract comments from raw_data field (Comment, Comment.1, Comment.2, etc.)"""
    if not raw_data or not isinstance(raw_data, dict):
        return []
    
    comments = []
    # Get Comment field
    if raw_data.get("Comment"):
        comments.append(raw_data["Comment"])
    
    # Get Comment.1, Comment.2, etc.
    i = 1
    while True:
        key = f"Comment.{i}"
        if key in raw_data and raw_data[key]:
            comments.append(raw_data[key])
            i += 1
        else:
            break
    
    return comments


def build_szz_origin_mapping(buggy_prs_coll, szz_coll, issues_coll, include_comments: bool = True) -> Dict[int, List[Dict]]:
    """
    Build a mapping: pr_number -> list of origin issue details.
    
    The trace is:
      PR (pr_number) -> Buggy_PRs (bug_introducing_commit) -> SZZ (bug_introducing_commit -> issue_key) -> Issues (full details)
    
    Returns a dict: pr_number -> [{"issue_key": ..., "title": ..., "description": ..., ...}, ...]
    """
    LOG.info("Building SZZ origin issue mapping...")
    
    # Step 1: Build pr_number -> bug_introducing_commit map
    pr_to_commit: Dict[int, str] = {}
    for doc in buggy_prs_coll.find({"bug_introducing_commit": {"$exists": True, "$ne": None}}, {"pr_number": 1, "bug_introducing_commit": 1}):
        pr = doc.get("pr_number")
        commit = doc.get("bug_introducing_commit")
        if pr and commit:
            pr_to_commit[int(pr)] = commit
    LOG.info("  Found %d PRs with bug_introducing_commit", len(pr_to_commit))
    
    # Step 2: Build commit -> [issue_keys] map from SZZ
    commits = list(set(pr_to_commit.values()))
    commit_to_issues: Dict[str, List[str]] = {}
    for szz_doc in szz_coll.find({"bug_introducing_commit": {"$in": commits}}, {"bug_introducing_commit": 1, "issue_key": 1}):
        commit = szz_doc.get("bug_introducing_commit")
        issue_key = szz_doc.get("issue_key")
        if commit and issue_key:
            if commit not in commit_to_issues:
                commit_to_issues[commit] = []
            if issue_key not in commit_to_issues[commit]:
                commit_to_issues[commit].append(issue_key)
    LOG.info("  Found %d commits with SZZ issue mappings", len(commit_to_issues))
    
    # Step 3: Collect all unique issue keys and fetch their details
    all_issue_keys = set()
    for keys in commit_to_issues.values():
        all_issue_keys.update(keys)
    LOG.info("  Found %d unique origin issue keys", len(all_issue_keys))
    
    issue_details: Dict[str, Dict] = {}
    for issue_doc in issues_coll.find({"issue_key": {"$in": list(all_issue_keys)}}):
        key = issue_doc.get("issue_key")
        if key:
            # Add Jira URL for easy access
            issue_doc["jira_url"] = build_jira_url(key)
            
            # Extract comments from raw_data before removing it
            raw_data = issue_doc.get("raw_data")
            if include_comments and raw_data:
                comments = extract_comments_from_raw_data(raw_data)
                if comments:
                    issue_doc["comments"] = comments
            
            # Remove _id and raw_data to keep it clean
            issue_doc.pop("_id", None)
            issue_doc.pop("raw_data", None)
            issue_details[key] = issue_doc
    LOG.info("  Fetched details for %d issues", len(issue_details))
    
    # Step 4: Build final pr_number -> [issue_details] mapping
    pr_to_origin_issues: Dict[int, List[Dict]] = {}
    for pr, commit in pr_to_commit.items():
        issue_keys = commit_to_issues.get(commit, [])
        issues = []
        for ik in issue_keys:
            if ik in issue_details:
                issues.append(issue_details[ik])
        if issues:
            pr_to_origin_issues[pr] = issues
    
    LOG.info("  Final mapping: %d PRs have origin issue details", len(pr_to_origin_issues))
    return pr_to_origin_issues


def filter_and_write(client: MongoClient,
                     db_name: str,
                     src_collection: str,
                     dst_collection: str,
                     keep_fields: List[str],
                     batch_size: int = 500,
                     include_issue_details: bool = False,
                     issue_collection: Optional[str] = None,
                     issue_field_name: Optional[str] = None,
                     include_szz: bool = False,
                     szz_collection: Optional[str] = None,
                     szz_pr_field: str = "buggy_pr",
                     szz_issue_field: str = "issue_key",
                     include_szz_origin_issues: bool = False,
                     buggy_prs_collection: Optional[str] = None,
                     issues_collection: Optional[str] = None,
                     prs_collection: Optional[str] = None,
                     export_jsonl: Optional[str] = None):
    db = client[db_name]
    src = db[src_collection]
    dst = db[dst_collection]

    issue_coll = db[issue_collection] if (include_issue_details and issue_collection) else None
    szz_coll = db[szz_collection] if ((include_szz or include_szz_origin_issues) and szz_collection) else None

    # Build PR URL lookup map from PRs collection (pr_number -> url)
    pr_url_map: Dict[int, str] = {}
    if prs_collection:
        prs_coll = db[prs_collection]
        LOG.info("Building PR URL map from %s...", prs_collection)
        for pr_doc in prs_coll.find({"url": {"$exists": True}}, {"pr_number": 1, "url": 1}):
            pr_num = pr_doc.get("pr_number")
            url = pr_doc.get("url")
            if pr_num and url:
                pr_url_map[int(pr_num)] = url
        LOG.info("  Found %d PRs with URLs", len(pr_url_map))

    cursor = src.find({})

    ops: List[UpdateOne] = []
    exported = []
    processed = 0

    # If we will follow SZZ, first collect PR ids (to minimize repeated scans)
    pr_ids = []
    if include_szz and szz_coll:
        LOG.info("Collecting PR ids for SZZ mapping")
        for d in src.find({}, {"pr_number": 1}):
            pr = d.get("pr_number") or d.get("pr") or d.get("PR")
            if pr:
                pr_ids.append(int(pr))
        LOG.info("Found %d PR ids in source collection", len(pr_ids))
        szz_map = follow_szz_and_attach(pr_ids, szz_coll, szz_pr_field, szz_issue_field)
    else:
        szz_map = {}

    # Build SZZ origin issue mapping (PR -> bug_introducing_commit -> SZZ -> issue details)
    szz_origin_map: Dict[int, List[Dict]] = {}
    if include_szz_origin_issues and szz_collection and buggy_prs_collection and issues_collection:
        buggy_prs_coll = db[buggy_prs_collection]
        issues_coll_for_szz = db[issues_collection]
        szz_origin_map = build_szz_origin_mapping(buggy_prs_coll, szz_coll, issues_coll_for_szz)

    for doc in cursor:
        # If user requested ALL fields, include the entire source doc (except _id)
        if len(keep_fields) == 1 and keep_fields[0].upper() in ("ALL", "*"):
            new_doc = {k: v for k, v in doc.items() if k != "_id"}
        else:
            new_doc = {k: doc.get(k) for k in keep_fields if k in doc}
            # Keep some minimal metadata if exists
            for meta in ("pr_number", "pr", "PR", "repo_owner", "repo_name"):
                if meta in doc and meta not in new_doc:
                    new_doc[meta] = doc.get(meta)

        # Add GitHub PR URL from PRs collection lookup
        pr_num = new_doc.get("pr_number") or new_doc.get("pr") or new_doc.get("PR")
        if pr_num and int(pr_num) in pr_url_map:
            new_doc["github_pr_url"] = pr_url_map[int(pr_num)]

        # Attach issues from source doc if requested
        issue_key_field = issue_field_name or infer_issue_field(doc)
        if include_issue_details and issue_coll and issue_key_field:
            issue = issue_coll.find_one({"issue_key": doc.get(issue_key_field)}) or issue_coll.find_one({"key": doc.get(issue_key_field)})
            if issue:
                issue.pop("_id", None)
                new_doc["linked_issue_detail"] = issue

        # Attach SZZ-derived issues (just keys)
        if szz_map:
            pr_val = doc.get("pr_number") or doc.get("pr") or doc.get("PR")
            if pr_val:
                pr_int = int(pr_val)
                if pr_int in szz_map:
                    new_doc["szz_linked_issues"] = szz_map[pr_int]

        # Attach SZZ origin issue details (full issue info from the bug that traced back to this PR)
        if szz_origin_map:
            pr_val = doc.get("pr_number") or doc.get("pr") or doc.get("PR")
            if pr_val:
                pr_int = int(pr_val)
                if pr_int in szz_origin_map:
                    new_doc["szz_origin_issues"] = szz_origin_map[pr_int]

        # Optionally export to JSONL
        if export_jsonl:
            exported.append(new_doc)

        # Upsert into destination collection keyed by pr_number or a hash
        key = None
        for k in ("pr_number", "pr", "PR"):
            if k in new_doc:
                key = new_doc[k]
                break

        if key is not None:
            ops.append(UpdateOne({"pr_number": key}, {"$set": new_doc}, upsert=True))
        else:
            # fallback - create new doc with no upsert key
            ops.append(UpdateOne({"_auto_id": None}, {"$setOnInsert": new_doc}, upsert=True))

        processed += 1
        if len(ops) >= batch_size:
            dst.bulk_write(ops)
            ops = []
            LOG.info("Processed %d documents", processed)

    if ops:
        dst.bulk_write(ops)
    if export_jsonl and exported:
        with open(export_jsonl, "w", encoding="utf-8") as fh:
            for e in exported:
                fh.write(json.dumps(e, ensure_ascii=False) + "\n")

    LOG.info("Done. Total processed: %d", processed)


def parse_args():
    p = argparse.ArgumentParser(description="Prepare a MongoDB collection for multi-label human labeling tasks")
    p.add_argument("--db-name", required=True, help="MongoDB database name")
    p.add_argument("--src-collection", required=True, help="Source collection name (existing ML dataset)")
    p.add_argument("--dst-collection", required=True, help="Destination collection name to write filtered docs")
    p.add_argument("--keep-fields", required=True, help="Comma-separated list of fields to keep from source docs")
    p.add_argument("--batch-size", type=int, default=500, help="Bulk write batch size")
    p.add_argument("--include-issue-details", action="store_true", help="Lookup and attach issue details from an issue collection")
    p.add_argument("--issue-collection", help="Issue collection name (if include_issue_details is set)")
    p.add_argument("--issue-field-name", help="Field name in source docs that stores the issue key (if not provided, script will try common names)")
    p.add_argument("--include-szz", action="store_true", help="Follow SZZ collection to find additional issue keys associated with PRs")
    p.add_argument("--szz-collection", help="SZZ results collection name (e.g., SZZ_KAFKA)")
    p.add_argument("--szz-pr-field", default="buggy_pr", help="Field in SZZ docs that holds the PR id")
    p.add_argument("--szz-issue-field", default="issue_key", help="Field in SZZ docs that holds the issue key")
    p.add_argument("--include-szz-origin-issues", action="store_true", help="Lookup and attach full details of origin bug issues that traced back to this PR via SZZ (PR -> bug_introducing_commit -> SZZ -> issue)")
    p.add_argument("--buggy-prs-collection", help="Buggy PRs collection name (e.g., Buggy_PRs_apache_kafka) - required for --include-szz-origin-issues")
    p.add_argument("--issues-collection", help="Issues collection name (e.g., Issues_KAFKA) - required for --include-szz-origin-issues")
    p.add_argument("--prs-collection", help="PRs collection name (e.g., PRs_apache_kafka) - used to lookup GitHub PR URLs")
    p.add_argument("--export-jsonl", help="Export filtered docs to a JSONL file instead of/in addition to DB writes")
    p.add_argument("--mongo-uri", default=os.environ.get("MONGODB_CONNECTION_STRING") or os.environ.get("MONGODB_URI"), help="MongoDB connection string (or set MONGODB_CONNECTION_STRING env var)")
    return p.parse_args()


def main():
    logging.basicConfig(level=logging.INFO, format="%(asctime)s - %(levelname)s - %(message)s")
    args = parse_args()
    if not args.mongo_uri:
        LOG.error("No MongoDB URI provided. Use --mongo-uri or set MONGODB_CONNECTION_STRING env var")
        sys.exit(2)

    keep_fields = [f.strip() for f in args.keep_fields.split(",") if f.strip()]

    client = get_mongo_client(args.mongo_uri)

    LOG.info("Connecting to DB %s", args.db_name)
    filter_and_write(client=client,
                     db_name=args.db_name,
                     src_collection=args.src_collection,
                     dst_collection=args.dst_collection,
                     keep_fields=keep_fields,
                     batch_size=args.batch_size,
                     include_issue_details=args.include_issue_details,
                     issue_collection=args.issue_collection,
                     issue_field_name=args.issue_field_name,
                     include_szz=args.include_szz,
                     szz_collection=args.szz_collection,
                     szz_pr_field=args.szz_pr_field,
                     szz_issue_field=args.szz_issue_field,
                     include_szz_origin_issues=args.include_szz_origin_issues,
                     buggy_prs_collection=args.buggy_prs_collection,
                     issues_collection=args.issues_collection,
                     prs_collection=args.prs_collection,
                     export_jsonl=args.export_jsonl)


if __name__ == "__main__":
    main()
