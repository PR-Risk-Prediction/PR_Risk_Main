"""
Data Filtering and Preparation for Machine Learning

This script filters out documentation-only and non-code PRs before training ML models.
It creates a NEW collection (ML_Features_{repo_name}) with filtered, ML-ready data.

IMPORTANT: This script does NOT modify the original Features_{repo_name} collection.
"""

import logging
from pymongo import MongoClient
from config.config_loader import get_mongo_connection_string
from typing import Dict
import pandas as pd
import hashlib

import argparse
import os
from datetime import datetime

logging.basicConfig(level=logging.INFO,format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)

def connect_to_mongo(connection_string: str = None):
    """Connect to MongoDB."""
    if connection_string is None:
        connection_string = get_mongo_connection_string("mongodb://localhost:27017/")
    
    try:
        client = MongoClient(connection_string)
        # Test connection
        client.server_info()
        return client
    except Exception as e:
        logger.error(f"Failed to connect to MongoDB: {e}")
        raise

# MongoDB connection
client = connect_to_mongo()

# These will be set from command line arguments
DB_NAME = None
REPO_NAME = None
SOURCE_COLLECTION = None
TARGET_COLLECTION = None


def anonymize_author_info(value: str, salt: str = "prism_anonymization_2024") -> str:
    """
    Anonymize author identifying information using SHA-256 hashing.
    
    Args:
        value: The value to anonymize (username, company, location, etc.)
        salt: Salt to add to hash for security
        
    Returns:
        Anonymized hash string (first 16 characters for readability)
    """
    if not value or value == '':
        return ''
    
    # Create hash with salt
    hash_input = f"{salt}_{value}".encode('utf-8')
    hash_output = hashlib.sha256(hash_input).hexdigest()
    
    # Return first 16 characters for readability
    return f"anon_{hash_output[:16]}"


def anonymize_pr_document(pr: Dict) -> Dict:
    """
    Anonymize author identifying information in a PR document.
    
    Anonymized fields:
    - author_login -> anonymized hash
    - author_company -> anonymized hash (preserves whether company exists)
    - author_location -> anonymized hash (preserves whether location exists)
    - author_bio -> anonymized hash (preserves whether bio exists)
    - author_created_at -> removed (can be used with other data for identification)
    
    Args:
        pr: PR document dictionary
        
    Returns:
        PR document with anonymized author information
    """
    pr_copy = pr.copy()
    
    # Anonymize author_login (GitHub username)
    if 'author_login' in pr_copy and pr_copy['author_login']:
        pr_copy['author_login'] = anonymize_author_info(pr_copy['author_login'])
    
    # Anonymize company (preserve non-empty status for has_company flag)
    if 'author_company' in pr_copy and pr_copy['author_company']:
        pr_copy['author_company'] = anonymize_author_info(pr_copy['author_company'])
    
    # Anonymize location (preserve non-empty status for has_location flag)
    if 'author_location' in pr_copy and pr_copy['author_location']:
        pr_copy['author_location'] = anonymize_author_info(pr_copy['author_location'])
    
    # Anonymize bio (preserve non-empty status for has_bio flag)
    if 'author_bio' in pr_copy and pr_copy['author_bio']:
        pr_copy['author_bio'] = anonymize_author_info(pr_copy['author_bio'])
    
    # Remove author_created_at (timestamp can be used for identification)
    if 'author_created_at' in pr_copy:
        del pr_copy['author_created_at']
    
    return pr_copy


def is_documentation_only_pr(pr_features: Dict) -> bool:

    """
    Determine if a PR is documentation-only based on extracted features.
    
    Criteria for documentation-only PR:
    1. Has doc files (.md, .txt, .rst) but no source code files
    2. OR only modifies documentation and config files
    3. AND has no Java/Scala/Python files
    
    Args:
        pr_features: Feature document from Features_apache_kafka collection
        
    Returns:
        True if PR is documentation-only, False otherwise
    """
    # Check if has any code files
    has_code = (
        pr_features.get('has_java_files', False) or
        pr_features.get('has_scala_files', False) or
        pr_features.get('has_python_files', False)
    )
    
    # Check if has doc files
    has_docs = pr_features.get('has_doc_files', False)
    
    # Check if has only config files
    has_config = pr_features.get('has_config_files', False)
    
    # Check source file count
    src_files = pr_features.get('src_files_count', 0)
    
    # Documentation-only if:
    # - Has doc files AND no code files AND no source files
    # OR
    # - Has ONLY config/doc files (no source code)
    if has_docs and not has_code and src_files == 0:
        return True
    
    if has_config and has_docs and not has_code and src_files == 0:
        return True
    
    return False


