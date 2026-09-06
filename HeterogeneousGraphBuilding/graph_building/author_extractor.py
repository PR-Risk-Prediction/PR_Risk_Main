"""
Author feature extraction with temporal awareness

This module extracts author features from historical PRs, ensuring:
1. No future data leakage (only use PRs before current PR)
2. Deduplication (same author = same node)
3. Historical features from author's latest PR before current PR
"""
import logging
from typing import Dict, Any, List, Optional, Tuple
from datetime import datetime
import pymongo
from utils import resolve_collection_names

logger = logging.getLogger(__name__)


class AuthorFeatureExtractor:
    """
    Extracts author features with temporal awareness
    
    Key principle: Author features must come from BEFORE the current PR's date
    to avoid future data leakage.
    """
    
    def __init__(self, db, repo_owner: str, repo_name: str):
        """
        Initialize author feature extractor
        
        Args:
            db: MongoDB database connection
            repo_owner: Repository owner
            repo_name: Repository name
        """
        self.db = db
        self.repo_owner = repo_owner
        self.repo_name = repo_name
        
        # Collections
        ml_collection_name, _, _ = resolve_collection_names(db, repo_owner, repo_name)
        self.ml_features_collection = db[ml_collection_name]
        self.prs_collection = db[f'PRs_{repo_owner}_{repo_name}']
        
        # Cache for author features (keyed by author_email and pr_date)
        self.author_cache = {}
        
        logger.info(f"AuthorFeatureExtractor initialized for {repo_owner}/{repo_name}")
    
    def normalize_author_identifier(self, author_email: str, author_name: str) -> str:
        """
        Create normalized identifier for author
        
        Priority: email > name (email is more reliable)
        
        Args:
            author_email: Author email
            author_name: Author name
            
        Returns:
            Normalized identifier (lowercase email or name)
        """
        if author_email and author_email != 'unknown':
            return author_email.lower().strip()
        elif author_name and author_name != 'unknown':
            return author_name.lower().strip()
        else:
            return 'unknown'
    
    def get_author_historical_features(
        self, 
        author_identifier: str,
        current_pr_date: datetime,
        current_pr_number: int
    ) -> Optional[Dict[str, Any]]:
        """
        Get author's features from their latest PR BEFORE the current PR
        
        This ensures temporal correctness - we only use past information.
        
        Args:
            author_identifier: Normalized author identifier (email or name)
            current_pr_date: Date of current PR being processed
            current_pr_number: PR number (to exclude current PR)
            
        Returns:
            Dictionary of author features or None if not found
        """
        # Check cache first
        cache_key = f"{author_identifier}_{current_pr_date.isoformat()}"
        if cache_key in self.author_cache:
            return self.author_cache[cache_key]
        
        # Find PRs by this author that happened BEFORE current PR
        # Search in ML_Features by author_login (which is anonymized but consistent)
        # We need to match by the actual username, so search in raw PRs first
        
        # Step 1: Find all PRs by this author before current date
        author_prs = list(self.prs_collection.find({
            '$or': [
                {'author': author_identifier},
                {'commits.author_email': author_identifier},
                {'commits.author_name': author_identifier}
            ],
            'createdAt': {'$lt': current_pr_date.isoformat()},
            'pr_number': {'$ne': current_pr_number}
        }).sort('createdAt', pymongo.DESCENDING).limit(1))
        
        if not author_prs:
            logger.debug(f"No historical PRs found for author {author_identifier[:20]}...")
            return None
        
        latest_pr = author_prs[0]
        pr_number = latest_pr.get('pr_number')
        
        # Step 2: Get ML features for that PR
        ml_features = self.ml_features_collection.find_one({'pr_number': pr_number})
        
        if not ml_features:
            logger.debug(f"No ML features found for author's latest PR #{pr_number}")
            return None
        
        # Extract author-specific features (using author_prior_* from MongoDB - already historical!)
        author_features = {
            'author_login': ml_features.get('author_login', 'unknown'),
            'author_prior_prs_in_project': ml_features.get('author_prior_prs_in_project', 0),
            'author_prior_buggy_prs': ml_features.get('author_prior_buggy_prs', 0),
            'author_prior_non_buggy_prs': ml_features.get('author_prior_non_buggy_prs', 0),
            'author_prior_bug_rate': ml_features.get('author_prior_bug_rate', 0.0),
            'author_prior_avg_pr_size': ml_features.get('author_prior_avg_pr_size', 0.0),
            'author_is_core_contributor': ml_features.get('author_is_core_contributor', False),
            'author_is_first_pr': ml_features.get('author_is_first_pr', True),
        }
        
        # Cache it
        self.author_cache[cache_key] = author_features
        
        logger.debug(f"Retrieved historical features for {author_identifier[:20]}... from PR #{pr_number}")
        return author_features
    
    def extract_unique_authors_from_pr(
        self, 
        pr_features: Dict[str, Any],
        pr_raw_data: Dict[str, Any]
    ) -> Tuple[List[Dict[str, Any]], Dict[str, int], Dict[int, int]]:
        """
        Extract unique authors from PR and its commits with historical features
        
        Returns:
            - authors: List of unique author dictionaries with features
            - author_id_to_idx: Map from author identifier to node index
            - commit_idx_to_author_idx: Map from commit index to author node index
        """
        pr_number = pr_features.get('pr_number')
        pr_created_at_str = pr_features.get('pr_created_at') or pr_raw_data.get('createdAt')
        
        if not pr_created_at_str:
            logger.warning(f"PR #{pr_number} has no creation date, using current time")
            pr_created_at = datetime.now()
        else:
            # Parse datetime
            try:
                pr_created_at = datetime.fromisoformat(pr_created_at_str.replace('Z', '+00:00'))
            except:
                pr_created_at = datetime.now()
        
        # Dictionary to store unique authors
        unique_authors = {}
        author_id_to_idx = {}
        commit_idx_to_author_idx = {}
        
        # Get PR author
        pr_author_login = pr_features.get('author_login', 'unknown')
        pr_author_username = pr_raw_data.get('author', 'unknown')
        
        # Try to find PR author's email from first commit (PR author is often the first committer)
        pr_author_email = 'unknown'
        commits = pr_raw_data.get('commits', [])
        if commits:
            # Check if first commit author name matches PR author username
            first_commit = commits[0]
            first_commit_name = first_commit.get('author_name', '')
            first_commit_email = first_commit.get('author_email', '')
            
            # Try different matching strategies
            pr_author_lower = pr_author_username.lower()
            commit_name_lower = first_commit_name.lower()
            commit_email_lower = first_commit_email.lower()
            
            # Strategy 1: Exact match
            if commit_name_lower == pr_author_lower:
                pr_author_email = first_commit_email
            # Strategy 2: PR author username is contained in commit author name
            elif pr_author_lower in commit_name_lower:
                pr_author_email = first_commit_email
            # Strategy 3: PR username in email (before @)
            elif '@' in commit_email_lower:
                email_localpart = commit_email_lower.split('@')[0]
                email_normalized = email_localpart.replace('.', '').replace('-', '').replace('_', '')
                # Check multiple matching strategies:
                # - PR username is in the localpart
                # - Localpart starts with PR username  
                # - Localpart ends with PR username (e.g., "fhussonnois" from "florian.hussonnois")
                # - Normalized localpart matches PR username
                if (pr_author_lower in email_localpart or 
                    email_localpart.startswith(pr_author_lower) or
                    email_localpart.endswith(pr_author_lower) or
                    email_normalized.endswith(pr_author_lower) or
                    email_normalized == pr_author_lower):
                    pr_author_email = first_commit_email
            else:
                # Search all commits for matching author
                for commit in commits:
                    commit_name = commit.get('author_name', '').lower()
                    commit_email = commit.get('author_email', '').lower()
                    
                    # Try matching strategies
                    matched = False
                    if commit_name == pr_author_lower or pr_author_lower in commit_name:
                        matched = True
                    elif '@' in commit_email:
                        email_localpart = commit_email.split('@')[0]
                        email_normalized = email_localpart.replace('.', '').replace('-', '').replace('_', '')
                        if (pr_author_lower in email_localpart or
                            email_localpart.startswith(pr_author_lower) or
                            email_localpart.endswith(pr_author_lower) or
                            email_normalized.endswith(pr_author_lower) or
                            email_normalized == pr_author_lower):
                            matched = True
                    
                    if matched:
                        pr_author_email = commit.get('author_email', 'unknown')
                        break
        
        # Normalize PR author identifier (prefer email over username)
        pr_author_id = self.normalize_author_identifier(pr_author_email, pr_author_username)
        
        # Add PR author with their features from ML_Features (using author_prior_* - already historical!)
        if pr_author_id not in unique_authors:
            author_idx = len(unique_authors)
            unique_authors[pr_author_id] = {
                'identifier': pr_author_id,
                'author_login': pr_author_login,  # Anonymized
                'author_name': pr_author_username,
                'node_index': author_idx,
                'is_pr_author': True,
                'commit_count_in_pr': 0,
                # Historical features from MongoDB (author_prior_* fields - no leakage!)
                'author_prior_prs_in_project': pr_features.get('author_prior_prs_in_project', 0),
                'author_prior_buggy_prs': pr_features.get('author_prior_buggy_prs', 0),
                'author_prior_non_buggy_prs': pr_features.get('author_prior_non_buggy_prs', 0),
                'author_prior_bug_rate': pr_features.get('author_prior_bug_rate', 0.0),
                'author_prior_avg_pr_size': pr_features.get('author_prior_avg_pr_size', 0.0),
                'author_is_core_contributor': pr_features.get('author_is_core_contributor', False),
                'author_is_first_pr': pr_features.get('author_is_first_pr', True),
            }
            author_id_to_idx[pr_author_id] = author_idx
        
        # Process commits and their authors
        commits = pr_raw_data.get('commits', [])
        
        for commit_idx, commit in enumerate(commits):
            commit_author_email = commit.get('author_email', 'unknown')
            commit_author_name = commit.get('author_name', 'unknown')
            
            # Normalize commit author identifier
            commit_author_id = self.normalize_author_identifier(commit_author_email, commit_author_name)
            
            # Check if this is the same as PR author
            if commit_author_id == pr_author_id:
                # Same author - increment their commit count
                unique_authors[pr_author_id]['commit_count_in_pr'] += 1
                commit_idx_to_author_idx[commit_idx] = unique_authors[pr_author_id]['node_index']
            else:
                # Different author - check if we've seen them before in this PR
                if commit_author_id not in unique_authors:
                    # New author - get their historical features
                    historical_features = self.get_author_historical_features(
                        commit_author_id, 
                        pr_created_at,
                        pr_number
                    )
                    
                    author_idx = len(unique_authors)
                    
                    if historical_features:
                        # Use historical features
                        unique_authors[commit_author_id] = {
                            'identifier': commit_author_id,
                            'author_name': commit_author_name,
                            'node_index': author_idx,
                            'is_pr_author': False,
                            'commit_count_in_pr': 1,
                            **historical_features
                        }
                    else:
                        # No historical data - use defaults (all zeros)
                        unique_authors[commit_author_id] = {
                            'identifier': commit_author_id,
                            'author_login': commit_author_name,  # Use name as fallback
                            'author_name': commit_author_name,
                            'node_index': author_idx,
                            'is_pr_author': False,
                            'commit_count_in_pr': 1,
                            # Default values (no historical data)
                            'author_prior_prs_in_project': 0,
                            'author_prior_buggy_prs': 0,
                            'author_prior_non_buggy_prs': 0,
                            'author_prior_bug_rate': 0.0,
                            'author_prior_avg_pr_size': 0.0,
                            'author_is_core_contributor': False,
                            'author_is_first_pr': True,  # First PR (no history)
                        }
                    
                    author_id_to_idx[commit_author_id] = author_idx
                else:
                    # We've seen this author before in this PR - increment commit count
                    unique_authors[commit_author_id]['commit_count_in_pr'] += 1
                
                # Map commit to author
                commit_idx_to_author_idx[commit_idx] = unique_authors[commit_author_id]['node_index']
        
        # Convert to list
        authors_list = sorted(unique_authors.values(), key=lambda x: x['node_index'])
        
        logger.debug(f"PR #{pr_number}: Extracted {len(authors_list)} unique authors from {len(commits)} commits")
        
        return authors_list, author_id_to_idx, commit_idx_to_author_idx
