"""
Prepare PRs_With_Files collection for graph building

This script:
1. Copies PR data from PRs_{owner}_{repo} collection (only for PRs in ML_Features)
2. Fetches file data for each commit via GitHub API
3. Stores in new collection: PRs_With_Files_{owner}_{repo}

This keeps the original PRs collection intact and creates a dedicated
collection for graph building with file information.

Usage:
    python prepare_prs_with_files.py --db-name apache_kafka --repo-owner apache --repo-name kafka
"""

import argparse
import logging
from typing import List, Dict, Any
from pymongo import MongoClient, UpdateOne
from tqdm import tqdm
import os
import sys

# Add parent directory to path for imports
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

# Set up logging first
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)

# Try to import and load dotenv, but don't fail if not available
try:
    from dotenv import load_dotenv
    load_dotenv()
    logger.info("✅ Loaded environment from .env file")
except (ImportError, AttributeError) as e:
    # dotenv not available or load_dotenv not found
    # Try manual .env file loading as fallback
    logger.warning(f"⚠️  Could not load .env file with dotenv: {e}")
    
    env_file = os.path.join(os.path.dirname(__file__), '.env')
    if os.path.exists(env_file):
        logger.info(f"📄 Manually loading {env_file}...")
        with open(env_file, 'r') as f:
            for line in f:
                line = line.strip()
                if line and not line.startswith('#') and '=' in line:
                    key, value = line.split('=', 1)
                    os.environ[key.strip()] = value.strip()
        logger.info("✅ Manually loaded environment from .env file")
    else:
        logger.warning(f"⚠️  No .env file found at {env_file}")
        logger.warning("⚠️  Using environment variables from system")

# Import the DUAL API fetcher (uses both REST and GraphQL)
try:
    from dual_api_fetcher import DualAPITokenManager, DualAPIFetcher
    USE_DUAL_API = True
    logger.info("✅ Using DUAL API fetcher (REST + GraphQL)")
except ImportError:
    # Fallback to old fetcher
    from fetch_files_with_commit_mapping import MultiTokenManager, SmartFilesFetcher
    USE_DUAL_API = False
    logger.warning("⚠️  Using old fetcher (REST only)")

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s'
)
logger = logging.getLogger(__name__)


def get_github_tokens() -> List[str]:
    """Load GitHub tokens from environment"""
    tokens = []
    for i in range(1, 10):  # Support up to 9 tokens
        token_key = f'GITHUB_TOKEN_{i}'
        token = os.getenv(token_key)
        if token:
            tokens.append(token)
    
    if not tokens:
        # Fallback to single GITHUB_TOKEN
        token = os.getenv('GITHUB_TOKEN')
        if token:
            tokens.append(token)
    
    if not tokens:
        raise ValueError("No GitHub tokens found in .env file")
    
    return tokens