def is_trivial_pr(pr_features: Dict, max_additions: int = 10, max_files: int = 2) -> bool:
    """
    Determine if a PR is trivial (very small changes).
    
    Trivial PRs might not have enough context for meaningful prediction.
    
    Args:
        pr_features: Feature document from Features_apache_kafka collection
        max_additions: Maximum lines added to be considered trivial
        max_files: Maximum files changed to be considered trivial
        
    Returns:
        True if PR is trivial, False otherwise
    """
    additions = pr_features.get('additions', 0)
    files_changed = pr_features.get('files_changed', 0)
    
    return additions <= max_additions and files_changed <= max_files


def analyze_dataset_quality():
    """
    Analyze the dataset to identify documentation-only and trivial PRs.
    """
    logger.info("Analyzing dataset quality...")
    
    db = client[DB_NAME]
    features_collection = db[SOURCE_COLLECTION]
    total_prs = features_collection.count_documents({})
    
    if total_prs == 0:
        logger.warning(f"No features found in {SOURCE_COLLECTION}. Please run feature extraction first.")
        return
    
    logger.info(f"Total PRs with features: {total_prs:,}")
    
    # Count by type
    doc_only_count = 0
    trivial_count = 0
    valid_count = 0
    
    buggy_doc_only = 0
    buggy_trivial = 0
    buggy_valid = 0
    
    non_buggy_doc_only = 0
    non_buggy_trivial = 0
    non_buggy_valid = 0
    
    logger.info("Scanning all PRs...")
    
    for pr in features_collection.find({}):
        is_buggy = pr.get('is_buggy', False)
        is_doc_only = is_documentation_only_pr(pr)
        is_trivial = is_trivial_pr(pr)
        
        if is_doc_only:
            doc_only_count += 1
            if is_buggy:
                buggy_doc_only += 1
            else:
                non_buggy_doc_only += 1
        elif is_trivial:
            trivial_count += 1
            if is_buggy:
                buggy_trivial += 1
            else:
                non_buggy_trivial += 1
        else:
            valid_count += 1
            if is_buggy:
                buggy_valid += 1
            else:
                non_buggy_valid += 1
    
    # Summary using structured logging
    logger.info("%s", "="*80)
    logger.info("DATASET QUALITY ANALYSIS")
    logger.info("%s", "="*80)
    logger.info("Total PRs: %d", total_prs)
    logger.info("Valid PRs (for ML): %d (%.1f%%)", valid_count, valid_count/total_prs*100 if total_prs else 0)
    logger.info("  - Buggy: %d (%.1f%%)", buggy_valid, (buggy_valid/valid_count*100) if valid_count else 0)
    logger.info("  - Non-buggy: %d (%.1f%%)", non_buggy_valid, (non_buggy_valid/valid_count*100) if valid_count else 0)
    logger.info("Documentation-only PRs: %d (%.1f%%)", doc_only_count, doc_only_count/total_prs*100 if total_prs else 0)
    logger.info("  - Buggy: %d", buggy_doc_only)
    logger.info("  - Non-buggy: %d", non_buggy_doc_only)
    logger.info("Trivial PRs (≤10 additions, ≤2 files): %d (%.1f%%)", trivial_count, trivial_count/total_prs*100 if total_prs else 0)
    logger.info("  - Buggy: %d", buggy_trivial)
    logger.info("  - Non-buggy: %d", non_buggy_trivial)
    logger.info("Should be filtered out: %d (%.1f%%)", doc_only_count + trivial_count, (doc_only_count + trivial_count)/total_prs*100 if total_prs else 0)

    if valid_count > 0:
        logger.info("CLASS BALANCE (Valid PRs only):")
        logger.info("  Positive (Buggy): %d (%.1f%%)", buggy_valid, buggy_valid/valid_count*100)
        logger.info("  Negative (Non-buggy): %d (%.1f%%)", non_buggy_valid, non_buggy_valid/valid_count*100)
        if buggy_valid:
            logger.info("  Balance Ratio: 1:%.2f", non_buggy_valid/buggy_valid)
    
    return {
        'total': total_prs,
        'valid': valid_count,
        'doc_only': doc_only_count,
        'trivial': trivial_count,
        'buggy_valid': buggy_valid,
        'non_buggy_valid': non_buggy_valid
    }


