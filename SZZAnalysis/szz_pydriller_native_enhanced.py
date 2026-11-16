"""
Enhanced SZZ Implementation using PyDriller's NATIVE SZZ Framework.

This module is a thin copy of `szz_pydriller_native.py` but it persists
the SZZ results into a MongoDB collection with the suffix `_enhanced`.

Collection name used: `SZZ_<PROJECT_KEY>_enhanced` (e.g., `SZZ_JENKINS_enhanced`).
Database and connection are read from the environment variables
`MONGODB_CONNECTION_STRING` (defaults to `mongodb://localhost:27017/`)
and `MONGODB_DB_NAME` (defaults to `prism_results`).
"""

import logging
from typing import List, Dict, Set
from pydriller import Repository
from pydriller.git import Git
import re
import os
from pymongo import MongoClient
import datetime
from pathlib import Path
from config.config_loader import get_szz_regex, get_szz_list, get_mongo_connection_string, get_db_name, format_collection

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)


class PyDrillerNativeSZZEnhanced:
    """
    SZZ implementation using PyDriller's native ChangeSet framework.

    This variant stores SZZ results into MongoDB with an `_enhanced` suffix.
    """

    # Line-based blame is undefined for these artifacts. Some older PDFs are
    # not recognized as binary by Git/PyDriller and otherwise produce deleted
    # line numbers outside the blame output.
    BINARY_SUFFIXES = {
        '.7z', '.avi', '.bin', '.bmp', '.class', '.dll', '.doc', '.docx',
        '.exe', '.gif', '.gz', '.ico', '.jar', '.jpeg', '.jpg', '.mov',
        '.mp3', '.mp4', '.o', '.obj', '.pdf', '.png', '.ppt', '.pptx',
        '.pyc', '.so', '.tar', '.tif', '.tiff', '.war', '.webp', '.xls',
        '.xlsx', '.zip',
    }

    @classmethod
    def _supports_line_blame(cls, modification) -> bool:
        path = modification.old_path or modification.new_path or ''
        return Path(path).suffix.lower() not in cls.BINARY_SUFFIXES

    def __init__(self, repo_path: str, project_key: str, persist: bool = True):
        """
        Initialize the PyDriller native SZZ analyzer.

        :param repo_path: Path to the Git repository
        :param project_key: Jira project key (e.g., 'KAFKA')
        """
        self.repo_path = os.path.abspath(repo_path)
        self.project_key = project_key.upper()

        # MongoDB setup (use centralized config helpers)
        mongo_uri = get_mongo_connection_string('mongodb://localhost:27017/')
        resolved_db_env = get_db_name()
        try:
            if not persist:
                raise ConnectionError("Persistence is managed by the orchestrator")
            self.mongo_client = MongoClient(mongo_uri)
            # quick connectivity check
            self.mongo_client.server_info()

            # Determine DB name to write into. Priority:
            # 1) MONGODB_DB_NAME env var / config if provided (get_db_name())
            # 2) If any existing DB contains a collection named according to naming.templates.szz, use that DB
            # 3) Fallback to 'prism_results'
            if resolved_db_env:
                self.mongo_db_name = resolved_db_env
            else:
                # Try to determine candidate collection name from templates
                try:
                    candidate_coll = format_collection('szz', PROJECT_KEY=self.project_key)
                except Exception:
                    candidate_coll = f"SZZ_{self.project_key}"

                found_db = None
                for dbname in self.mongo_client.list_database_names():
                    try:
                        if candidate_coll in self.mongo_client[dbname].list_collection_names():
                            found_db = dbname
                            break
                    except Exception:
                        # ignore DBs we can't access
                        continue
                self.mongo_db_name = found_db or 'prism_results'

            logger.info(f"Connected to MongoDB at {mongo_uri}, target DB={self.mongo_db_name}")
        except Exception as e:
            if persist:
                logger.warning(f"Could not connect to MongoDB ({mongo_uri}): {e}. Writes will fail.")
            self.mongo_client = None
            self.mongo_db_name = resolved_db_env or 'prism_results'

        # Precompile minimal patterns: only full-issue-key and an optional
        # user-provided "bug_fixing_commit_regex" from YAML. The project wants
        # to avoid multi-level heuristics and rely only on full-key matches and
        # this customizable regex.
        issue_key_pattern = get_szz_regex('issue_key_regex', rf"\b{self.project_key}-(\d+)\b")
        self.issue_pattern = re.compile(issue_key_pattern.replace('{PROJECT_KEY}', re.escape(self.project_key)), re.IGNORECASE)

        # Optional custom regex to identify bug-fixing commits. This should be
        # provided in pipeline_config.yml under `szz.bug_fixing_commit_regex`.
        # The regex may capture either a full issue key (e.g. KAFKA-1234) or a
        # numeric id. Support for named groups `issue` or `number` is provided,
        # but any capturing group will be accepted (first non-empty group).
        self.custom_bug_fixing_regex = get_szz_regex('bug_fixing_commit_regex', None)
        if self.custom_bug_fixing_regex:
            try:
                pattern_text = self.custom_bug_fixing_regex.replace('{PROJECT_KEY}', re.escape(self.project_key))
                self.custom_bug_fixing_re = re.compile(pattern_text, re.IGNORECASE)
            except Exception:
                logger.warning("Invalid custom bug_fixing_commit_regex in config; ignoring it.")
                self.custom_bug_fixing_re = None
        else:
            self.custom_bug_fixing_re = None

        # lightweight hex-sha detector (used as a guard in commit scanning)
        self.hex_sha_re = re.compile(get_szz_regex('hex_sha_regex', r"\b[0-9a-f]{7,40}\b"), re.IGNORECASE)

        # Keep an optional list of extra issue-key patterns but they are not used
        # for matching bug-fixing commits per user's request (left for backward
        # compatibility if callers want to use them elsewhere).
        self.extra_issue_key_patterns = [re.compile(p.replace('{PROJECT_KEY}', re.escape(self.project_key)), re.IGNORECASE) for p in get_szz_list('extra_issue_key_regexes', [])]
        self.diagnostics = {}

    def find_bug_fixing_commits(self, issue_keys: Set[str]) -> Dict[str, List[Dict[str, str]]]:
        """
        Find commits that fix the given issues by searching commit messages.

        :param issue_keys: Set of issue keys to search for (e.g., {'KAFKA-1234', 'KAFKA-5678'})
        :return: Dictionary mapping issue keys to lists of fixing commit hashes
        """
        logger.info(f"Searching for bug-fixing commits in {self.repo_path}")
        logger.info(f"Looking for {len(issue_keys)} issues")

        # Map issue_key -> list of dicts {hash: <commit>, found_by: 'full_key'|'custom'}
        issue_to_commits = {key: [] for key in issue_keys}

        # Build numeric ID -> issue key mapping
        num_to_issue_keys = {}
        for k in issue_keys:
            m = re.search(r"(\d+)$", k)
            if m:
                num = m.group(1)
                num_to_issue_keys.setdefault(num, []).append(k)

        # Counters for diagnostics (we only track full_key and custom regex matches)
        matched_counters = {
            'full_key': 0,
            'custom': 0
        }
        commit_count = 0

        # Traverse all commits in the repository
        for commit in Repository(self.repo_path).traverse_commits():
            commit_count += 1
            if commit_count % 1000 == 0:
                logger.info(f"Processed {commit_count} commits...")

            msg = commit.msg or ""
            # quick guard: if the message contains many hex-like tokens, skip generic matching
            if len(self.hex_sha_re.findall(msg)) > 3:
                continue

            # 1) Direct project-key matches (e.g., PROJECT-1234)
            for match in self.issue_pattern.findall(msg):
                issue_key = f"{self.project_key}-{match}"
                if issue_key in issue_keys and all(entry['hash'] != commit.hash for entry in issue_to_commits[issue_key]):
                    issue_to_commits[issue_key].append({'hash': commit.hash, 'found_by': 'full_key'})
                    matched_counters['full_key'] += 1

            # 2) Custom user-provided regex (if present). The regex can capture
            # either a full issue key or a numeric id; support named groups
            # `issue` or `number`, or fallback to the first capturing group.
            if self.custom_bug_fixing_re:
                for m in self.custom_bug_fixing_re.finditer(msg):
                    captured = None
                    # prefer named groups if available
                    try:
                        gd = m.groupdict()
                        if 'issue' in gd and gd['issue']:
                            captured = gd['issue']
                        elif 'number' in gd and gd['number']:
                            captured = gd['number']
                    except Exception:
                        gd = {}

                    if not captured:
                        # pick first non-empty capturing group if any
                        groups = m.groups()
                        for g in groups:
                            if g:
                                captured = g
                                break

                    if not captured:
                        # as a last resort use the whole match
                        captured = m.group(0)

                    if not captured:
                        continue

                    # Normalize and check: if captured looks like full key, use directly
                    fk_match = re.match(rf"^{re.escape(self.project_key)}-\d+$", captured, re.IGNORECASE)
                    if fk_match:
                        issue_key = captured.upper()
                        if issue_key in issue_keys and all(entry['hash'] != commit.hash for entry in issue_to_commits[issue_key]):
                            issue_to_commits[issue_key].append({'hash': commit.hash, 'found_by': 'custom'})
                            matched_counters['custom'] += 1
                    else:
                        # If numeric, map via numeric id to full issue keys
                        num_m = re.search(r"(\d+)", captured)
                        if num_m:
                            num = num_m.group(1)
                            possible = num_to_issue_keys.get(num, [])
                            for issue_key in possible:
                                if issue_key in issue_keys and all(entry['hash'] != commit.hash for entry in issue_to_commits[issue_key]):
                                    issue_to_commits[issue_key].append({'hash': commit.hash, 'found_by': 'custom'})
                                    matched_counters['custom'] += 1

        # Filter out issues with no commits found
        found_issues = {k: v for k, v in issue_to_commits.items() if v}
        logger.info(f"Found {len(found_issues)} issues with bug-fixing commits")
        logger.info(f"Total bug-fixing commits found: {sum(len(v) for v in found_issues.values())}")
        logger.debug(f"Match counters: {matched_counters}")

        return found_issues

    def run_szz_analysis(
        self,
        issues_with_dates: Dict[str, Dict]
    ) -> List[Dict]:
        """
        Complete SZZ analysis using PyDriller's native Git.get_commits_last_modified_lines().

        This variant also persists results into MongoDB collection `SZZ_<PROJECT>_enhanced`.

        :param issues_with_dates: Dictionary mapping issue keys to their metadata
                                  Format: {'KAFKA-1234': {'created': '...', 'resolutiondate': '...'}}
        :return: List of SZZ results
        """
        logger.info("Starting PyDriller NATIVE SZZ analysis (enhanced) using Git.get_commits_last_modified_lines()")

        # Step 1: Find bug-fixing commits
        issue_keys = set(issues_with_dates.keys())
        issue_to_commits = self.find_bug_fixing_commits(issue_keys)
        self.fixing_links = issue_to_commits
        self.diagnostics = {
            'issues_with_fixes': len(issue_to_commits),
            'errors': [],
            'unsupported_files': [],
        }

        if not issue_to_commits:
            logger.warning("No bug-fixing commits found!")
            return []

        # Step 2: Use PyDriller's native Git.get_commits_last_modified_lines() for SZZ
        results = []

        # Get all unique fixing commit hashes
        all_fixing_commits = set()
        commit_to_issue = {}
        commit_found_by = {}
        for issue_key, commits in issue_to_commits.items():
            for entry in commits:
                commit_hash = entry.get('hash') if isinstance(entry, dict) else entry
                all_fixing_commits.add(commit_hash)
                commit_to_issue.setdefault(commit_hash, []).append(issue_key)
                # record detection source if available
                if isinstance(entry, dict):
                    commit_found_by[commit_hash] = entry.get('found_by', 'unknown')
                else:
                    commit_found_by[commit_hash] = 'unknown'

        logger.info(f"Analyzing {len(all_fixing_commits)} bug-fixing commits using native SZZ")

        # Initialize Git object for SZZ analysis
        git_repo = Git(self.repo_path)

        # Process each fixing commit
        processed = 0
        for fix_commit_hash in all_fixing_commits:
            try:
                # Get the commit object
                fix_commit = git_repo.get_commit(fix_commit_hash)

                # Analyze eligible files separately. Besides allowing binary
                # artifacts to be excluded, this keeps one bad artifact from
                # hiding valid results for every other file in the commit.
                bug_introducing_commits_by_file = {}
                for modification in fix_commit.modified_files:
                    if not self._supports_line_blame(modification):
                        skipped_path = modification.old_path or modification.new_path
                        self.diagnostics['unsupported_files'].append({
                            'commit': fix_commit_hash,
                            'file': skipped_path,
                        })
                        continue
                    file_results = git_repo.get_commits_last_modified_lines(
                        fix_commit, modification
                    )
                    for file_path, hashes in file_results.items():
                        bug_introducing_commits_by_file.setdefault(file_path, set()).update(hashes)

                # Process each file and its bug-introducing commits
                for file_path, bug_commit_hashes in bug_introducing_commits_by_file.items():
                    for bug_commit_hash in bug_commit_hashes:
                        try:
                            # Get bug-introducing commit details
                            bug_commit = git_repo.get_commit(bug_commit_hash)

                            result = {
                                'bug_introducing_commit': bug_commit_hash,
                                'bug_fixing_commit': fix_commit_hash,
                                'issue_key': commit_to_issue[fix_commit_hash][0],
                                'issue_keys': sorted(commit_to_issue[fix_commit_hash]),
                                'found_by': commit_found_by.get(fix_commit_hash, 'unknown'),
                                'bug_introducing_date': bug_commit.committer_date,
                                'bug_fixing_date': fix_commit.committer_date,
                                'bug_introducing_author': bug_commit.author.name if bug_commit.author else None,
                                'bug_fixing_author': fix_commit.author.name if fix_commit.author else None,
                                'file_path': file_path,
                                'inserted_at': datetime.datetime.now(datetime.timezone.utc),
                                'bug_fixing_commit_message': fix_commit.msg,
                                'bug_introducing_commit_message': bug_commit.msg,
                            }
                            results.append(result)
                        except Exception as e:
                            self.diagnostics['errors'].append({'commit': bug_commit_hash, 'error': str(e)})
                            logger.error("Error getting bug-introducing commit %s: %s", bug_commit_hash, e)
                            continue

                processed += 1
                if processed % 100 == 0:
                    logger.info(f"Processed {processed}/{len(all_fixing_commits)} commits, found {len(results)} bug-introducing commits")

            except Exception as e:
                self.diagnostics['errors'].append({'commit': fix_commit_hash, 'error': str(e)})
                logger.error("Error processing fixing commit %s: %s", fix_commit_hash, e)
                continue

        logger.info(f"SZZ analysis complete. Found {len(results)} bug-introducing commits from {processed} fixing commits")
        if self.diagnostics['errors']:
            examples = '; '.join(
                f"{entry['commit']}: {entry['error']}"
                for entry in self.diagnostics['errors'][:3]
            )
            raise RuntimeError(
                f"SZZ could not analyze {len(self.diagnostics['errors'])} commits; "
                f"check repository history before labeling negatives. Errors: {examples}"
            )

        # Persist results to MongoDB collection with _enhanced suffix
        if self.mongo_client and results:
            try:
                db = self.mongo_client[self.mongo_db_name]
                try:
                    coll_name = format_collection('szz_enhanced', PROJECT_KEY=self.project_key)
                except Exception:
                    coll_name = f"SZZ_{self.project_key}_enhanced"
                coll = db[coll_name]
                # insert_many returns InsertManyResult; ignore for now
                coll.insert_many(results)
                logger.info(f"Inserted {len(results)} SZZ results into {self.mongo_db_name}.{coll_name}")
            except Exception as e:
                logger.warning(f"Failed to write SZZ results to MongoDB: {e}")

        return results


