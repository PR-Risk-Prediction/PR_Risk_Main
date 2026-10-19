"""Map SZZ-identified bug-introducing commits to GitHub PRs.

This module applies strict, configurable criteria to label PRs as buggy or
non-buggy (merged state, observation period, and optional commit-origin
validation). Implementation and logic are unchanged; the docstring was
shortened for readability.
"""

import pymongo
import logging
from pathlib import Path
import sys
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from datetime import datetime, timedelta, timezone
from config.config_loader import get_mapping, get_mongo_connection_string, get_db_name, format_collection
from pydriller import Repository
from SZZAnalysis.results import utc_date

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

# --- Configuration ---
MONGO_CLIENT = pymongo.MongoClient(get_mongo_connection_string("mongodb://localhost:27017/"))

# Observation period (in years) - time to wait before labeling PR as non-buggy
DEFAULT_OBSERVATION_PERIOD_YEARS = 2
# By default we do NOT require the observation period before marking a PR as buggy
DEFAULT_REQUIRE_OBSERVATION_FOR_BUGGY = False

class PRCommitMapper:
    """Maps SZZ-identified bug-introducing commits to their corresponding PRs with strict criteria."""

    def __init__(self, repo_owner: str, repo_name: str, project_key: str, db_name: str, repo_path: str = None):
        """
        Initializes the mapper.
        :param repo_owner: Owner of the GitHub repository.
        :param repo_name: Name of the GitHub repository.
        :param project_key: Jira project key.
        :param db_name: Name of the MongoDB database.
        :param repo_path: Path to local git repository (optional, for commit validation)
        """
        # Resolve DB (use provided db_name or config/env)
        resolved_db = db_name or get_db_name()
        self.db = MONGO_CLIENT[resolved_db]

        # Collection naming via templates
        try:
            self.szz_collection = self.db[format_collection('szz', PROJECT_KEY=project_key)]
        except Exception:
            self.szz_collection = self.db[f"SZZ_{project_key}"]

        try:
            self.pr_collection = self.db[format_collection('prs', owner=repo_owner, repo=repo_name)]
        except Exception:
            self.pr_collection = self.db[f"PRs_{repo_owner}_{repo_name}"]

        try:
            self.buggy_pr_collection = self.db[format_collection('buggy_prs', owner=repo_owner, repo=repo_name)]
        except Exception:
            self.buggy_pr_collection = self.db[f"Buggy_PRs_{repo_owner}_{repo_name}"]

        try:
            self.non_buggy_pr_collection = self.db[format_collection('non_buggy_prs', owner=repo_owner, repo=repo_name)]
        except Exception:
            self.non_buggy_pr_collection = self.db[f"NonBuggy_PRs_{repo_owner}_{repo_name}"]
        self.repo_path = repo_path
        if not self.pr_collection.count_documents({}):
            raise RuntimeError('No collected PRs found; collect PRs before mapping labels')
        self.project_key = project_key.upper()
        self.szz_run = self.db['SZZ_Runs'].find_one({'_id': self.project_key})
        if self.szz_run and self.szz_run.get('status') != 'complete':
            raise RuntimeError('SZZ analysis is incomplete; refusing to generate non-buggy labels')
        experiment = self.db['SZZ_Experiment'].find_one({'_id': 'dataset'}) or {}
        self.as_of = utc_date(experiment.get('as_of')) or datetime.now(timezone.utc)
        self._ensure_indexes()

    def _ensure_indexes(self):
        """Create indexes for the buggy and non-buggy PRs collections."""
        self.buggy_pr_collection.create_index([("pr_number", 1)], unique=True)
        self.buggy_pr_collection.create_index([("bug_introducing_commit", 1)])
        self.non_buggy_pr_collection.create_index([("pr_number", 1)], unique=True)
        logger.info("Created indexes for buggy/non-buggy PR collections")

    def _get_commit_date(self, commit_sha: str) -> datetime:
        """
        Get the commit date from the git repository.
        
        :param commit_sha: SHA of the commit
        :return: Datetime of the commit
        """
        if not self.repo_path:
            return None
        
        try:
            for commit in Repository(self.repo_path, single=commit_sha).traverse_commits():
                return commit.committer_date
        except Exception as e:
            logger.debug(f"Could not get commit date for {commit_sha[:10]}: {e}")
            return None

    def _is_commit_from_pr(self, commit_sha: str, pr_document: dict) -> bool:
        """
        Check if a commit was created FOR this PR (not a direct commit merged later).
        
        :param commit_sha: SHA of the commit
        :param pr_document: PR document from MongoDB
        :return: True if commit was created for this PR
        """
        if not self.repo_path:
            # If we can't validate, be conservative and accept it
            return True
        
        try:
            commit_date = self._get_commit_date(commit_sha)
            if not commit_date:
                return True  # Can't determine, assume valid
            
            # PR creation date
            pr_created = datetime.fromisoformat(pr_document['createdAt'].replace('Z', '+00:00'))
            
            # Commit should be created after PR creation (with 1 day tolerance for timezone issues)
            tolerance = timedelta(days=1)
            return commit_date >= (pr_created - tolerance)
            
        except Exception as e:
            logger.debug(f"Could not validate commit origin for {commit_sha[:10]}: {e}")
            return True  # Can't determine, assume valid

    def map_commits_to_prs(
        self,
        only_merged: bool = None,
        observation_period_years: int = None,
        validate_commit_origin: bool = None,
        require_observation_for_buggy: bool = None
    ):
        """
        Iterates through SZZ results and finds the PR associated with each
        bug-introducing commit with strict criteria.
        
        :param only_merged: Only consider MERGED PRs (default: True)
        :param observation_period_years: Minimum age for PRs (default: 2 years)
        :param validate_commit_origin: Check if commit was created for PR (default: True)
        """
        # Resolve defaults from config if caller passed None
        if only_merged is None:
            only_merged = bool(get_mapping('only_merged', True))
        if observation_period_years is None:
            observation_period_years = int(get_mapping('observation_period_years', DEFAULT_OBSERVATION_PERIOD_YEARS))
        if validate_commit_origin is None:
            validate_commit_origin = bool(get_mapping('validate_commit_origin', True))
        if require_observation_for_buggy is None:
            require_observation_for_buggy = bool(get_mapping('require_observation_for_buggy_prs', DEFAULT_REQUIRE_OBSERVATION_FOR_BUGGY))

        # Calculate cutoff date for observation period
        # Use timezone-aware cutoff to avoid comparisons between naive and aware datetimes
        cutoff_date = self.as_of - timedelta(days=365 * observation_period_years)
        logger.info("Starting PR mapping: only_merged=%s observation_years=%d validate_origin=%s", only_merged, observation_period_years, validate_commit_origin)

        bug_introducing_commits = self.szz_collection.distinct("bug_introducing_commit")
        logger.info("Found %d unique bug-introducing commits to map", len(bug_introducing_commits))

        mapped_count = 0
        direct_commits = 0
        too_recent = 0
        wrong_state = 0
        wrong_origin = 0
        
        for commit_sha in bug_introducing_commits:
            # Build query for PR lookup
            # Check both: individual commits AND merge commit (for squash merges)
            query = {
                "$or": [
                    {"commits.sha": commit_sha},
                    {"merge_commit_sha": commit_sha}
                ]
            }
            # Rebased inner SHAs can differ from the VCS SHA. PR-SZZ records
            # the reconstructed PR explicitly while retaining canonical SHAs.
            reconstructed = self.szz_collection.distinct('introducing_pr_number', {
                'bug_introducing_commit': commit_sha, 'szz_method': 'pr-szz'})
            reconstructed = [number for number in reconstructed if number is not None]
            
            # Add state filter
            if only_merged:
                query["state"] = "MERGED"
            
            # Find the PR that contains this commit
            if reconstructed:
                reconstructed_query = {'pr_number': {'$in': reconstructed}}
                if only_merged:
                    reconstructed_query['state'] = 'MERGED'
                pr = self.pr_collection.find_one(reconstructed_query)
            else:
                pr = self.pr_collection.find_one(query)

            if pr:
                # Enforce state if requested
                if only_merged and pr.get('state') != 'MERGED':
                    wrong_state += 1
                    logger.debug(f"PR #{pr.get('pr_number')} in state {pr.get('state')}; expected MERGED")
                    continue

                # Check if PR is old enough (observation period) only if configured
                merged_at = pr.get('mergedAt') or pr.get('closedAt')
                if not merged_at:
                    logger.debug(f"PR #{pr.get('pr_number')} has no merge/close date, skipping")
                    too_recent += 1
                    continue

                # Parse merged/closed date to datetime for robust comparison
                try:
                    merged_dt = datetime.fromisoformat(merged_at.replace('Z', '+00:00'))
                except Exception:
                    # Fallback: try to parse without timezone and then make it UTC
                    try:
                        merged_dt = datetime.fromisoformat(merged_at)
                    except Exception:
                        logger.debug(f"Could not parse merged/closed date for PR #{pr.get('pr_number')}: {merged_at}")
                        too_recent += 1
                        continue

                # Ensure merged_dt is timezone-aware (assume UTC if unspecified)
                if merged_dt.tzinfo is None:
                    merged_dt = merged_dt.replace(tzinfo=timezone.utc)

                if require_observation_for_buggy:
                    if merged_dt >= cutoff_date:
                        logger.debug(f"PR #{pr.get('pr_number')} too recent ({merged_at[:10]}), skipping (observation required)")
                        too_recent += 1
                        continue

                # Validate commit origin (was it created for this PR?)
                commit_origin_validated = True
                if validate_commit_origin and self.repo_path:
                    commit_origin_validated = self._is_commit_from_pr(commit_sha, pr)
                    if not commit_origin_validated:
                        logger.debug(f"Commit {commit_sha[:10]} is a direct commit, not from PR #{pr['pr_number']}")
                        wrong_origin += 1
                        continue

                # All criteria passed - mark as buggy with actual validation details
                validation_criteria = {
                    "state_merged": pr.get('state') == 'MERGED',
                    "observation_period_met": (not require_observation_for_buggy) or (merged_dt < cutoff_date),
                    "commit_origin_validated": commit_origin_validated
                }

                self._mark_pr_as_buggy(pr, commit_sha, validation_criteria)
                mapped_count += 1

                if mapped_count % 50 == 0:
                    logger.info("Mapped %d buggy PRs so far", mapped_count)
                    
            else:
                direct_commits += 1
        
        logger.info("%s", "="*70)
        logger.info("Mapping complete")
        logger.info("%s", "="*70)
        logger.info("Buggy PRs identified: %d", mapped_count)
        logger.info("Direct commits (no PR): %d", direct_commits)
        logger.info("Did not apply filter") if require_observation_for_buggy else logger.info("Too recent (< %d years): %d", observation_period_years, too_recent)
        logger.info("Wrong state (not MERGED): %d", wrong_state)
        logger.info("Wrong origin (direct commit in PR): %d", wrong_origin)
        logger.info("%s\n", "="*70)

    def _mark_pr_as_buggy(self, pr_document: dict, commit_sha: str, validation_criteria: dict = None):
        """
        Stores the identified buggy PR in a separate collection for clarity
        and further analysis.
        """
        if validation_criteria is None:
            validation_criteria = {
                "state_merged": pr_document.get('state') == 'MERGED',
                "observation_period_met": True,
                "commit_origin_validated": True
            }

        buggy_pr_data = {
            "pr_number": pr_document["pr_number"],
            "title": pr_document["title"],
            "author": pr_document["author"],
            "state": pr_document["state"],
            "createdAt": pr_document["createdAt"],
            "mergedAt": pr_document.get("mergedAt"),
            "closedAt": pr_document.get("closedAt"),
            "bug_introducing_commit": commit_sha,
            "is_buggy": True,
            "szz_method": self.szz_run['method'] if self.szz_run else 'szz',
            "label_confidence": "high",  # Passed all validation criteria
            "validation_criteria": validation_criteria
        }
        
        self.buggy_pr_collection.update_one(
            {"pr_number": pr_document["pr_number"]},
            {"$set": buggy_pr_data},
            upsert=True
        )

    def identify_non_buggy_prs(
        self,
        observation_period_years: int = DEFAULT_OBSERVATION_PERIOD_YEARS,
        only_merged: bool = True
    ):
        """
        Identify non-buggy PRs with strict criteria:
        1. MERGED (actually in codebase)
        2. Old enough (observation period met)
        3. Not in buggy PRs collection
        
        :param observation_period_years: Minimum age for PRs (default: 2 years)
        :param only_merged: Only consider MERGED PRs (default: True)
        """
        # Calculate cutoff date (make timezone-aware to match parsed PR datetimes)
        cutoff_date = self.as_of - timedelta(days=365 * observation_period_years)
        logger.info("Identifying non-buggy PRs: only_merged=%s observation_years=%d", only_merged, observation_period_years)
        
        # Get IDs of buggy PRs to exclude
        buggy_pr_numbers = self.buggy_pr_collection.distinct('pr_number')
        logger.info("Excluding %d buggy PRs", len(buggy_pr_numbers))
        
        # Build lightweight query for candidate non-buggy PRs (exclude buggy PR numbers,
        # optionally filter by state). We'll perform observation-date filtering in Python
        # for robustness because PR date fields may be strings or different formats.
        query = {
            'pr_number': {'$nin': buggy_pr_numbers}
        }

        if only_merged:
            query['state'] = 'MERGED'

        # Clear existing non-buggy collection
        self.non_buggy_pr_collection.delete_many({})

        # Iterate candidates and validate observation period by parsing dates
        non_buggy_cursor = self.pr_collection.find(query)

        count = 0
        for pr in non_buggy_cursor:
            merged_at = pr.get('mergedAt') or pr.get('closedAt')
            if not merged_at:
                # Skip PRs with no date information
                continue

            # Parse merged/closed date into datetime
            try:
                merged_dt = datetime.fromisoformat(merged_at.replace('Z', '+00:00'))
            except Exception:
                try:
                    merged_dt = datetime.fromisoformat(merged_at)
                except Exception:
                    logger.debug(f"Could not parse merged/closed date for PR #{pr.get('pr_number')}: {merged_at}")
                    continue
            # Ensure merged_dt is timezone-aware (assume UTC if unspecified)
            if merged_dt.tzinfo is None:
                merged_dt = merged_dt.replace(tzinfo=timezone.utc)

            # Only accept PRs older than cutoff_date
            if merged_dt < cutoff_date:
                self._mark_pr_as_non_buggy(pr, observation_period_years)
                count += 1

                if count % 500 == 0:
                    logger.info("Processed %d non-buggy PRs", count)
        
        logger.info("%s", "="*70)
        logger.info("Non-buggy PR identification complete")
        logger.info("%s", "="*70)
        logger.info("Non-buggy PRs identified: %d", count)
        logger.info("Buggy PRs: %d", len(buggy_pr_numbers))
        logger.info("Total validated PRs: %d", count + len(buggy_pr_numbers))
        total_validated = count + len(buggy_pr_numbers)
        buggy_rate = (len(buggy_pr_numbers) / total_validated * 100) if total_validated else 0.0
        logger.info("Buggy rate: %.2f%%", buggy_rate)
        logger.info("%s\n", "="*70)

    def _mark_pr_as_non_buggy(self, pr_document: dict, observation_years: int):
        """
        Stores a validated non-buggy PR.
        """
        non_buggy_pr_data = {
            "pr_number": pr_document["pr_number"],
            "title": pr_document["title"],
            "author": pr_document["author"],
            "state": pr_document["state"],
            "createdAt": pr_document["createdAt"],
            "mergedAt": pr_document.get("mergedAt"),
            "closedAt": pr_document.get("closedAt"),
            "is_buggy": False,
            "szz_method": self.szz_run['method'] if self.szz_run else 'szz',
            "label_confidence": "high",  # Survived observation period
            "validation_criteria": {
                "state_merged": pr_document["state"] == "MERGED",
                "observation_period_years": observation_years,
                "no_bugs_found": True
            }
        }
        
        self.non_buggy_pr_collection.update_one(
            {"pr_number": pr_document["pr_number"]},
            {"$set": non_buggy_pr_data},
            upsert=True
        )