def export_filtered_dataset(output_file: str = 'ml_ready_dataset.csv', 
                            include_trivial: bool = False,
                            include_doc_only: bool = False):
    """
    Export filtered dataset ready for ML model training.
    Removes internal metadata fields that are not needed for ML.
    
    Args:
        output_file: Output CSV file path
        include_trivial: Whether to include trivial PRs
        include_doc_only: Whether to include documentation-only PRs
    """
    logger.info("Exporting filtered dataset for ML...")
    
    # Fields to exclude from final ML dataset
    EXCLUDED_FIELDS = {
        # MongoDB and Internal Metadata
        '_id',                      # MongoDB ID
        'extracted_at',             # Internal: deprecated field
        'extraction_date',          # Internal: when features were extracted
        'data_source',              # Internal: extraction method
        'is_trivial_pr',            # Internal: filtering checkpoint
        'is_documentation_only',    # Internal: filtering checkpoint
        'filtered_at',              # Internal: when filtering was applied
        'author_created_at',        # Removed during anonymization (can be used for identification)
    }
    
    db = client[DB_NAME]
    features_collection = db[SOURCE_COLLECTION]
    total_prs = features_collection.count_documents({})
    
    if total_prs == 0:
        logger.error(f"No features found in {SOURCE_COLLECTION}. Please run feature extraction first.")
        return
    
    valid_prs = []
    filtered_out = 0
    
    logger.info("Filtering PRs, anonymizing author information, and removing internal metadata fields...")
    
    for pr in features_collection.find({}):
        # Apply filters
        is_doc_only = is_documentation_only_pr(pr)
        is_trivial_pr_flag = is_trivial_pr(pr)
        
        # Skip based on filters
        if is_doc_only and not include_doc_only:
            filtered_out += 1
            continue
        
        if is_trivial_pr_flag and not include_trivial:
            filtered_out += 1
            continue
        
        # Anonymize author information
        pr_anonymized = anonymize_pr_document(pr)
        
        # Remove internal metadata fields
        pr_clean = {k: v for k, v in pr_anonymized.items() if k not in EXCLUDED_FIELDS}
        valid_prs.append(pr_clean)
    
    logger.info(f"Valid PRs for ML: {len(valid_prs):,}")
    logger.info(f"Filtered out: {filtered_out:,}")
    
    # Convert to DataFrame and export
    if valid_prs:
        df = pd.DataFrame(valid_prs)
        
        # Reorder columns: put target variable first
        if 'is_buggy' in df.columns:
            cols = ['pr_number', 'is_buggy'] + [col for col in df.columns if col not in ['pr_number', 'is_buggy']]
            df = df[cols]
        
        df.to_csv(output_file, index=False)
        logger.info(f"✓ Dataset exported to: {output_file}")
        logger.info(f"   Shape: {df.shape}")
        logger.info(f"   Buggy PRs: {df['is_buggy'].sum():,}")
        logger.info(f"   Non-buggy PRs: {(~df['is_buggy']).sum():,}")
        
        # Log feature summary
        logger.info("%s", "="*80)
        logger.info("EXPORTED DATASET SUMMARY")
        logger.info("%s", "="*80)
        logger.info("File: %s", output_file)
        logger.info("Shape: %d rows × %d columns", df.shape[0], df.shape[1])
        logger.info("Target Variable: is_buggy")
        logger.info("  Buggy: %d (%.1f%%)", int(df['is_buggy'].sum()), df['is_buggy'].sum()/len(df)*100)
        logger.info("  Non-buggy: %d (%.1f%%)", int((~df['is_buggy']).sum()), ((~df['is_buggy']).sum()/len(df)*100))
        logger.info("Features: %d (excluding pr_number and is_buggy)", df.shape[1] - 2)
        logger.info("")
        logger.info("EXCLUDED INTERNAL FIELDS:")
        logger.info("  - _id, extracted_at (MongoDB metadata)")
        logger.info("  - extraction_date, data_source (extraction metadata)")
        logger.info("  - is_trivial_pr, is_documentation_only (filtering checkpoints)")
        logger.info("  - filtered_at (filtering timestamp)")
        logger.info("  - author_created_at (removed for privacy)")
        logger.info("ANONYMIZED AUTHOR FIELDS (Privacy Protection):")
        logger.info("  - author_login -> SHA-256 hash (anon_xxxxxxxxxxxxxxxx)")
        logger.info("  - author_company -> SHA-256 hash (preserves existence)")
        logger.info("  - author_location -> SHA-256 hash (preserves existence)")
        logger.info("  - author_bio -> SHA-256 hash (preserves existence)")
        logger.info("  - (Author statistics retained: followers, repos, prior PRs, etc.)")

        return df
    else:
        logger.warning("No valid PRs found after filtering!")
        return None


