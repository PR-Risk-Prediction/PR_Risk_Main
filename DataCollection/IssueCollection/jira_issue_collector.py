"""Fast Jira bulk CSV exporter for project-wide issue dumps.

Uses Jira CSV bulk export to obtain large issue sets efficiently. This
module focuses on robustness and throughput; see README for usage notes.
"""

import requests
import os
import sys
import getpass
import urllib.parse
import pandas as pd
from pathlib import Path
import pymongo
import logging
from datetime import datetime
from typing import Dict, List, Optional
import time

# Config loader
from config.config_loader import (
    get,
    get_jira_base_url,
    get_batch_size,
    get_output_dir,
    get_mongo_connection_string,
    get_db_name,
    format_collection,
)

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')


logger = logging.getLogger(__name__)

# --- Configuration ---
# Values are resolved at runtime; environment variables take precedence.

class JiraIssueCollector:
    """High-speed Jira bulk collector using CSV exports"""
    
    def __init__(self, project_key: str, db_name: str):
        """
        Initialize the collector for a specific Jira project.
        :param project_key: The Jira project key (e.g., 'KAFKA', 'SPARK').
        :param db_name: The name of the MongoDB database.
        """
        self.project_key = project_key.upper()

        # Load config and resolve Jira + Mongo settings (YAML-first)
        cfg_base_url = get_jira_base_url(None)

        self.base_url = cfg_base_url or "https://issues.jenkins.io"

        mongo_conn = get_mongo_connection_string("mongodb://localhost:27017/")
        self.db_name = get_db_name(self.project_key, db_name)

        # Output / batch size
        cfg_output_dir = get_output_dir(None)
        self.output_dir = os.path.join(cfg_output_dir or "jira_bulk_exports", self.project_key)

        cfg_batch = get_batch_size(None)
        self.batch_size = int(cfg_batch or 1000)

        # MongoDB setup
        self.client = pymongo.MongoClient(mongo_conn)
        self.db = self.client[self.db_name]

        # Use central naming template when available
        try:
            coll_name = format_collection('issues', PROJECT_KEY=self.project_key)
        except Exception:
            coll_name = f"Issues_{self.project_key}"
        self.issues_collection = self.db[coll_name]

        # Performance tracking
        self.stats = {
            "total_downloaded": 0,
            "total_processed": 0,
            "total_stored": 0,
            "download_time": 0,
            "processing_time": 0,
            "storage_time": 0
        }

        # Create session for HTTP requests
        self.session = requests.Session()

        # Create output directory
        Path(self.output_dir).mkdir(parents=True, exist_ok=True)

        # Ensure indexes
        self._ensure_indexes()

        logger.info(f"Jira Issue Collector initialized for project: {self.project_key}")

    def _get_jql_queries(self) -> Dict[str, str]:
        """Return only a single JQL: all issues in the project.

        We intentionally keep this minimal: the collector will only download
        the entire project issues in one query (no type filters).
        """
        # Prefer configured JQL if present, otherwise fallback to the previous default
        cfg_all = get('jira.jql_queries.all_issues', None)
        if cfg_all:
            return {"all_issues": cfg_all.format(PROJECT_KEY=self.project_key)}

        return {
            "all_issues": f"project = {self.project_key} ORDER BY key ASC"
        }

    def _ensure_indexes(self):
        """Create database indexes for performance"""
        try:
            self.issues_collection.create_index([("issue_key", 1)], unique=True)
            self.issues_collection.create_index([("issue_type", 1)])
            self.issues_collection.create_index([("status", 1)])
            self.issues_collection.create_index([("created", 1)])
            logger.info("Database indexes created")
        except Exception as e:
            logger.warning(f"Index creation warning: {e}")
    
    def authenticate(self, username: str = None, password: str = None) -> bool:
        """Authenticate with Jira (optional but recommended)"""
        if not username:
            logger.info("A Jira account is highly recommended for bulk exports.")
            username = input("Enter your Apache Jira Username (or press Enter for anonymous): ")
        
        if username:
            if not password:
                password = getpass.getpass("Enter your Apache Jira Password (or API Token): ")
            
            self.session.auth = (username, password)
            
            # Test authentication
            logger.info("Testing authentication...")
            try:
                login_check_url = f"{self.base_url}/secure/Dashboard.jspa"
                response = self.session.head(login_check_url, timeout=30)
                response.raise_for_status()
                logger.info("Authentication successful")
                return True
            except Exception as e:
                logger.warning(f"Authentication test failed: {e}")
                logger.warning(
                    "Continuing anonymously. Note that credentials for one Jira tenant "
                    "(e.g. an Atlassian Cloud token) are not valid on another (e.g. Apache's "
                    "self-hosted Jira), which reads fine anonymously."
                )
                self.session.auth = None
                return True
        else:
            logger.warning("Attempting anonymous download (may fail for large datasets)")
            return True
    
    def get_total_issues(self, jql_query: str) -> int:
        """Get total number of issues matching the JQL query"""
        logger.info("Fetching total number of issues...")
        # Use the new Jira REST JQL endpoint (/rest/api/3/search/jql) because
        # older search endpoints may be removed or restricted for some tenants.
        search_url = f"{self.base_url}/rest/api/3/search/jql"

        headers = {"Accept": "application/json", "Content-Type": "application/json"}

        # Try multiple payload shapes to be compatible with different Jira tenants
        payload_variants = [
            {"query": jql_query, "startAt": 0, "maxResults": 0},
            {"jql": jql_query, "startAt": 0, "maxResults": 0},
        ]

        for payload in payload_variants:
            try:
                response = self.session.post(search_url, json=payload, headers=headers, timeout=30)
                if response.status_code == 400:
                    # Try next variant
                    try:
                        err = response.json()
                    except Exception:
                        err = response.text
                    logger.debug("Search jql returned 400 with payload %s: %s", payload.keys(), err)
                    continue

                response.raise_for_status()
                data = response.json()
                total = data.get("total", -1)
                logger.info(f"Total issues found: {total:,}")
                return total
            except Exception as e:
                logger.debug("Attempt with payload keys %s failed: %s", list(payload.keys()), e)
                continue

        # As a final fallback try the older search endpoint with query params
        try:
            fallback_url = f"{self.base_url}/rest/api/3/search"
            params = {"jql": jql_query, "startAt": 0, "maxResults": 0}
            resp = self.session.get(fallback_url, params=params, headers={"Accept": "application/json"}, timeout=30)
            resp.raise_for_status()
            data = resp.json()
            total = data.get("total", -1)
            logger.info(f"Total issues found (fallback): {total:,}")
            return total
        except Exception as e:
            logger.error(f"Error fetching total issues: {e}")
            return -1
    
    def download_issues_bulk(self, jql_query: str, query_name: str = "default") -> List[str]:
        """Download all issues matching JQL query in batches using CSV export"""
        logger.info(f"Starting bulk download for: {query_name}")
        start_time = time.time()
        
        total_issues = self.get_total_issues(jql_query)
        unknown_total = False
        if total_issues <= 0:
            logger.warning("Could not determine total issues via REST; proceeding with CSV download until pages indicate completion")
            unknown_total = True

        batch_files = []
        batch_num = 1
        start_at = 0

        # Continue until we have downloaded all pages; if total is unknown, rely on
        # the per-page heuristics (small file detection / HTTP errors) to stop.
        while True:
            if not unknown_total and start_at >= total_issues:
                break
            logger.info(f"Downloading batch #{batch_num} (starting from {start_at:,})")
            
            encoded_jql = urllib.parse.quote(jql_query)

            export_url = (
                f"{self.base_url}/sr/jira.issueviews:searchrequest-csv-all-fields/temp/SearchRequest.csv"
                f"?jqlQuery={encoded_jql}"
                f"&tempMax={self.batch_size}"
                f"&pager/start={start_at}"
            )
            
            try:
                # Increased timeout for large datasets, with retry logic
                max_retries = 3
                for retry in range(max_retries):
                    try:
                        response = self.session.get(export_url, stream=True, timeout=300)
                        response.raise_for_status()
                        break
                    except Exception as retry_error:
                        if retry < max_retries - 1:
                            wait_time = (retry + 1) * 30
                            logger.warning(f"Retry {retry + 1}/{max_retries} after {wait_time}s: {retry_error}")
                            time.sleep(wait_time)
                        else:
                            raise retry_error
                
                content_preview = response.content[:1000].decode('utf-8', errors='ignore')
                if content_preview.strip().lower().startswith('<!doctype html'):
                    logger.error("Received HTML instead of CSV - authentication may be required.")
                    return []
                
                file_path = os.path.join(self.output_dir, f"{query_name}_batch_{batch_num}.csv")
                
                with open(file_path, 'wb') as f:
                    for chunk in response.iter_content(chunk_size=8192):
                        f.write(chunk)
                
                if os.path.getsize(file_path) < 1100 and batch_num > 1:
                    logger.info("Small file detected - assuming all issues downloaded.")
                    os.remove(file_path)
                    break
                
                batch_files.append(file_path)
                logger.info(f"Downloaded batch #{batch_num} ({os.path.getsize(file_path):,} bytes)")
                
                batch_num += 1
                start_at += self.batch_size
                time.sleep(0.5)
                
            except Exception as e:
                logger.error(f"Error downloading batch #{batch_num}: {e}")
                break
        
        download_time = time.time() - start_time
        self.stats["download_time"] += download_time
        
        logger.info(f"Bulk download completed in {download_time:.2f}s - {len(batch_files)} batches")
        return batch_files
    
    def combine_csv_files(self, batch_files: List[str], final_filename: str) -> Optional[str]:
        """Combine multiple CSV batch files into a single master CSV"""
        if not batch_files:
            logger.warning("No batch files to combine")
            return None
        
        logger.info("Combining batch files into single CSV...")
        start_time = time.time()
        
        try:
            df_list = []
            for file_path in batch_files:
                try:
                    df = pd.read_csv(file_path, on_bad_lines='skip', low_memory=False)
                    if not df.empty:
                        df_list.append(df)
                except Exception as e:
                    logger.error(f"Could not read {file_path}: {e}")
            
            if not df_list:
                logger.error("No valid data found in batch files")
                return None
            
            master_df = pd.concat(df_list, ignore_index=True)
            
            key_col = 'Issue key' if 'Issue key' in master_df.columns else 'Key'
            initial_count = len(master_df)
            master_df = master_df.drop_duplicates(subset=[key_col], keep='first')
            final_count = len(master_df)
            
            if initial_count != final_count:
                logger.info(f"Removed {initial_count - final_count:,} duplicate issues")
            
            final_path = os.path.join(self.output_dir, final_filename)
            master_df.to_csv(final_path, index=False)
            
            for file_path in batch_files:
                if os.path.exists(file_path):
                    os.remove(file_path)
            
            processing_time = time.time() - start_time
            self.stats["processing_time"] += processing_time
            self.stats["total_downloaded"] += final_count
            
            logger.info(f"Combined {final_count:,} issues into '{final_path}' in {processing_time:.2f}s")
            return final_path
            
        except Exception as e:
            logger.error(f"Error combining CSV files: {e}")
            return None

    # GitHub fallback removed per user request. Jira CSV export remains the only
    # supported method for bulk issue collection. If you want a safe, temporary
    # alternative, re-introduce a lightweight fallback that fits your project's
    # policies (or enable an explicit option in config).
    
    def csv_to_mongodb(self, csv_file: str) -> int:
        """Convert CSV file to MongoDB documents"""
        if not os.path.exists(csv_file):
            logger.error(f"CSV file not found: {csv_file}")
            return 0
        
        logger.info(f" Converting CSV to MongoDB: {csv_file}")
        start_time = time.time()
        
        try:
            logger.info("Reading CSV file...")
            df = pd.read_csv(csv_file, low_memory=False)
            df = df.fillna("")
            total_rows = len(df)
            logger.info(f"   Found {total_rows:,} rows in CSV")
            
            documents = []
            stored_count = 0
            processed_count = 0
            
            for _, row in df.iterrows():
                doc = row.to_dict()
                
                issue_doc = {
                    "issue_key": str(doc.get("Issue key", doc.get("Key", ""))),
                    "title": str(doc.get("Summary", "")),
                    "description": str(doc.get("Description", "")),
                    "issue_type": str(doc.get("Issue Type", "")),
                    "status": str(doc.get("Status", "")),
                    "priority": str(doc.get("Priority", "")),
                    "reporter": str(doc.get("Reporter", "")),
                    "assignee": str(doc.get("Assignee", "")),
                    "created": str(doc.get("Created", "")),
                    "updated": str(doc.get("Updated", "")),
                    "resolved": str(doc.get("Resolved", "")),
                    "fix_versions": [v.strip() for v in str(doc.get("Fix Version/s", "")).split(",") if v.strip()],
                    "components": [c.strip() for c in str(doc.get("Component/s", "")).split(",") if c.strip()],
                    "labels": [lbl.strip() for lbl in str(doc.get("Labels", "")).split(",") if lbl.strip()],
                    "source": "jira_bulk",
                    "collected_at": datetime.utcnow(),
                    "raw_data": doc
                }
                documents.append(issue_doc)
                processed_count += 1
                
                if len(documents) >= 1000:
                    batch_stored = self._insert_batch(documents)
                    stored_count += batch_stored
                    progress_pct = (processed_count / total_rows) * 100
                    logger.info("Progress: %d/%d (%.1f%%) - Stored: %d", processed_count, total_rows, progress_pct, stored_count)
                    documents = []
            
            if documents:
                batch_stored = self._insert_batch(documents)
                stored_count += batch_stored
                logger.info("Progress: %d/%d (100%%) - Stored: %d", processed_count, total_rows, stored_count)
            
            storage_time = time.time() - start_time
            self.stats["storage_time"] += storage_time
            self.stats["total_stored"] += stored_count

            logger.info("Stored %d issues in MongoDB in %.2fs", stored_count, storage_time)
            return stored_count
            
        except Exception as e:
            logger.error(f"Error converting CSV to MongoDB: {e}")
            return 0

    def download_issues_rest(self, jql_query: str) -> int:
        """Download issues using Jira REST Search API (v3) and store into MongoDB.

        Uses POST /rest/api/3/search with pagination (startAt/maxResults). Returns
        the number of stored issues, or -1 on unrecoverable error.
        """
        logger.info("Attempting Jira REST bulk collection via /rest/api/3/search")
        start_time = time.time()

        # Use the new JQL search endpoint.
        url = f"{self.base_url}/rest/api/3/search/jql"
        max_results = min(1000, self.batch_size) if self.batch_size else 100
        start_at = 0
        stored = 0
        docs_batch: List[Dict] = []

        # Fields we want to fetch
        fields = [
            "summary",
            "description",
            "issuetype",
            "status",
            "priority",
            "reporter",
            "assignee",
            "created",
            "updated",
            "resolutiondate",
            "fixVersions",
            "components",
            "labels",
        ]

        try:
            headers = {"Accept": "application/json", "Content-Type": "application/json"}

            while True:
                # Try multiple payload shapes to be more compatible with different Jira setups
                payload_variants = [
                    {"query": jql_query, "startAt": start_at, "maxResults": max_results, "fields": fields},
                    {"jql": jql_query, "startAt": start_at, "maxResults": max_results, "fields": fields},
                ]

                resp = None
                last_exception = None
                for payload in payload_variants:
                    logger.info("Requesting Jira REST JQL search startAt=%d maxResults=%d (using keys=%s)", start_at, max_results, list(payload.keys()))
                    try:
                        resp = self.session.post(url, json=payload, headers=headers, timeout=120)
                        if resp.status_code == 400:
                            try:
                                logger.debug("Payload caused 400: %s", resp.json())
                            except Exception:
                                logger.debug("Payload caused 400 and response not JSON")
                            resp = None
                            continue
                        resp.raise_for_status()
                        break
                    except Exception as e:
                        last_exception = e
                        logger.debug("Attempt with payload keys %s failed: %s", list(payload.keys()), e)
                        resp = None
                        continue

                # If POST attempts failed, try the older search GET endpoint as a last resort
                if resp is None:
                    try:
                        fallback_url = f"{self.base_url}/rest/api/3/search"
                        params = {"jql": jql_query, "startAt": start_at, "maxResults": max_results}
                        logger.info("Falling back to GET %s with params startAt=%d", fallback_url, start_at)
                        resp = self.session.get(fallback_url, params=params, headers={"Accept": "application/json"}, timeout=120)
                        resp.raise_for_status()
                    except Exception as e:
                        logger.error("Jira REST search failed: %s", last_exception or e)
                        return -1

                data = resp.json()
                issues = data.get("issues", [])
                total = data.get("total", None)

                if not issues:
                    logger.info("No issues returned by Jira REST at startAt=%d - stopping", start_at)
                    break

                logger.info("Jira REST returned %d issues (total=%s)", len(issues), str(total))

                for issue in issues:
                    key = issue.get("key")
                    fields_obj = issue.get("fields", {})

                    issue_doc = {
                        "issue_key": key,
                        "title": fields_obj.get("summary", ""),
                        "description": fields_obj.get("description", ""),
                        "issue_type": (fields_obj.get("issuetype") or {}).get("name") if fields_obj.get("issuetype") else None,
                        "status": (fields_obj.get("status") or {}).get("name") if fields_obj.get("status") else None,
                        "priority": (fields_obj.get("priority") or {}).get("name") if fields_obj.get("priority") else None,
                        "reporter": (fields_obj.get("reporter") or {}).get("displayName") if fields_obj.get("reporter") else None,
                        "assignee": (fields_obj.get("assignee") or {}).get("displayName") if fields_obj.get("assignee") else None,
                        "created": fields_obj.get("created"),
                        "updated": fields_obj.get("updated"),
                        "resolved": fields_obj.get("resolutiondate"),
                        "fix_versions": [v.get("name") for v in (fields_obj.get("fixVersions") or [])],
                        "components": [c.get("name") for c in (fields_obj.get("components") or [])],
                        "labels": fields_obj.get("labels", []),
                        "source": "jira_rest",
                        "collected_at": datetime.utcnow(),
                        "raw_data": issue,
                    }

                    docs_batch.append(issue_doc)

                    if len(docs_batch) >= 1000:
                        batch_stored = self._insert_batch(docs_batch)
                        stored += batch_stored
                        logger.info("Inserted batch of %d docs (total stored: %d)", batch_stored, stored)
                        docs_batch = []

                # advance
                start_at += len(issues)

                # stop if we've fetched all known results
                if total is not None and start_at >= total:
                    logger.info("Fetched all %d issues (start_at=%d)", total, start_at)
                    break

                # small pause to avoid hammering
                time.sleep(0.5)

            if docs_batch:
                batch_stored = self._insert_batch(docs_batch)
                stored += batch_stored

            elapsed = time.time() - start_time
            self.stats["download_time"] += elapsed
            self.stats["total_downloaded"] += stored
            logger.info("Jira REST collection completed: stored=%d in %.2fs", stored, elapsed)
            return stored

        except Exception as e:
            logger.error("Unhandled exception during Jira REST collection: %s", e)
            return -1
    
    def _insert_batch(self, documents: List[Dict]) -> int:
        """Insert a batch of documents with duplicate handling"""
        if not documents:
            return 0
        
        try:
            result = self.issues_collection.insert_many(documents, ordered=False)
            return len(result.inserted_ids)
        except pymongo.errors.BulkWriteError as e:
            successful = len(documents) - len(e.details.get("writeErrors", []))
            return successful
        except Exception as e:
            logger.error(f"Batch insert failed: {e}")
            return 0
    
    def collect_issues(self, skip_if_exists: bool = True) -> None:
        """
        Collect all issues for the configured project in a single query.

        :param skip_if_exists: If True, skip collection if any issues are already present in DB
        """
        jql_query = self._get_jql_queries()["all_issues"]
        logger.info("Processing: all_issues")

        # If DB already has any issues, assume collection was done unless forced
        db_count = self.issues_collection.count_documents({})
        if skip_if_exists and db_count > 0:
            logger.info(f"Database already has {db_count:,} issues. Skipping collection. Use --force to re-run.")
            return

        expected_csv_path = os.path.join(self.output_dir, f"{self.project_key}_all_issues.csv")
        if os.path.exists(expected_csv_path):
            file_size = os.path.getsize(expected_csv_path)
            logger.info("Found existing CSV file: %s (%d bytes)", expected_csv_path, file_size)
            logger.info("Skipping batch download - using local CSV file")
            stored_count = self.csv_to_mongodb(expected_csv_path)
            logger.info(f" all_issues: {stored_count:,} issues stored from existing CSV")
            return

        # If we already have downloaded batch CSV files in the output directory,
        # prefer importing them rather than attempting to re-download from Jira.
        try:
            import glob
            batch_csvs = sorted(glob.glob(os.path.join(self.output_dir, "*.csv")))
            # Exclude the combined expected filename if present
            batch_csvs = [p for p in batch_csvs if os.path.basename(p) != os.path.basename(expected_csv_path)]
            if batch_csvs:
                logger.info("Found %d existing CSV batch files in %s - importing instead of fetching", len(batch_csvs), self.output_dir)
                # Try to combine batch files into final CSV and import
                combined = self.combine_csv_files(batch_csvs, f"{self.project_key}_all_issues.csv")
                if combined:
                    stored_count = self.csv_to_mongodb(combined)
                    logger.info(f" all_issues: {stored_count:,} issues stored from existing batch CSVs")
                    return
                else:
                    logger.warning("Failed to combine existing batch CSVs; will attempt remote download")
        except Exception as e:
            logger.debug(f"Error while checking for existing batch CSVs: {e}")

        # First try Jira REST API (v3 search). If it fails (returns -1), fall back to CSV bulk export.
        rest_result = self.download_issues_rest(jql_query)
        if rest_result >= 0:
            logger.info(f" all_issues (jira rest): {rest_result:,} issues stored from Jira REST")
            return

        # REST failed; attempt CSV bulk export directly (skip remote count check if REST is unavailable)
        logger.info("Jira REST failed or unavailable; attempting CSV bulk export as fallback")
        batch_files = self.download_issues_bulk(jql_query, "all_issues")

        if batch_files:
            combined_file = self.combine_csv_files(batch_files, f"{self.project_key}_all_issues.csv")
            if combined_file:
                stored_count = self.csv_to_mongodb(combined_file)
                logger.info(f" all_issues: {stored_count:,} issues stored")
            else:
                logger.warning(" all_issues: Failed to combine CSV files")
        else:
            logger.warning(" all_issues: No batch files downloaded")

