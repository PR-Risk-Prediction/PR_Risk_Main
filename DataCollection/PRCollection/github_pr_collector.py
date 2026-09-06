"""Collector for GitHub pull request metadata via GraphQL.

Provides robust token rotation and retry logic. This module focuses on
reliable collection rather than presentation; heavy logging has been
reduced and the orchestrator should configure the global logger.
"""

import os
import requests
import pymongo
import logging
from datetime import datetime, timezone
import time
from itertools import cycle
from dotenv import load_dotenv

# Load environment variables from .env file if present
load_dotenv()

# Do not configure logging here; keep logging configuration at the top-level orchestrator.
logger = logging.getLogger(__name__)

# --- Configuration ---
from config.config_loader import get_mongo_connection_string

GITHUB_API_URL = "https://api.github.com/graphql"
MONGODB_CONNECTION_STRING = get_mongo_connection_string("mongodb://localhost:27017/")
DATABASE_NAME = None

def get_github_tokens():
    """Reads all GITHUB_TOKEN environment variables and returns a list of tokens."""
    tokens = []

    # Support a comma-separated list via GITHUB_TOKENS for convenience
    env_list = os.getenv('GITHUB_TOKENS')
    if env_list:
        tokens.extend([t.strip() for t in env_list.split(',') if t.strip()])

    # Also accept individual env vars like GITHUB_TOKEN, GITHUB_TOKEN_1, etc.
    for key, value in os.environ.items():
        if key.startswith("GITHUB_TOKEN"):
            tokens.append(value)

    if not tokens:
        # caller will handle missing tokens; return empty list but log a clear warning
        logger.warning(
            "No GitHub tokens found in environment. Set GITHUB_TOKEN (or GITHUB_TOKENS comma-separated) or create a .env file in the project root."
        )
        return []

    # Only log the count to avoid exposing token material
    logger.info("Found %d GitHub token(s)", len(tokens))
    return tokens

