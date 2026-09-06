"""
Export a MongoDB collection to CSV using pandas.

Usage examples:
  PYTHONPATH=. python tools/export_collection_to_csv.py \
    --repo-owner wildfly --repo-name wildfly --db-name prism_wildfly_test \
    --out-file wildfly_features_export.csv

It will try the following collections (in order) until it finds documents:
 - collection specified via --collection
 - Features_{owner}_{repo}
 - ML_Features_{owner}_{repo}

It drops MongoDB _id when exporting.
"""

import argparse
import sys
from pymongo import MongoClient
import pandas as pd
from config.config_loader import get_mongo_connection_string
import logging

logging.basicConfig(level=logging.INFO,format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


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


def export_collection(db_name: str, collection_name: str, out_file: str):
    client = connect()
    db = client[db_name]
    if collection_name not in db.list_collection_names():
        logger.warning("Collection %s not found in DB %s", collection_name, db_name)

    docs = list(db[collection_name].find({}))
    if not docs:
        logger.warning("No documents found in %s.%s", db_name, collection_name)
        return False, 0, 0

    # remove MongoDB _id and any binary types that pandas may not like
    for d in docs:
        d.pop('_id', None)

    df = pd.DataFrame(docs)

    # Reorder to put is_buggy first if present
    if 'is_buggy' in df.columns:
        cols = ['pr_number', 'is_buggy'] + [c for c in df.columns if c not in ('pr_number', 'is_buggy')]
        # ensure pr_number exists otherwise skip reordering
        if 'pr_number' in df.columns:
            df = df[cols]
        else:
            df = df[['is_buggy'] + [c for c in df.columns if c != 'is_buggy']]

    df.to_csv(out_file, index=False)
    logger.info("Wrote %s (%d rows × %d cols)", out_file, df.shape[0], df.shape[1])
    return True, df.shape[0], df.shape[1]


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description='Export MongoDB collection to CSV')
    parser.add_argument('--db-name', required=True, help='MongoDB database name')
    parser.add_argument('--repo-owner', required=False, help='Repo owner (used to build default collection names)')
    parser.add_argument('--repo-name', required=False, help='Repo name (used to build default collection names)')
    parser.add_argument('--collection', required=False, help='Explicit collection name to export')
    parser.add_argument('--out-file', required=True, help='CSV output file path')

    args = parser.parse_args()

    db_name = args.db_name
    out_file = args.out_file

    # Determine candidate collections
    candidates = []
    if args.collection:
        candidates.append(args.collection)

    if args.repo_owner and args.repo_name:
        candidates.append(f"Features_{args.repo_owner}_{args.repo_name}")
        candidates.append(f"ML_Features_{args.repo_owner}_{args.repo_name}")
    elif args.repo_name:
        candidates.append(f"Features_{args.repo_name}")
        candidates.append(f"ML_Features_{args.repo_name}")

    if not candidates:
        logger.error("No collection specified and no repo owner/name provided to infer collections. Use --collection or --repo-owner/--repo-name.")
        sys.exit(2)

    # Try candidates in order
    success = False
    rows = 0
    cols = 0
    for coll in candidates:
        logger.info("Trying collection: %s.%s", db_name, coll)
        ok, r, c = export_collection(db_name, coll, out_file)
        if ok:
            success = True
            rows = r
            cols = c
            break

    if not success:
        logger.error("None of the candidate collections had data. Tried: %s", candidates)
        sys.exit(1)

    logger.info("Export complete: %s (%d rows × %d cols)", out_file, rows, cols)