def main():
    """
    Test the PyDriller native SZZ enhanced implementation.
    """
    import argparse
    parser = argparse.ArgumentParser(description="PyDriller Native SZZ Analysis (enhanced)")
    parser.add_argument("repo_path", help="Path to the Git repository")
    parser.add_argument("project_key", help="Jira project key (e.g., KAFKA)")
    parser.add_argument("--issues", nargs="+", help="List of issue keys to analyze")
    args = parser.parse_args()

    szz = PyDrillerNativeSZZEnhanced(args.repo_path, args.project_key)

    # Create a dummy issues dict for testing
    issues = {key: {'created': '', 'resolutiondate': ''} for key in args.issues}

    results = szz.run_szz_analysis(issues)

    logger.info("%s", "="*80)
    logger.info("Found %d bug-introducing commits using PyDriller SZZ (enhanced)", len(results))
    logger.info("%s", "="*80)

    for result in results[:10]:  # Show first 10
        logger.info("Issue: %s", result.get('issue_key'))
        logger.info("  Bug-introducing commit: %s", (result.get('bug_introducing_commit') or '')[:10])
        logger.info("  Bug-fixing commit: %s", (result.get('bug_fixing_commit') or '')[:10])
        if result.get('bug_introducing_author'):
            logger.info("  Author: %s", result.get('bug_introducing_author'))


if __name__ == "__main__":
    main()