class GitHubPRCollector:
    """Collects Pull Request data from GitHub for a given repository."""

    def __init__(self, repo_owner: str, repo_name: str, db_name: str):
        """
        Initializes the collector for a specific GitHub repository.
        :param repo_owner: The owner of the repository (e.g., 'apache').
        :param repo_name: The name of the repository (e.g., 'kafka').
        :param db_name: The name of the MongoDB database.
        """
        self.tokens = get_github_tokens()
        if not self.tokens:
            # Fail fast with a clear error message so the caller can provide tokens
            raise RuntimeError(
                "No GitHub tokens found. Please set GITHUB_TOKEN (or GITHUB_TOKENS) in your environment or create a .env file with those variables. See README.md for details."
            )
        self.token_pool = cycle(self.tokens)

        self.repo_owner = repo_owner
        self.repo_name = repo_name

        # MongoDB setup
        self.client = pymongo.MongoClient(MONGODB_CONNECTION_STRING)
        self.db = self.client[db_name]
        self.collection = self.db[f"PRs_{self.repo_owner}_{self.repo_name}"]
        self._ensure_indexes()

        logger.info(f"GitHub PR Collector initialized for {repo_owner}/{repo_name}")

    def _ensure_indexes(self):
        """Create database indexes for performance."""
        self.collection.create_index([("pr_number", 1)], unique=True)
        self.collection.create_index([("state", 1)])
        self.collection.create_index([("author", 1)])
        self.collection.create_index([("createdAt", -1)])
        logger.info("Database indexes for PRs created.")

    def _graphql_query(self, query: str, variables: dict) -> dict:
        """Executes a GraphQL query with token rotation and robust retry logic."""
        token = next(self.token_pool)
        headers = {"Authorization": f"bearer {token}"}
        
        # Exponential backoff parameters
        max_retries = 7
        base_delay = 2  # seconds
        max_delay = 60 # seconds

        for attempt in range(max_retries):
            try:
                response = requests.post(
                    GITHUB_API_URL,
                    headers=headers,
                    json={'query': query, 'variables': variables},
                    timeout=30  # Add a timeout to requests
                )
                
                # Handle 401 Unauthorized (Bad Token) specifically
                if response.status_code == 401:
                    # Do not log full token material; log only a short suffix to help
                    # operations identify which token needs permission updates.
                    try:
                        token_suffix = token[-6:]
                    except Exception:
                        token_suffix = ""
                    logger.warning(
                        "A GitHub token ending with '...%s' was rejected with 401 Unauthorized. Rotating token and retrying immediately.",
                        token_suffix,
                    )
                    token = next(self.token_pool)
                    headers = {"Authorization": f"bearer {token}"}
                    continue

                response.raise_for_status()
                data = response.json()

                if 'errors' in data:
                    error_types = {e.get("type") for e in data.get("errors", [])}
                    logger.error(f"GraphQL query returned errors: {data['errors']}")
                    
                    # If rate limited, immediately try next token
                    if "RATE_LIMITED" in error_types:
                        logger.warning("Rate limit exceeded. Rotating token and retrying immediately.")
                        token = next(self.token_pool)
                        headers = {"Authorization": f"bearer {token}"}
                        continue # Skip sleep and retry with new token
                    
                    # For other server-side errors, use exponential backoff
                    if "INTERNAL" in error_types:
                        delay = min(base_delay * (2 ** attempt), max_delay)
                        logger.warning(f"Server-side error detected. Retrying in {delay}s...")
                        time.sleep(delay)
                        continue

                    return {} # Return empty for non-recoverable errors
                
                return data

            except (requests.exceptions.RequestException, requests.exceptions.ChunkedEncodingError) as e:
                delay = min(base_delay * (2 ** attempt), max_delay)
                logger.warning(f"Network request failed (attempt {attempt + 1}/{max_retries}): {e}. Retrying in {delay}s...")
                time.sleep(delay)

        logger.error(f"GraphQL query failed after {max_retries} retries.")
        return {}

    def _get_remote_pr_count(self) -> int:
        """Gets the total number of pull requests in the remote repository."""
        query = """
        query($owner: String!, $name: String!) {
          repository(owner: $owner, name: $name) {
            pullRequests {
              totalCount
            }
          }
        }
        """
        variables = {"owner": self.repo_owner, "name": self.repo_name}
        data = self._graphql_query(query, variables)
        if data and data.get('data', {}).get('repository', {}).get('pullRequests'):
            count = data['data']['repository']['pullRequests']['totalCount']
            logger.info(f"Found {count:,} total PRs on GitHub.")
            return count
        logger.error("Could not retrieve total PR count from GitHub.")
        return -1

    def _get_latest_pr_number(self) -> int:
        """Gets the highest PR number currently in the database."""
        latest = self.collection.find_one(
            sort=[("pr_number", pymongo.DESCENDING)],
            projection={"pr_number": 1}
        )
        return latest["pr_number"] if latest else 0

    def get_all_prs(self, skip_if_exists: bool = True, force: bool = False, incremental: bool = True):
        """
        Fetches pull requests from the repository with smart incremental updates.
        
        :param skip_if_exists: If True and force=False, use incremental mode when PRs exist
        :param force: If True, re-fetch ALL PRs from scratch (ignores existing data)
        :param incremental: If True (default), only fetch PRs newer than what's in DB
        """
        local_pr_count = self.collection.count_documents({})
        remote_pr_count = self._get_remote_pr_count()
        
        if remote_pr_count < 0:
            logger.error("Cannot proceed without knowing total PR count.")
            return
        
        # Force mode: re-fetch everything
        if force:
            logger.info(f" FORCE MODE: Re-fetching all {remote_pr_count:,} PRs...")
            self._fetch_prs_from_scratch(remote_pr_count)
            return
        
        # No local data: fetch everything
        if local_pr_count == 0:
            logger.info(f" No local PRs found. Fetching all {remote_pr_count:,} PRs...")
            self._fetch_prs_from_scratch(remote_pr_count)
            return
        
        # Incremental mode: only fetch new PRs
        if incremental:
            latest_pr_number = self._get_latest_pr_number()
            estimated_new = remote_pr_count - local_pr_count
            
            if estimated_new <= 0:
                logger.info(f" Database is up-to-date! Local: {local_pr_count:,}, Remote: {remote_pr_count:,}")
                logger.info(f"   Latest PR in DB: #{latest_pr_number}")
                return
            
            logger.info(f" INCREMENTAL MODE: Fetching ~{estimated_new:,} new PRs...")
            logger.info(f"   Local: {local_pr_count:,} | Remote: {remote_pr_count:,} | Latest in DB: #{latest_pr_number}")
            self._fetch_prs_incremental(latest_pr_number)
            return
        
        # Skip mode (legacy behavior)
        if skip_if_exists and local_pr_count > 0:
            logger.info(f"Database already has {local_pr_count:,} PRs. Skipping collection.")
            logger.info("Use --force to re-fetch all, or --incremental to fetch only new PRs.")
            return
        
        logger.info(f"Proceeding with PR collection (Remote: {remote_pr_count:,}, Local: {local_pr_count:,})...")
        
        query = """
        query($owner: String!, $name: String!, $cursor: String) {
          repository(owner: $owner, name: $name) {
            pullRequests(first: 100, after: $cursor, orderBy: {field: CREATED_AT, direction: ASC}) {
              pageInfo {
                endCursor
                hasNextPage
              }
              nodes {
                number
                title
                url 
                author {
                  login
                }
                createdAt
                updatedAt
                closedAt
                mergedAt
                mergeCommit {
                  oid
                }
                state
                bodyText
                commits(first: 100) {
                  nodes {
                    commit {
                      oid
                      author {
                        name
                        email
                        date
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """
        
        hasNextPage = True
        cursor = None
        total_prs = 0

        while hasNextPage:
            variables = {"owner": self.repo_owner, "name": self.repo_name, "cursor": cursor}
            data = self._graphql_query(query, variables)
            
            if not data or 'data' not in data or not data['data']['repository']:
                logger.error("Failed to fetch PRs or repository not found.")
                break

            pr_data = data['data']['repository']['pullRequests']
            prs = pr_data['nodes']
            
            if not prs:
                logger.info("No more PRs found.")
                break

            self._store_prs(prs)
            total_prs += len(prs)
            
            pageInfo = pr_data['pageInfo']
            hasNextPage = pageInfo['hasNextPage']
            cursor = pageInfo['endCursor']
            
            logger.info(f"Fetched {len(prs)} PRs. Total fetched: {total_prs}. Next page: {hasNextPage}")
            time.sleep(1) # Be respectful to the API

    def _fetch_prs_from_scratch(self, remote_pr_count: int):
        """Fetches all PRs from the beginning."""
        query = """
        query($owner: String!, $name: String!, $cursor: String) {
          repository(owner: $owner, name: $name) {
            pullRequests(first: 100, after: $cursor, orderBy: {field: CREATED_AT, direction: ASC}) {
              pageInfo {
                endCursor
                hasNextPage
              }
              nodes {
                number
                title
                url 
                author {
                  login
                }
                createdAt
                updatedAt
                closedAt
                mergedAt
                mergeCommit {
                  oid
                }
                state
                bodyText
                commits(first: 100) {
                  nodes {
                    commit {
                      oid
                      author {
                        name
                        email
                        date
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """
        
        hasNextPage = True
        cursor = None
        total_prs = 0

        while hasNextPage:
            variables = {"owner": self.repo_owner, "name": self.repo_name, "cursor": cursor}
            data = self._graphql_query(query, variables)
            
            if not data or 'data' not in data or not data['data']['repository']:
                logger.error("Failed to fetch PRs or repository not found.")
                break

            pr_data = data['data']['repository']['pullRequests']
            prs = pr_data['nodes']
            
            if not prs:
                logger.info("No more PRs found.")
                break

            self._store_prs(prs)
            total_prs += len(prs)
            
            pageInfo = pr_data['pageInfo']
            hasNextPage = pageInfo['hasNextPage']
            cursor = pageInfo['endCursor']
            
            progress = (total_prs / remote_pr_count * 100) if remote_pr_count > 0 else 0
            logger.info(f" Progress: {total_prs:,}/{remote_pr_count:,} ({progress:.1f}%) | Page complete")
            time.sleep(1)
        
        logger.info(f" Finished! Total PRs fetched: {total_prs:,}")

    def _fetch_prs_incremental(self, latest_pr_number: int):
        """Fetches only PRs with number greater than latest_pr_number."""
        # Use CREATED_AT DESC to get newest first, stop when we hit existing PRs
        query = """
        query($owner: String!, $name: String!, $cursor: String) {
          repository(owner: $owner, name: $name) {
            pullRequests(first: 100, after: $cursor, orderBy: {field: CREATED_AT, direction: DESC}) {
              pageInfo {
                endCursor
                hasNextPage
              }
              nodes {
                number
                title
                url 
                author {
                  login
                }
                createdAt
                updatedAt
                closedAt
                mergedAt
                mergeCommit {
                  oid
                }
                state
                bodyText
                commits(first: 100) {
                  nodes {
                    commit {
                      oid
                      author {
                        name
                        email
                        date
                      }
                    }
                  }
                }
              }
            }
          }
        }
        """
        
        hasNextPage = True
        cursor = None
        total_new = 0
        skipped = 0

        while hasNextPage:
            variables = {"owner": self.repo_owner, "name": self.repo_name, "cursor": cursor}
            data = self._graphql_query(query, variables)
            
            if not data or 'data' not in data or not data['data']['repository']:
                logger.error("Failed to fetch PRs or repository not found.")
                break

            pr_data = data['data']['repository']['pullRequests']
            prs = pr_data['nodes']
            
            if not prs:
                logger.info("No more PRs found.")
                break

            # Filter to only new PRs
            new_prs = []
            found_existing = False
            for pr in prs:
                if pr and pr["number"] > latest_pr_number:
                    new_prs.append(pr)
                else:
                    skipped += 1
                    found_existing = True
            
            if new_prs:
                self._store_prs(new_prs)
                total_new += len(new_prs)
                logger.info(f" Imported {len(new_prs)} new PRs | Total new: {total_new:,} | Skipped: {skipped:,}")
            
            # If we found existing PRs, we can stop (since we're going DESC by date)
            if found_existing:
                logger.info(" Reached existing PRs. Stopping incremental fetch.")
                break
            
            pageInfo = pr_data['pageInfo']
            hasNextPage = pageInfo['hasNextPage']
            cursor = pageInfo['endCursor']
            time.sleep(1)
        
        final_count = self.collection.count_documents({})
        logger.info(f" Incremental update complete! New PRs: {total_new:,} | Total in DB: {final_count:,}")

    def _store_prs(self, prs: list):
        """Stores a list of PRs in MongoDB."""
        if not prs:
            return

        operations = []
        for pr in prs:
            if not pr: continue
            
            pr_document = {
                "pr_number": pr["number"],
                "url": pr["url"],
                "title": pr["title"],
                "author": pr.get("author", {}).get("login") if pr.get("author") else "N/A",
                "state": pr["state"],
                "createdAt": pr["createdAt"],
                "updatedAt": pr["updatedAt"],
                "closedAt": pr["closedAt"],
                "mergedAt": pr["mergedAt"],
                "merge_commit_sha": pr.get("mergeCommit", {}).get("oid") if pr.get("mergeCommit") else None,
                "body": pr["bodyText"],
                "commits": [
                    {
                        "sha": c["commit"]["oid"],
                        "author_name": c["commit"]["author"]["name"],
                        "author_email": c["commit"]["author"]["email"],
                        "date": c["commit"]["author"]["date"],
                    } for c in pr["commits"]["nodes"]
                ],
                "collected_at": datetime.now(timezone.utc)
            }
            operations.append(
                pymongo.UpdateOne({"pr_number": pr["number"]}, {"$set": pr_document}, upsert=True)
            )
        
        if operations:
            self.collection.bulk_write(operations)
            logger.info(f"Stored/Updated {len(operations)} PRs in the database.")

def main():
    import argparse

    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')

    parser = argparse.ArgumentParser(description="GitHub Pull Request Collector")
    parser.add_argument("repo_owner", help="The owner of the GitHub repository.")
    parser.add_argument("repo_name", help="The name of the GitHub repository.")
    parser.add_argument("db_name", help="The name of the MongoDB database.")
    parser.add_argument("--force", action="store_true", 
                        help="Force re-fetch ALL PRs from scratch (ignores existing data)")
    parser.add_argument("--no-incremental", action="store_true",
                        help="Disable incremental mode (skip entirely if PRs exist)")
    args = parser.parse_args()

    collector = GitHubPRCollector(
        repo_owner=args.repo_owner, 
        repo_name=args.repo_name,
        db_name=args.db_name
    )
    collector.get_all_prs(
        force=args.force,
        incremental=not args.no_incremental
    )

    logger.info("PR collection finished.")

if __name__ == "__main__":
    main()