def create_ml_ready_collection():
    """
    Create a NEW collection (ML_Features_{repo_name}) with filtered, ML-ready PRs.
    
    This does NOT modify the original Features_{repo_name} collection.
    Removes internal metadata fields that are not needed for ML training.
    """
    logger.info(f"Creating ML-ready collection: {TARGET_COLLECTION}")
    
    # Fields to exclude from final ML dataset
    EXCLUDED_FIELDS = {
        # MongoDB and Internal Metadata
        'extraction_date',          # Internal: when features were extracted
        'data_source',              # Internal: extraction method
        'is_trivial_pr',            # Internal: filtering checkpoint (will be re-added temporarily)
        'is_documentation_only',    # Internal: filtering checkpoint (will be re-added temporarily)
        'filtered_at',              # Internal: when filtering was applied
        'author_created_at',        # Removed during anonymization (can be used for identification)
    }
    
    db = client[DB_NAME]
    features_collection = db[SOURCE_COLLECTION]
    ml_collection = db[TARGET_COLLECTION]
    
    total_prs = features_collection.count_documents({})
    
    if total_prs == 0:
        logger.error(f"No features found in {SOURCE_COLLECTION}. Please run feature extraction first.")
        return
    
    # Clear existing ML collection
    logger.info(f"Clearing existing {TARGET_COLLECTION} collection...")
    ml_collection.delete_many({})
    
    valid_prs = []
    doc_only_count = 0
    trivial_count = 0
    
    logger.info("Filtering PRs, anonymizing author information, and removing internal metadata fields...")
    
    for pr in features_collection.find({}):
        is_doc_only = is_documentation_only_pr(pr)
        is_trivial_pr_flag = is_trivial_pr(pr)
        
        # Only include ML-ready PRs
        if not is_doc_only and not is_trivial_pr_flag:
            # Anonymize author information
            pr_anonymized = anonymize_pr_document(pr)
            
            # Create clean copy without internal metadata fields
            pr_clean = {k: v for k, v in pr_anonymized.items() if k not in EXCLUDED_FIELDS}
            valid_prs.append(pr_clean)
        else:
            if is_doc_only:
                doc_only_count += 1
            if is_trivial_pr_flag:
                trivial_count += 1
    
    # Insert ML-ready PRs into new collection
    if valid_prs:
        ml_collection.insert_many(valid_prs)
        logger.info("Created %s with %d ML-ready PRs", TARGET_COLLECTION, len(valid_prs))

        # Summary
        buggy_count = sum(1 for pr in valid_prs if pr.get('is_buggy', False))
        non_buggy_count = len(valid_prs) - buggy_count

        logger.info("%s", "="*80)
        logger.info("ML-READY COLLECTION CREATED: %s", TARGET_COLLECTION)
        logger.info("%s", "="*80)
        logger.info("Original PRs: %d", total_prs)
        logger.info("Documentation-only filtered: %d", doc_only_count)
        logger.info("Trivial PRs filtered: %d", trivial_count)
        logger.info("ML-Ready PRs: %d (%.1f%%)", len(valid_prs), len(valid_prs)/total_prs*100 if total_prs else 0)
        logger.info("  - Buggy: %d (%.1f%%)", buggy_count, buggy_count/len(valid_prs)*100 if len(valid_prs) else 0)
        logger.info("  - Non-buggy: %d (%.1f%%)", non_buggy_count, non_buggy_count/len(valid_prs)*100 if len(valid_prs) else 0)
        logger.info("")
        logger.info("EXCLUDED INTERNAL FIELDS:")
        logger.info("  - extraction_date (when features were extracted)")
        logger.info("  - data_source (extraction method)")
        logger.info("  - is_trivial_pr (filtering checkpoint)")
        logger.info("  - is_documentation_only (filtering checkpoint)")
        logger.info("  - filtered_at (when filtering was applied)")
        logger.info("  - author_created_at (removed for privacy)")
        logger.info("ANONYMIZED AUTHOR FIELDS (Privacy Protection):")
        logger.info("  - author_login -> SHA-256 hash (anon_xxxxxxxxxxxxxxxx)")
        logger.info("  - author_company -> SHA-256 hash (preserves existence)")
        logger.info("  - author_location -> SHA-256 hash (preserves existence)")
        logger.info("  - author_bio -> SHA-256 hash (preserves existence)")
        logger.info("  - (Author statistics retained: followers, repos, prior PRs, etc.)")
        logger.info("")
        logger.info("Note: Original %s collection unchanged", SOURCE_COLLECTION)
        logger.info("  - Buggy: %d (%.1f%%)", buggy_count, buggy_count/len(valid_prs)*100 if len(valid_prs) else 0)
        logger.info("  - Non-buggy: %d (%.1f%%)", non_buggy_count, non_buggy_count/len(valid_prs)*100 if len(valid_prs) else 0)
        logger.info("Note: Original %s collection unchanged", SOURCE_COLLECTION)
        logger.info("%s\n", "="*80)
    else:
        logger.warning("No ML-ready PRs found after filtering!")
    
    return len(valid_prs)