def prepare_prs_with_files_collection(
    db_name: str,
    repo_owner: str,
    repo_name: str,
    max_workers: int = 4,
    batch_size: int = 50,
    limit: int = None
):
    """
    Prepare PRs_With_Files collection for graph building
    
    Args:
        db_name: Database name
        repo_owner: Repository owner
        repo_name: Repository name
        max_workers: Number of parallel workers for API calls
        batch_size: Batch size for MongoDB updates
        limit: Limit number of PRs to process (for testing)
    """
    # Connect to MongoDB
    client = MongoClient('mongodb://localhost:27017/')
    db = client[db_name]
    
    # Collection names
    ml_features_coll = db[f'ML_Features_{repo_owner}_{repo_name}']
    prs_source_coll = db[f'PRs_{repo_owner}_{repo_name}']
    prs_with_files_coll = db[f'PRs_With_Files_{repo_owner}_{repo_name}']
    
    logger.info(f"=" * 70)
    logger.info(f"Preparing PRs_With_Files collection for {repo_owner}/{repo_name}")
    logger.info(f"=" * 70)
    
    # Step 1: Get PR numbers from ML_Features collection
    logger.info("Step 1: Getting PR numbers from ML_Features collection...")
    ml_pr_numbers = set()
    for doc in ml_features_coll.find({}, {'pr_number': 1}):
        pr_num = doc.get('pr_number')
        if pr_num:
            ml_pr_numbers.add(int(pr_num))
    
    logger.info(f"   Found {len(ml_pr_numbers):,} PRs with ML features")
    
    if not ml_pr_numbers:
        logger.error("No PRs found in ML_Features collection!")
        client.close()
        return
    
    # Step 2: Check which PRs already have files in the target collection
    existing_prs_with_files = set()
    for doc in prs_with_files_coll.find(
        {'files': {'$exists': True, '$ne': []}},
        {'pr_number': 1}
    ):
        pr_num = doc.get('pr_number')
        if pr_num:
            existing_prs_with_files.add(int(pr_num))
    
    logger.info(f"   {len(existing_prs_with_files):,} PRs already have file data in target collection")
    
    # PRs that need processing
    prs_to_process = ml_pr_numbers - existing_prs_with_files
    logger.info(f"   {len(prs_to_process):,} PRs need file data")
    
    if limit:
        prs_to_process = set(list(prs_to_process)[:limit])
        logger.info(f"   Limited to {len(prs_to_process):,} PRs for testing")
    
    if not prs_to_process:
        logger.info("✅ All PRs already have file data. Nothing to do!")
        client.close()
        return
    
    # Step 3: Copy PR data from source collection
    logger.info("\nStep 2: Copying PR data from source collection...")
    prs_to_copy = list(prs_source_coll.find({'pr_number': {'$in': list(prs_to_process)}}))
    
    if not prs_to_copy:
        logger.error(f"No PRs found in {prs_source_coll.name}!")
        client.close()
        return
    
    logger.info(f"   Found {len(prs_to_copy):,} PRs in source collection")
    
    # Insert/update PRs in target collection
    updates = []
    for pr_doc in prs_to_copy:
        pr_number = pr_doc.get('pr_number')
        if pr_number:
            # Prepare document (remove _id for insertion)
            doc_copy = {k: v for k, v in pr_doc.items() if k != '_id'}
            
            # ✅ ENSURE title and body are included
            if 'title' not in doc_copy:
                doc_copy['title'] = pr_doc.get('title', '')
            if 'body' not in doc_copy:
                doc_copy['body'] = pr_doc.get('body', '')
            
            updates.append(UpdateOne(
                {'pr_number': pr_number},
                {'$setOnInsert': doc_copy},
                upsert=True
            ))
    
    if updates:
        result = prs_with_files_coll.bulk_write(updates)
        logger.info(f"   Inserted/updated {result.upserted_count + result.modified_count:,} PRs")
    
    # Step 4: Fetch file data via GitHub API
    logger.info("\nStep 3: Fetching file data via GitHub API...")
    
    # Setup token manager and fetcher
    tokens = get_github_tokens()
    
    if USE_DUAL_API:
        token_manager = DualAPITokenManager(tokens)
        fetcher = DualAPIFetcher(token_manager, repo_owner, repo_name)
        logger.info("🚀 Using DUAL API (REST + GraphQL) for maximum throughput!")
    else:
        token_manager = MultiTokenManager(tokens)
        fetcher = SmartFilesFetcher(token_manager, repo_owner, repo_name)
        logger.info("⚠️  Using REST API only")
    
    # Process each PR
    success_count = 0
    fail_count = 0
    
    with tqdm(total=len(prs_to_copy), desc="Fetching file data") as pbar:
        for pr_doc in prs_to_copy:
            pr_number = pr_doc.get('pr_number')
            commits = pr_doc.get('commits', [])
            
            if not commits:
                logger.debug(f"PR #{pr_number} has no commits, skipping")
                pbar.update(1)
                continue
            
            # Check if already has files
            if pr_number in existing_prs_with_files:
                pbar.update(1)
                continue
            
            # Fetch files for each commit
            all_files_map = {}
            commits_updated = []
            
            for commit in commits:
                sha = commit.get('sha')
                if not sha:
                    continue
                
                # Fetch commit details including message via REST API
                commit_details = fetcher.fetch_commit_details(sha)
                
                if commit_details:
                    # ✅ Add commit message and stats
                    commit['message'] = commit_details.get('message', '')
                    commit['additions'] = commit_details.get('additions', 0)
                    commit['deletions'] = commit_details.get('deletions', 0)
                    commit['total'] = commit_details.get('total', 0)
                
                # Fetch files for this commit
                files = fetcher.fetch_commit_files(sha)
                
                if files:
                    # Add files to commit
                    commit['files'] = files
                    commits_updated.append(commit)
                    
                    # Aggregate files at PR level.
                    #
                    # blob_url and sha must come from the LAST commit that touched
                    # the file, because that is the file as the PR leaves it.
                    # Keeping the first commit's row meant the graph builder
                    # fetched an intermediate version of the file and embedded
                    # that instead. On a 22-commit PR it can be a completely
                    # different file. KNOWN_ISSUES.md issue 24.
                    #
                    # Two fields this does not make PR-level, because the
                    # per-commit endpoint cannot:
                    # - `patch` is that one commit's diff. The last commit's is no
                    #   better than the first's as a description of the whole PR.
                    #   KNOWN_ISSUES.md issue 29.
                    # - The counts below are summed per commit, so a line changed
                    #   in two commits counts twice. KNOWN_ISSUES.md issue 30.
                    #
                    # commits are iterated in the order stored by the GraphQL
                    # collector, which is topological, so "last seen" is the
                    # latest version.
                    for file in files:
                        filename = file['filename']
                        existing = all_files_map.get(filename)

                        if existing is None:
                            all_files_map[filename] = file.copy()
                            continue

                        # Carry forward what must survive the overwrite: the
                        # running totals, how the file first entered the PR, and
                        # the old path, which only the renaming commit carries.
                        totals = {
                            'additions': existing.get('additions', 0) + file.get('additions', 0),
                            'deletions': existing.get('deletions', 0) + file.get('deletions', 0),
                            'changes': existing.get('changes', 0) + file.get('changes', 0),
                        }
                        first_status = existing.get('status')
                        old_path = existing.get('previous_filename')

                        # Take the later commit's view of the file. Its blob_url
                        # and sha describe what the PR proposes; its patch only
                        # describes that commit (issue 29).
                        merged = file.copy()
                        merged.update(totals)

                        # Net status across the whole PR. A file added early and
                        # edited later is still an addition. One added and then
                        # removed nets out to removed.
                        last_status = file.get('status')
                        if first_status == 'added' and last_status != 'removed':
                            merged['status'] = 'added'
                        elif first_status == 'renamed' and last_status != 'removed':
                            merged['status'] = 'renamed'
                            merged['previous_filename'] = (
                                old_path or file.get('previous_filename')
                            )

                        all_files_map[filename] = merged
            
            # Update PR in collection
            if commits_updated and all_files_map:
                # Calculate document size to check if it will exceed MongoDB 16MB limit
                doc_size = sys.getsizeof(str({
                    'commits': commits_updated,
                    'files': list(all_files_map.values())
                }))
                
                # If document too large (>14MB), strip patches to reduce size
                if doc_size > 14_000_000:
                    logger.warning(f"PR #{pr_number}: Document too large ({doc_size/1_000_000:.1f}MB), removing patches")
                    
                    # Strip patches from PR-level files
                    files_no_patch = []
                    for file_data in all_files_map.values():
                        file_copy = file_data.copy()
                        if 'patch' in file_copy:
                            del file_copy['patch']
                        files_no_patch.append(file_copy)
                    
                    # Strip patches from commit-level files
                    commits_no_patch = []
                    for commit in commits_updated:
                        commit_copy = commit.copy()
                        if 'files' in commit_copy:
                            commit_copy['files'] = [
                                {k: v for k, v in f.items() if k != 'patch'}
                                for f in commit_copy['files']
                            ]
                        commits_no_patch.append(commit_copy)
                    
                    # Update with stripped patches
                    prs_with_files_coll.update_one(
                        {'pr_number': pr_number},
                        {
                            '$set': {
                                'commits': commits_no_patch,
                                'files': files_no_patch
                            }
                        }
                    )
                else:
                    # Normal update - keep patches
                    prs_with_files_coll.update_one(
                        {'pr_number': pr_number},
                        {
                            '$set': {
                                'commits': commits_updated,
                                'files': list(all_files_map.values())
                            }
                        }
                    )
                
                success_count += 1
            else:
                fail_count += 1
            
            pbar.update(1)
    
    # Summary
    logger.info("\n" + "=" * 70)
    logger.info("SUMMARY")
    logger.info("=" * 70)
    logger.info(f"✅ Successfully processed: {success_count:,} PRs")
    logger.info(f"❌ Failed to process: {fail_count:,} PRs")
    
    # Print API stats
    if USE_DUAL_API:
        fetcher.print_stats()
    else:
        logger.info(f"� Total API requests: {fetcher.total_requests:,}")
    
    logger.info(f"📦 Collection: {prs_with_files_coll.name}")
    logger.info("=" * 70)
    
    client.close()


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Prepare PRs_With_Files collection for graph building')
    parser.add_argument('--db-name', required=True, help='Database name')
    parser.add_argument('--repo-owner', required=True, help='Repository owner')
    parser.add_argument('--repo-name', required=True, help='Repository name')
    parser.add_argument('--max-workers', type=int, default=4, help='Number of parallel workers')
    parser.add_argument('--batch-size', type=int, default=50, help='Batch size for updates')
    parser.add_argument('--limit', type=int, help='Limit number of PRs (for testing)')
    
    args = parser.parse_args()
    
    prepare_prs_with_files_collection(
        db_name=args.db_name,
        repo_owner=args.repo_owner,
        repo_name=args.repo_name,
        max_workers=args.max_workers,
        batch_size=args.batch_size,
        limit=args.limit
    )
