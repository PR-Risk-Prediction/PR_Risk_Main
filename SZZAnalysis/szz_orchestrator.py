"""SZZ orchestrator using PyDriller's native SZZ implementation.

This module sets up the environment and runs the enhanced PyDriller-based SZZ
analyzer. Non-functional edits: shortened header and rely on top-level logging.
"""

import os
import sys
import logging
import pymongo
import json
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
# Import enhanced PyDriller SZZ analyzer (keeps name PyDrillerNativeSZZ for compatibility)
from szz_pydriller_native_enhanced import PyDrillerNativeSZZEnhanced as PyDrillerNativeSZZ

# Use config loader (YAML-first policy)
from config.config_loader import get_mongo_connection_string

# Keep module logger but do not reconfigure root logging here.
logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

# --- Configuration ---
MONGODB_CONNECTION_STRING = get_mongo_connection_string("mongodb://localhost:27017/")
DATABASE_NAME = None

class SZZOrchestrator:
    """Handles the setup and execution of SZZ analysis using PyDriller."""

    def __init__(self, repo_path: str, project_key: str, db_name: str):
        """
        Initializes the SZZ orchestrator.
        :param repo_path: The local path to the git repository to be analyzed.
        :param project_key: The Jira project key (e.g., 'KAFKA').
        :param db_name: The name of the MongoDB database.
        """
        self.repo_path = os.path.abspath(repo_path)
        self.project_key = project_key.upper()
        self.results_dir = os.path.join(os.getcwd(), "szz_results", self.project_key)
        Path(self.results_dir).mkdir(parents=True, exist_ok=True)

        # MongoDB setup
        self.client = pymongo.MongoClient(MONGODB_CONNECTION_STRING)
        self.db = self.client[db_name]
        self.issues_collection = self.db[f"Issues_{self.project_key}"]
        self.szz_collection = self.db[f"SZZ_{self.project_key}"]
        self._ensure_indexes()
        
        # Initialize PyDriller Native SZZ
        self.szz_analyzer = PyDrillerNativeSZZ(self.repo_path, self.project_key)

    def _ensure_indexes(self):
        """Create indexes for the SZZ results collection."""
        try:
            # Try to create indexes, ignore if they already exist with different options
            self.szz_collection.create_index([("bug_introducing_commit", 1)])
        except pymongo.errors.OperationFailure as e:
            if "IndexKeySpecsConflict" in str(e):
                logger.warning("Index already exists with different options. Continuing...")
            else:
                raise
        
        try:
            self.szz_collection.create_index([("bug_fixing_commit", 1)])
        except pymongo.errors.OperationFailure as e:
            if "IndexKeySpecsConflict" in str(e):
                logger.warning("Index already exists with different options. Continuing...")
            else:
                raise
                
        try:
            self.szz_collection.create_index([("issue_key", 1)])
        except pymongo.errors.OperationFailure as e:
            if "IndexKeySpecsConflict" in str(e):
                logger.warning("Index already exists with different options. Continuing...")
            else:
                raise
                
        logger.info("Database indexes for SZZ results ensured.")


    def prepare_issue_data(self) -> dict:
        """
        Prepares the issue data from MongoDB into the format required by PyDriller SZZ.
        
        :return: Dictionary mapping issue keys to their metadata
        """
        # Select Bugs that are resolved/closed. Historically we required
        # `fix_versions` which excluded many issues; accept resolved bugs
        # even if fix_versions is empty to increase coverage.
        bugs = self.issues_collection.find(
           {"issue_type": "Bug","status": {"$in": ["Closed", "Resolved", "Done"]},"resolved": {"$exists": True, "$ne": None},"raw_data.Resolution": {"$in": ["Fixed","Done","Done-Errata","Resolved","Closed"]}},
            {"issue_key": 1,"created": 1,"resolved": 1,"fix_versions": 1,"_id": 0}
            )

        # PyDriller SZZ expects a dictionary with issue keys as keys
        issue_dict = {}
        for bug in bugs:
            # Accept issues that have a resolved date. If fix_versions is missing
            # we still include the issue (many Jira exports omit fix versions).
            resolved = bug.get("resolved")
            if resolved:
                issue_dict[bug["issue_key"]] = {
                    "created": bug.get("created", resolved),
                    "resolutiondate": resolved
                }
        
        logger.info(f"Prepared {len(issue_dict)} issues for SZZ analysis")
        return issue_dict

    def run_szz_analysis(self, issues_dict: dict):
        """
        Runs the PyDriller Native SZZ analysis.
        
        :param issues_dict: Dictionary of issues to analyze
        """
        logger.info("Starting PyDriller Native SZZ analysis...")
        
        # Run the SZZ analysis
        results = self.szz_analyzer.run_szz_analysis(issues_dict)
        
        if not results:
            logger.warning("No bug-introducing commits found!")
            return
        
        # Save results to file
        output_file = os.path.join(self.results_dir, "szz_results.json")
        with open(output_file, 'w') as f:
            json.dump(results, f, indent=2, default=str)
        
        logger.info(f"SZZ analysis complete. Results saved to {output_file}")
        
        # Store results in MongoDB
        self._store_szz_results(results)

    def _store_szz_results(self, results: list):
        """Stores the SZZ analysis results in MongoDB."""
        if not results:
            logger.warning("No results to store")
            return

        operations = []
        for result in results:
            document = {
                "bug_introducing_commit": result["bug_introducing_commit"],
                "bug_fixing_commit": result["bug_fixing_commit"],
                "issue_key": result.get("issue_key", "UNKNOWN"),
                "bug_introducing_date": result.get("bug_introducing_date"),
                "bug_fixing_date": result.get("bug_fixing_date"),
                "bug_introducing_author": result.get("bug_introducing_author"),
                "bug_fixing_author": result.get("bug_fixing_author"),
                "files": result.get("files", []),
                "found_via": result.get("found_by", "unknown"),
                "bug_fixing_commit_message": result.get("bug_fixing_commit_message"),
                "bug_introducing_commit_message": result.get("bug_introducing_commit_message")
            }
            operations.append(
                pymongo.UpdateOne(
                    {
                        "bug_introducing_commit": result["bug_introducing_commit"],
                        "bug_fixing_commit": result["bug_fixing_commit"]
                    },
                    {"$set": document},
                    upsert=True
                )
            )
        
        if operations:
            self.szz_collection.bulk_write(operations)
            logger.info(f"Stored {len(operations)} SZZ results in the database.")