def main():
    import argparse

    parser = argparse.ArgumentParser(description="Map Bug-Introducing Commits to PRs with strict criteria")
    parser.add_argument("repo_owner", help="GitHub repository owner.")
    parser.add_argument("repo_name", help="GitHub repository name.")
    parser.add_argument("project_key", help="Jira project key.")
    parser.add_argument("db_name", help="Name of the MongoDB database.")
    parser.add_argument("--repo-path", help="Path to local git repository (for commit validation)", default=None)
    parser.add_argument("--observation-years", type=int, default=int(get_mapping('observation_period_years', DEFAULT_OBSERVATION_PERIOD_YEARS)),
                       help=f"Observation period in years (default: {DEFAULT_OBSERVATION_PERIOD_YEARS})")
    parser.add_argument("--include-closed", action="store_true",
                       help="Include CLOSED PRs (default: only MERGED)")
    parser.add_argument("--skip-validation", action="store_true",
                       help="Skip commit origin validation (faster but less accurate)")
    parser.add_argument("--identify-non-buggy", action="store_true",
                       help="Also identify non-buggy PRs after mapping buggy ones")
    parser.add_argument("--force", action="store_true",
                       help="Force re-mapping even if already done (default: skip if mapping exists)")
    args = parser.parse_args()

    mapper = PRCommitMapper(
        repo_owner=args.repo_owner,
        repo_name=args.repo_name,
        project_key=args.project_key,
        db_name=args.db_name,
        repo_path=args.repo_path
    )
    previous = mapper.db['SZZ_Mapping'].find_one({'_id': mapper.project_key})
    signature = mapper.szz_run.get('signature') if mapper.szz_run else None
    options = {'observation_years': args.observation_years, 'only_merged': not args.include_closed,
               'validate_origin': not args.skip_validation and bool(args.repo_path),
               'require_observation_for_buggy': bool(get_mapping('require_observation_for_buggy_prs', False)),
               'identify_non_buggy': args.identify_non_buggy}
    rebuild = args.force or (mapper.szz_run and (
        not previous or previous.get('signature') != signature or
        previous.get('options') != options or previous.get('status') != 'complete'))
    if rebuild:
        mapper.buggy_pr_collection.delete_many({})
        mapper.non_buggy_pr_collection.delete_many({})
        # Resuming feature extraction after relabeling must not reuse old labels
        # or author-history features computed from the previous label set.
        mapper.db[f'Features_{args.repo_owner}_{args.repo_name}'].delete_many({})
        mapper.db[f'ML_Features_{args.repo_owner}_{args.repo_name}'].delete_many({})
    elif previous:
        mapper.as_of = utc_date(previous['as_of'])
    if mapper.szz_run:
        mapper.db['SZZ_Mapping'].replace_one({'_id': mapper.project_key}, {
            '_id': mapper.project_key, 'signature': signature, 'options': options,
            'as_of': mapper.as_of.isoformat(), 'status': 'running'}, upsert=True)
    
    # Check if mapping already exists (resume capability)
    existing_buggy = mapper.buggy_pr_collection.count_documents({})
    existing_non_buggy = mapper.non_buggy_pr_collection.count_documents({})
    
    logger.info("Database has %d buggy PRs and %d non-buggy PRs", existing_buggy, existing_non_buggy)
    
    # Map buggy PRs (skip if already done unless --force)
    if rebuild or existing_buggy == 0:
        mapper.map_commits_to_prs(
            only_merged=not args.include_closed,
            observation_period_years=args.observation_years,
            validate_commit_origin=not args.skip_validation
        )
    else:
        logger.info("Skipping buggy PR mapping (already done). Use --force to re-run.")
    
    # Identify non-buggy PRs (skip if already done unless --force)
    if args.identify_non_buggy:
        if rebuild or existing_non_buggy == 0:
            mapper.identify_non_buggy_prs(
                observation_period_years=args.observation_years,
                only_merged=not args.include_closed
            )
        else:
            logger.info("Skipping non-buggy PR identification (already done). Use --force to re-run.")

    if mapper.szz_run:
        mapper.db['SZZ_Mapping'].update_one({'_id': mapper.project_key}, {'$set': {'status': 'complete'}})

if __name__ == "__main__":
    main()