if __name__ == "__main__":
    import argparse
    
    parser = argparse.ArgumentParser(description="Filter and prepare PR dataset for ML")
    parser.add_argument('--repo-owner', type=str, default='apache',
                       help='GitHub repository owner (default: apache)')
    parser.add_argument('--repo-name', type=str, default='kafka',
                       help='GitHub repository name (default: kafka)')
    parser.add_argument('--project-key', type=str, default='KAFKA',
                       help='Jira project key (default: KAFKA)')
    parser.add_argument('--db-name', type=str, default=None,
                       help='MongoDB database name (default: {repo_owner}_{repo_name})')
    parser.add_argument('--analyze', action='store_true', help='Analyze dataset quality')
    parser.add_argument('--export', type=str, help='Export filtered dataset to CSV file')
    parser.add_argument('--create-collection', action='store_true', help='Create ML-ready collection in MongoDB')
    parser.add_argument('--include-trivial', action='store_true', help='Include trivial PRs in export')
    parser.add_argument('--include-doc-only', action='store_true', help='Include doc-only PRs in export')
    
    args = parser.parse_args()
    
    # Set global variables
    REPO_OWNER = args.repo_owner
    REPO_NAME = args.repo_name
    DB_NAME = args.db_name if args.db_name else f"{args.repo_owner}_{args.repo_name}"
    SOURCE_COLLECTION = f'Features_{REPO_OWNER}_{REPO_NAME}'
    TARGET_COLLECTION = f'ML_Features_{REPO_OWNER}_{REPO_NAME}'
    
    logger.info(f"Repository: {REPO_OWNER}/{REPO_NAME}")
    logger.info(f"Database: {DB_NAME}")
    logger.info(f"Source Collection: {SOURCE_COLLECTION}")
    logger.info(f"Target Collection: {TARGET_COLLECTION}")
    
    if args.analyze:
        analyze_dataset_quality()
    
    if args.create_collection:
        create_ml_ready_collection()
    
    if args.export:
        export_filtered_dataset(
            output_file=args.export,
            include_trivial=args.include_trivial,
            include_doc_only=args.include_doc_only
        )
    
    if not (args.analyze or args.create_collection or args.export):
        logger.info("No action specified. Use --help for usage information.")
        logger.info("Quick start:")
        logger.info("  1. Analyze dataset:        python ml_data_filter.py --repo-name %s --analyze", REPO_NAME)
        logger.info("  2. Create ML collection:   python ml_data_filter.py --repo-name %s --create-collection", REPO_NAME)
        logger.info("  3. Export to CSV:          python ml_data_filter.py --repo-name %s --export ml_dataset.csv", REPO_NAME)
        logger.info("The ML collection (%s) does NOT modify the original %s collection.", TARGET_COLLECTION, SOURCE_COLLECTION)