def main():
    import argparse

    parser = argparse.ArgumentParser(description="PyDriller Native SZZ Orchestrator")
    parser.add_argument("repo_path", help="Local path to the git repository.")
    parser.add_argument("project_key", help="Jira project key (e.g., KAFKA).")
    parser.add_argument("db_name", help="Name of the MongoDB database.")
    parser.add_argument("--force", action='store_true', help="Force re-analysis even if results exist")
    args = parser.parse_args()

    orchestrator = SZZOrchestrator(
        repo_path=args.repo_path, 
        project_key=args.project_key,
        db_name=args.db_name
    )
    
    # Check if we already have SZZ results (skip logic)
    if not args.force:
        # Check database first
        db_count = orchestrator.szz_collection.count_documents({})
        if db_count > 0:
            logger.info(f"Database already has {db_count} SZZ results. Skipping analysis.")
            logger.info("To force re-analysis, use --force flag.")
            return
        
        # Check if JSON results file exists and load it
        results_file = os.path.join(orchestrator.results_dir, "szz_results.json")
        if os.path.exists(results_file):
            logger.info(f"Found existing SZZ results file: {results_file}")
            try:
                with open(results_file, 'r') as f:
                    existing_results = json.load(f)
                if existing_results:
                    logger.info(f"Loading {len(existing_results)} results from existing file into database...")
                    orchestrator._store_szz_results(existing_results)
                    logger.info("SZZ results loaded from existing file. Skipping re-analysis.")
                    return
            except Exception as e:
                logger.warning(f"Could not load existing results file: {e}. Proceeding with analysis...")
    
    # Step 1: Prepare issue data from MongoDB
    issues_dict = orchestrator.prepare_issue_data()
    
    if not issues_dict:
        logger.error("No issues found in database. Please run issue collection first.")
        return
    
    # Step 2: Run PyDriller Native SZZ analysis
    orchestrator.run_szz_analysis(issues_dict)

    logger.info("SZZ orchestration finished.")

if __name__ == "__main__":
    main()
