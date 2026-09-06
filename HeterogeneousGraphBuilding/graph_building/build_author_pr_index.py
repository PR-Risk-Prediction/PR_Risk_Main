"""
Build Author_PR_Index_<owner>_<repo> collections for one or more repositories.

This utility reuses the exact author-index logic from build_hetero_graph_bottom_up.py
without building graphs.
"""

import argparse
import logging
import sys
from pathlib import Path
from typing import List, Tuple

from pymongo import MongoClient

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from build_hetero_graph_bottom_up import (  # noqa: E402
    _build_author_pr_index_from_ml,
    _save_author_pr_index_to_mongo,
)
from utils import resolve_collection_names  # noqa: E402


logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s - %(levelname)s - %(message)s",
)
logger = logging.getLogger(__name__)


def _parse_repos(repos_arg: str) -> List[Tuple[str, str]]:
    repos: List[Tuple[str, str]] = []
    for raw_item in repos_arg.split(","):
        item = raw_item.strip()
        if not item:
            continue
        if "/" not in item:
            raise ValueError(
                f"Invalid repo '{item}'. Expected '<owner>/<repo>' (e.g., 'apache/kafka')."
            )
        owner, repo = item.split("/", 1)
        owner, repo = owner.strip(), repo.strip()
        if not owner or not repo:
            raise ValueError(
                f"Invalid repo '{item}'. Expected '<owner>/<repo>' (e.g., 'apache/kafka')."
            )
        repos.append((owner, repo))
    if not repos:
        raise ValueError("No valid repos provided.")
    return repos


def build_index_for_repo(
    client: MongoClient,
    db_name: str,
    repo_owner: str,
    repo_name: str,
    ml_id_email_collection_name: str,
) -> None:
    db = client[db_name]

    ml_collection_name, files_collection_name, _ = resolve_collection_names(db, repo_owner, repo_name)
    prs_source_collection_name = f"PRs_{repo_owner}_{repo_name}"
    author_index_collection_name = f"Author_PR_Index_{repo_owner}_{repo_name}"

    ml_features_collection = db[ml_collection_name]
    prs_source_collection = db[prs_source_collection_name]
    prs_with_files_collection = db[files_collection_name]
    ml_id_email_collection = db[ml_id_email_collection_name]
    author_index_collection = db[author_index_collection_name]

    logger.info("------------------------------------------------------------")
    logger.info("Repo: %s/%s", repo_owner, repo_name)
    logger.info("Reading: %s", ml_collection_name)
    logger.info("Reading: %s", prs_source_collection_name)
    logger.info("Reading: %s", files_collection_name)
    logger.info("Reading: %s", ml_id_email_collection_name)
    logger.info("Writing: %s", author_index_collection_name)

    author_index = _build_author_pr_index_from_ml(
        ml_features_collection,
        prs_source_collection,
        prs_with_files_collection,
        ml_id_email_collection,
    )

    if not author_index:
        logger.warning(
            "No author index entries generated for %s/%s. Skipping write.",
            repo_owner,
            repo_name,
        )
        return

    _save_author_pr_index_to_mongo(author_index_collection, author_index)

    docs_count = author_index_collection.count_documents({"_id": {"$ne": "__meta__"}})
    logger.info(
        "Done: %s/%s -> %s docs in %s",
        repo_owner,
        repo_name,
        docs_count,
        author_index_collection_name,
    )


def main() -> None:
    parser = argparse.ArgumentParser(
        description="Build Author_PR_Index collections for one or more repos."
    )
    parser.add_argument(
        "--db-name",
        type=str,
        required=True,
        help="MongoDB database name (e.g., prism_kafka_test)",
    )
    parser.add_argument(
        "--mongo-uri",
        type=str,
        default="mongodb://localhost:27017/",
        help="MongoDB connection URI",
    )
    parser.add_argument(
        "--repos",
        type=str,
        required=True,
        help="Comma-separated repos as <owner>/<repo>. Example: apache/kafka,apache/flink",
    )
    parser.add_argument(
        "--ml-id-email-collection",
        type=str,
        default="ML_Features_id_email",
        help="Collection used to map author usernames to emails",
    )
    args = parser.parse_args()

    repos = _parse_repos(args.repos)
    client = MongoClient(args.mongo_uri)

    try:
        for owner, repo in repos:
            build_index_for_repo(
                client=client,
                db_name=args.db_name,
                repo_owner=owner,
                repo_name=repo,
                ml_id_email_collection_name=args.ml_id_email_collection,
            )
    finally:
        client.close()


if __name__ == "__main__":
    main()