def main():
    """Main function for high-speed bulk collection"""
    import argparse
    # Ensure basic logging configuration when run as a script so INFO logs are visible
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    
    parser = argparse.ArgumentParser(description='High-Speed Jira Bulk Collector for Apache Projects')
    parser.add_argument('project', type=str, help='Jira project key (e.g., KAFKA, SPARK)')
    parser.add_argument('db_name', type=str, help='MongoDB database name.')
    parser.add_argument('--username', type=str, help='Jira username')
    parser.add_argument('--password', type=str, help='Jira password/token')
    parser.add_argument('--force', action='store_true', help='Force collection even if data exists')

    args = parser.parse_args()

    collector = JiraIssueCollector(project_key=args.project, db_name=args.db_name)

    # Fall back to credentials from the environment/.env so unattended runs
    # don't stop at an interactive prompt.
    username = args.username or os.getenv('JIRA_USERNAME')
    password = args.password or os.getenv('JIRA_TOKEN')

    if not collector.authenticate(username, password):
        logger.error("Authentication failed. Exiting.")
        sys.exit(1)

    logger.info("Starting Jira bulk collection for project %s", collector.project_key)
    collector.collect_issues(skip_if_exists=not args.force)

    # Get final count from DB
    final_count = collector.issues_collection.count_documents({})

    logger.info("Collection complete: Project=%s, Downloaded=%s, Stored=%s",
                collector.project_key,
                f"{collector.stats['total_downloaded']:,}",
                f"{final_count:,}")
    logger.info("Timings: download=%0.2fs processing=%0.2fs storage=%0.2fs",
                collector.stats['download_time'],
                collector.stats['processing_time'],
                collector.stats['storage_time'])

if __name__ == "__main__":
    main()
