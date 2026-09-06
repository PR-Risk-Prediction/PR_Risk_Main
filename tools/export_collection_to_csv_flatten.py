"""
Export a MongoDB collection to CSV with proper handling of nested structures.

This script flattens nested fields like szz_origin_issues into separate columns
and properly escapes strings to avoid CSV parsing issues.

Usage:
  PYTHONPATH=. python tools/export_collection_to_csv_flatten.py \
    --db-name prism_hibernate_test \
    --collection ML_Label_Input_hibernate_hibernate-orm \
    --out-file ML_Label_Input_hibernate_hibernate-orm_flat.csv
"""

import argparse
import sys
import json
import csv
from datetime import datetime
from pymongo import MongoClient
import pandas as pd
from config.config_loader import get_mongo_connection_string
import logging

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def json_serial(obj):
    """JSON serializer for objects not serializable by default json code"""
    if isinstance(obj, datetime):
        return obj.isoformat()
    raise TypeError(f"Type {type(obj)} not serializable")


def connect(connection_string: str = None):
    if connection_string is None:
        connection_string = get_mongo_connection_string("mongodb://localhost:27017/")
    try:
        client = MongoClient(connection_string)
        client.server_info()
        return client
    except Exception as e:
        logger.error("Failed to connect to MongoDB: %s", e)
        raise


def flatten_szz_issues(szz_issues):
    """
    Flatten szz_origin_issues array into separate fields.
    Returns a dict with flattened fields.
    """
    if not szz_issues or not isinstance(szz_issues, list) or len(szz_issues) == 0:
        return {
            'szz_issue_count': 0,
            'szz_issue_keys': '',
            'szz_jira_urls': '',
            'szz_issue_types': '',
            'szz_issue_priorities': '',
            'szz_issue_statuses': '',
            'szz_issue_titles': '',
            'szz_issues_json': ''
        }
    
    # Extract fields from all issues
    issue_keys = []
    jira_urls = []
    issue_types = []
    priorities = []
    statuses = []
    titles = []
    
    for issue in szz_issues:
        issue_keys.append(issue.get('issue_key', ''))
        jira_urls.append(issue.get('jira_url', ''))
        issue_types.append(issue.get('issue_type', ''))
        priorities.append(issue.get('priority', ''))
        statuses.append(issue.get('status', ''))
        titles.append(issue.get('title', ''))
    
    return {
        'szz_issue_count': len(szz_issues),
        'szz_issue_keys': ' | '.join(issue_keys),
        'szz_jira_urls': ' | '.join(jira_urls),
        'szz_issue_types': ' | '.join(issue_types),
        'szz_issue_priorities': ' | '.join(priorities),
        'szz_issue_statuses': ' | '.join(statuses),
        'szz_issue_titles': ' | '.join(titles),
        'szz_origin_issues': json.dumps(szz_issues, ensure_ascii=False, default=json_serial)  # Keep original field name
    }


def flatten_document(doc):
    """
    Flatten nested structures in a document for CSV export.
    Excludes metadata/internal fields that are not needed for ML training.
    """
    # Fields to exclude from final ML dataset
    EXCLUDED_FIELDS = {
        '_id',                      # MongoDB ID
        'extraction_date',          # Internal: when features were extracted
        'data_source',              # Internal: extraction method
        'is_trivial_pr',            # Internal: filtering checkpoint
        'is_documentation_only',    # Internal: filtering checkpoint
        'filtered_at'               # Internal: when filtering was applied
    }
    
    flattened = {}
    
    for key, value in doc.items():
        # Skip excluded fields
        if key in EXCLUDED_FIELDS:
            continue
        elif key == 'szz_origin_issues':
            # Flatten szz_origin_issues
            szz_fields = flatten_szz_issues(value)
            flattened.update(szz_fields)
        elif isinstance(value, dict):
            # Convert dict to JSON string
            flattened[key] = json.dumps(value, ensure_ascii=False, default=json_serial)
        elif isinstance(value, list):
            # Convert list to JSON string (unless it's szz_origin_issues which we handled above)
            flattened[key] = json.dumps(value, ensure_ascii=False, default=json_serial)
        elif isinstance(value, datetime):
            # Convert datetime to ISO format string
            flattened[key] = value.isoformat()
        else:
            # Simple value - keep as is
            flattened[key] = value
    
    return flattened


def export_collection(db_name: str, collection_name: str, out_file: str):
    client = connect()
    db = client[db_name]
    
    if collection_name not in db.list_collection_names():
        logger.error("Collection %s not found in DB %s", collection_name, db_name)
        return False, 0, 0

    logger.info("Fetching documents from %s.%s...", db_name, collection_name)
    docs = list(db[collection_name].find({}))
    
    if not docs:
        logger.warning("No documents found in %s.%s", db_name, collection_name)
        return False, 0, 0

    logger.info("Flattening %d documents...", len(docs))
    flattened_docs = [flatten_document(doc) for doc in docs]

    logger.info("Creating DataFrame...")
    df = pd.DataFrame(flattened_docs)

    # Reorder columns - put important ones first
    priority_cols = ['pr_number', 'is_buggy', 'bug_fix', 'github_pr_url', 
                     'szz_issue_count', 'szz_issue_keys', 'szz_jira_urls']
    
    existing_priority = [c for c in priority_cols if c in df.columns]
    other_cols = [c for c in df.columns if c not in existing_priority]
    
    df = df[existing_priority + other_cols]

    logger.info("Writing to CSV: %s", out_file)
    # Use quoting=csv.QUOTE_MINIMAL and doublequote=True for better JSON compatibility
    df.to_csv(out_file, index=False, quoting=csv.QUOTE_MINIMAL, doublequote=True)
    
    logger.info("Wrote %s (%d rows × %d cols)", out_file, df.shape[0], df.shape[1])
    return True, df.shape[0], df.shape[1]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Export MongoDB collection to CSV with nested structure handling')
    parser.add_argument('--db-name', required=True, help='MongoDB database name')
    parser.add_argument('--collection', required=True, help='Collection name to export')
    parser.add_argument('--out-file', required=True, help='CSV output file path')

    args = parser.parse_args()

    success, rows, cols = export_collection(args.db_name, args.collection, args.out_file)

    if not success:
        logger.error("Export failed")
        sys.exit(1)

    logger.info("✓ Export complete: %s (%d rows × %d cols)", args.out_file, rows, cols)
