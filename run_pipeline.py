"""Main orchestrator to run the PRism data-collection and feature-extraction pipeline.

This script invokes the collection, SZZ analysis, mapping and feature extraction
steps in sequence. It is an entry point for end-to-end runs and accepts simple
CLI arguments to select repository/project targets.
"""

import subprocess
import os
import sys
import logging
import argparse
from config.config_loader import get_jira_base_url
from dotenv import load_dotenv

logger = logging.getLogger(__name__)

# Load .env into the environment so subprocesses see the same variables
load_dotenv()

def run_command(command: list, env: dict = None):
    """Runs a command and logs its output. Accepts an optional env dict."""
    logger.info(f"Running command: {' '.join(command)}")
    try:
        subprocess.run(command, check=True, env=env)
    except subprocess.CalledProcessError as e:
        logger.error(f"Command failed with error: {e}")
        raise

def clone_repo_if_not_exists(repo_owner: str, repo_name: str, repo_path: str):
    """Clones the repository if it doesn't exist locally."""
    if os.path.isdir(repo_path):
        logger.info(f"Repository already exists at {repo_path}. Skipping clone.")
        return
    
    logger.info(f"Repository not found at {repo_path}. Cloning...")
    repo_url = f"https://github.com/{repo_owner}/{repo_name}.git"
    clone_cmd = ["git", "clone", repo_url, repo_path]
    run_command(clone_cmd)
    logger.info("Repository cloned successfully.")


def main():
    parser = argparse.ArgumentParser(description="PRism Data Collection Pipeline")
    parser.add_argument("repo_owner", help="GitHub repository owner (e.g., 'apache').")
    parser.add_argument("repo_name", help="GitHub repository name (e.g., 'spark').")
    parser.add_argument("project_key", help="Jira project key (e.g., 'SPARK').")
    parser.add_argument("repo_path", help="Local path to the cloned git repository.")
    parser.add_argument("db_name", help="Name of the MongoDB database to use.")
    args = parser.parse_args()

    repo_owner = args.repo_owner
    repo_name = args.repo_name
    project_key = args.project_key
    repo_path = args.repo_path
    db_name = args.db_name or (f"{repo_owner}_{repo_name}")
    logger.info("Using MongoDB database: %s", db_name)

    # --- Pipeline Steps ---
    
    # Ensure the repository is cloned before proceeding
    clone_repo_if_not_exists(repo_owner, repo_name, repo_path)
    
    # 1. Collect Jira Issues (single bulk query per project)
    logger.info("--- Step 1: Collecting Jira Issues (single bulk query) ---")

    jira_env = os.environ.copy()
    configured_jira = get_jira_base_url()
    if repo_owner.lower() == 'apache' and configured_jira and 'jenkins' in configured_jira:
        jira_env['JIRA_BASE_URL'] = 'https://issues.apache.org/jira'
        logger.info("Overriding JIRA_BASE_URL for apache owner to %s", jira_env['JIRA_BASE_URL'])

    jira_cmd = [
        sys.executable, "DataCollection/IssueCollection/jira_issue_collector.py",
        project_key,
        db_name
    ]
    run_command(jira_cmd, env=jira_env)

    # 2. Collect GitHub PRs
    logger.info("--- Step 2: Collecting GitHub PRs ---")
    # If no GitHub tokens are present in the environment, skip PR collection
    # and continue (avoids noisy failures). Tokens may be provided via
    # GITHUB_TOKENS (comma-separated) or env vars starting with GITHUB_TOKEN.
    tokens_present = os.getenv('GITHUB_TOKENS') is not None or any(k.startswith('GITHUB_TOKEN') for k in os.environ)
    if not tokens_present:
        logger.warning("No GitHub tokens found in environment; skipping PR collection. Set GITHUB_TOKENS or GITHUB_TOKEN env vars to enable PR collection.")
    else:
        pr_cmd = [
            sys.executable, "DataCollection/PRCollection/github_pr_collector.py",
            repo_owner,
            repo_name,
            db_name
        ]
        run_command(pr_cmd)

    # 3. Run SZZ Analysis
    logger.info("--- Step 3: Running SZZ Analysis ---")
    szz_cmd = [
        sys.executable, "SZZAnalysis/szz_orchestrator.py",
        repo_path,
        project_key,
        db_name
    ]
    run_command(szz_cmd)

    # 4. Map Commits to PRs
    logger.info("--- Step 4: Mapping Commits to PRs ---")
    map_cmd = [
        sys.executable, "Mapping/pr_commit_mapper.py",
        repo_owner,
        repo_name,
        project_key,
        db_name,
        "--identify-non-buggy"  # Also identify non-buggy PRs
    ]
    run_command(map_cmd)

    # 5. Extract Comprehensive Features
    logger.info("--- Step 5: Extracting Comprehensive Features ---")
    feature_cmd = [
        sys.executable, "FeatureExtraction/comprehensive_feature_extractor.py",
        "--repo-owner", repo_owner,
        "--repo-name", repo_name,
        "--project-key", project_key,
        "--db-name", db_name,
        "--workers", "4"  # Parallel workers for speed
    ]
    run_command(feature_cmd)
    
    # 6. Create ML-Ready Dataset (filter doc-only and trivial PRs)
    logger.info("--- Step 6: Creating ML-Ready Dataset ---")
    filter_cmd = [
        sys.executable, "FeatureExtraction/ml_data_filter.py",
        "--repo-owner", repo_owner,
        "--repo-name", repo_name,
        "--project-key", project_key,
        "--db-name", db_name,
        "--create-collection"
    ]
    run_command(filter_cmd)

    logger.info("==== Pipeline finished successfully! ====")
    logger.info("")
    logger.info(f"Collections created in '{db_name}' database:")
    logger.info(f"  - PRs_{repo_name}: Raw PR data")
    logger.info(f"  - Issues_{project_key}: Raw issue data")
    logger.info(f"  - Buggy_PRs_{repo_name}: Validated buggy PRs")
    logger.info(f"  - NonBuggy_PRs_{repo_name}: Validated non-buggy PRs")
    logger.info(f"  - Features_{repo_name}: All 134 features extracted")
    logger.info(f"  - ML_Features_{repo_name}: Filtered ML-ready features (no docs/trivial PRs)")
    logger.info("")
    logger.info("Next steps:")
    logger.info("  1. Analyze dataset: python FeatureExtraction/ml_data_filter.py --analyze")
    logger.info("  2. Export to CSV: python FeatureExtraction/ml_data_filter.py --export ml_dataset.csv")
if __name__ == "__main__":
    main()
