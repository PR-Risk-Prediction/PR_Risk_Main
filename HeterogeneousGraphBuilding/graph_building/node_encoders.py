"""
Node feature encoding for heterogeneous graphs (WITHOUT TEXT EMBEDDINGS)

This module encodes features for different node types:
- PR nodes: 13 features from ML_Features collection
- Commit nodes: 10 computed features
- File nodes: 10 computed features
- Author nodes: 8 features (6 from ML_Features + 2 computed)

NORMALIZATION STRATEGY:
- All features are normalized using dataset statistics (mean/std)
- NO PADDING: Each node type uses its actual feature count
- Statistics are computed from training set using compute_feature_statistics.py
"""
import numpy as np
import logging
import pickle
from typing import Dict, Any, List, Optional
from datetime import datetime
from pathlib import Path

from utils import is_test_file, is_config_file

logger = logging.getLogger(__name__)


class FeatureNormalizer:
    """
    Normalizes features using dataset statistics
    
    Usage:
        stats = pickle.load(open('feature_statistics_apache_kafka.pkl', 'rb'))
        normalizer = FeatureNormalizer(stats)
        normalized = normalizer.normalize('pr', features)
    """
    
    def __init__(self, stats: Optional[Dict[str, Any]] = None, stats_path: Optional[str] = None):
        """
        Initialize normalizer with statistics
        
        Args:
            stats: Dictionary containing mean/std for each node type
            stats_path: Path to pickle file containing statistics
        """
        if stats is None and stats_path is None:
            logger.warning("No statistics provided - features will NOT be normalized!")
            self.stats = None
        elif stats is not None:
            self.stats = stats
        else:
            stats_path = Path(stats_path)
            if not stats_path.exists():
                logger.warning(f"Statistics file not found: {stats_path} - features will NOT be normalized!")
                self.stats = None
            else:
                with open(stats_path, 'rb') as f:
                    self.stats = pickle.load(f)
                logger.info(f"Loaded statistics from {stats_path}")
    
    def normalize(self, node_type: str, features: np.ndarray) -> np.ndarray:
        """
        Normalize features using z-score normalization
        
        Args:
            node_type: Type of node ('pr', 'commit', 'file', 'author')
            features: Feature array to normalize
        
        Returns:
            Normalized feature array
        """
        if self.stats is None or node_type not in self.stats:
            logger.warning(f"No statistics available for {node_type} - returning unnormalized features")
            return features
        
        mean = self.stats[node_type]['mean']
        std = self.stats[node_type]['std']
        
        # Ensure feature dimensions match
        if features.shape[-1] != len(mean):
            logger.error(f"Feature dimension mismatch for {node_type}: "
                        f"got {features.shape[-1]}, expected {len(mean)}")
            return features
        
        # Z-score normalization: (x - mean) / std
        normalized = (features - mean) / std
        
        # Check for NaN/Inf
        if np.any(np.isnan(normalized)) or np.any(np.isinf(normalized)):
            logger.warning(f"NaN/Inf detected in normalized {node_type} features - replacing with 0")
            normalized = np.nan_to_num(normalized, nan=0.0, posinf=0.0, neginf=0.0)
        
        return normalized


class PRNodeEncoder:
    """
    Encodes PR-level features (13 features from ML_Features, NO padding, NO embeddings)
    
    Features:
    - total_churn, num_commits (2 features)
    - test_inclusion, test_churn, test_files_count, test_to_src_ratio (4 features)
    - src_churn, src_files_count (2 features)
    - title_word_count, description_word_count, readability_cli, technical_keyword_count (4 features)
    - bug_fix (1 feature)
    
    Total: 13 features (no padding)
    """
    
    ML_FEATURES = [
        # Code change metrics (2 features)
        'total_churn', 'num_commits',
        # Test coverage metrics (4 features)
        'test_inclusion', 'test_churn', 'test_files_count', 'test_to_src_ratio',
        # Source code metrics (2 features)
        'src_churn', 'src_files_count',
        # PR description metrics (4 features)
        'title_word_count', 'description_word_count', 
        'readability_cli', 'technical_keyword_count',
        # Metadata (1 feature)
        'bug_fix'
    ]
    
    def __init__(self, normalizer: Optional[FeatureNormalizer] = None, stats_path: Optional[str] = None):
        """
        Initialize PR encoder
        
        Args:
            normalizer: FeatureNormalizer instance
            stats_path: Path to statistics pickle file (alternative to normalizer)
        """
        if normalizer is None and stats_path is not None:
            self.normalizer = FeatureNormalizer(stats_path=stats_path)
        else:
            self.normalizer = normalizer
        
        logger.info(f"PRNodeEncoder initialized with {len(self.ML_FEATURES)} features (no padding)")
    
    def encode(self, pr_features: Dict[str, Any]) -> np.ndarray:
        """
        Encode PR features
        
        Returns:
            Array of shape (13,) with normalized features
        """
        features = []
        
        for feature_name in self.ML_FEATURES:
            value = pr_features.get(feature_name, 0)
            
            # Handle boolean features
            if isinstance(value, bool):
                features.append(1.0 if value else 0.0)
            # Handle numeric features
            elif isinstance(value, (int, float)):
                features.append(float(value))
            else:
                features.append(0.0)
        
        # Convert to numpy array
        feature_vector = np.array(features, dtype=np.float32)
        
        # Normalize using dataset statistics
        if self.normalizer is not None:
            feature_vector = self.normalizer.normalize('pr', feature_vector)
        
        return feature_vector


class CommitNodeEncoder:
    """
    Encodes commit-level features (10 features, NO padding, NO embeddings)
    
    Features:
    1. additions
    2. deletions
    3. total_changes
    4. commit_position (normalized ratio)
    5. time_since_pr (normalized days)
    6. files_changed (total files)
    7. files_added (status='added')
    8. files_deleted (status='removed')
    9. files_modified (status='modified')
    10. files_renamed (status='renamed')
    
    Total: 10 features (no padding)
    """
    
    def __init__(self, normalizer: Optional[FeatureNormalizer] = None, stats_path: Optional[str] = None):
        """
        Initialize commit encoder
        
        Args:
            normalizer: FeatureNormalizer instance
            stats_path: Path to statistics pickle file (alternative to normalizer)
        """
        if normalizer is None and stats_path is not None:
            self.normalizer = FeatureNormalizer(stats_path=stats_path)
        else:
            self.normalizer = normalizer
        
        logger.info(f"CommitNodeEncoder initialized with 10 features (no padding)")
    
    def encode(self, commit_data: Dict[str, Any], commit_position: int = 0, 
               total_commits: int = 1, pr_created_at: Optional[str] = None) -> np.ndarray:
        """
        Encode commit features
        
        Returns:
            Array of shape (10,) with normalized features
        """
        features = []
        
        # 1. Additions
        additions = commit_data.get('additions', commit_data.get('stats', {}).get('additions', 0))
        features.append(float(additions))
        
        # 2. Deletions
        deletions = commit_data.get('deletions', commit_data.get('stats', {}).get('deletions', 0))
        features.append(float(deletions))
        
        # 3. Total changes
        total = commit_data.get('total', additions + deletions)
        features.append(float(total))
        
        # 4. Commit position in PR (normalized)
        position_ratio = commit_position / max(total_commits, 1)
        features.append(position_ratio)
        
        # 5. Time since PR creation (normalized days)
        if pr_created_at and 'date' in commit_data:
            try:
                from dateutil import parser
                pr_created = parser.parse(pr_created_at)
                commit_date = parser.parse(commit_data['date'])
                time_diff = (commit_date - pr_created).total_seconds() / 86400.0  # days
                features.append(time_diff)
            except Exception:
                features.append(0.0)
        else:
            features.append(0.0)
        
        # File change counts from commit.files[] array
        files = commit_data.get('files', [])
        
        # 6. Total files changed
        features.append(float(len(files)))
        
        # 7. Files added (status='added')
        files_added = sum(1 for f in files if f.get('status') == 'added')
        features.append(float(files_added))
        
        # 8. Files deleted (status='removed')
        files_deleted = sum(1 for f in files if f.get('status') == 'removed')
        features.append(float(files_deleted))
        
        # 9. Files modified (status='modified')
        files_modified = sum(1 for f in files if f.get('status') == 'modified')
        features.append(float(files_modified))
        
        # 10. Files renamed (status='renamed')
        files_renamed = sum(1 for f in files if f.get('status') == 'renamed')
        features.append(float(files_renamed))
        
        # Convert to numpy array
        feature_vector = np.array(features, dtype=np.float32)
        
        # Normalize using dataset statistics
        if self.normalizer is not None:
            feature_vector = self.normalizer.normalize('commit', feature_vector)
        
        return feature_vector


class FileNodeEncoder:
    """
    Encodes file-level features (10 features, NO padding)
    
    Features:
    1. additions
    2. deletions
    3. is_test (boolean)
    4. is_config (boolean)
    5. is_source (boolean)
    6. is_added (boolean)
    7. is_modified (boolean)
    8. is_deleted (boolean)
    9. is_renamed (boolean)
    10. extension_index (categorical)
    
    Total: 10 features (no padding)
    """
    
    EXTENSION_MAP = {
        'java': 0, 'py': 1, 'js': 2, 'ts': 3, 'scala': 4, 
        'kt': 5, 'go': 6, 'rs': 7, 'c': 8, 'cpp': 9,
        'xml': 10, 'json': 11, 'yaml': 12, 'yml': 12, 'properties': 13,
        'md': 14, 'txt': 15, 'html': 16, 'css': 17, 'sql': 18
    }
    
    def __init__(self, normalizer: Optional[FeatureNormalizer] = None, stats_path: Optional[str] = None):
        """
        Initialize file encoder
        
        Args:
            normalizer: FeatureNormalizer instance
            stats_path: Path to statistics pickle file (alternative to normalizer)
        """
        if normalizer is None and stats_path is not None:
            self.normalizer = FeatureNormalizer(stats_path=stats_path)
        else:
            self.normalizer = normalizer
        
        logger.info(f"FileNodeEncoder initialized with 10 features (no padding)")
    
    def encode(self, file_data: Dict[str, Any]) -> np.ndarray:
        """
        Encode file features
        
        Returns:
            Array of shape (10,) with normalized features
        """
        features = []
        
        # 1-2. Change metrics
        additions = file_data.get('additions', 0)
        deletions = file_data.get('deletions', 0)
        features.append(float(additions))
        features.append(float(deletions))
        
        # Get filename
        filename = file_data.get('filename', '')
        
        # 3-5. File type flags
        is_test = is_test_file(filename)
        is_config = is_config_file(filename)
        is_source = not is_test and not is_config and filename.strip() != ''
        
        features.append(1.0 if is_test else 0.0)
        features.append(1.0 if is_config else 0.0)
        features.append(1.0 if is_source else 0.0)
        
        # 6-9. Change type (one-hot)
        # GitHub emits 'removed', never 'deleted'. Testing only for 'deleted'
        # left this slot permanently zero and gave removed files an all-zero
        # one-hot. 'deleted' is kept as an accepted spelling for any hand-built
        # or pre-existing input. KNOWN_ISSUES.md issue 27.
        status = file_data.get('status', '').lower()
        features.append(1.0 if status == 'added' else 0.0)
        features.append(1.0 if status == 'modified' else 0.0)
        features.append(1.0 if status in ('removed', 'deleted') else 0.0)
        features.append(1.0 if status == 'renamed' else 0.0)
        
        # 10. File extension (categorical)
        extension = filename.split('.')[-1].lower() if '.' in filename else ''
        ext_index = self.EXTENSION_MAP.get(extension, len(self.EXTENSION_MAP))
        features.append(float(ext_index))
        
        # Convert to numpy array
        feature_vector = np.array(features, dtype=np.float32)
        
        # Normalize using dataset statistics
        if self.normalizer is not None:
            feature_vector = self.normalizer.normalize('file', feature_vector)
        
        return feature_vector


class AuthorNodeEncoder:
    """
    Encodes author-level features (8 features: ALL from historical data, NO LEAKAGE, NO padding)
    
    Features (all from MongoDB author_prior_* fields - calculated from PRs BEFORE current PR):
    1. author_prior_prs_in_project     - Count of prior PRs
    2. author_prior_buggy_prs          - Count of prior buggy PRs
    3. author_prior_non_buggy_prs      - Count of prior non-buggy PRs
    4. author_prior_bug_rate           - Bug rate from prior PRs
    5. author_prior_avg_pr_size        - Average size from prior PRs
    6. author_is_core_contributor      - Based on prior PR count (boolean)
    7. author_is_first_pr              - Is this author's first PR (boolean)
    8. commit_count_in_pr              - Commit count in CURRENT PR only
    
    REMOVED (future leakage from GitHub API current state):
    ❌ author_account_age_days - Current account age (not historical)
    ❌ author_followers - Current followers (not historical)
    ❌ author_following - Current following (not historical)
    ❌ author_public_repos - Current repos count (not historical)
    
    Total: 8 features (no padding, no leakage)
    """
    
    ML_FEATURES = [
        'author_prior_prs_in_project',
        'author_prior_buggy_prs',
        'author_prior_non_buggy_prs',
        'author_prior_bug_rate',
        'author_prior_avg_pr_size',
        'author_is_core_contributor',
        'author_is_first_pr'
    ]
    
    def __init__(self, normalizer: Optional[FeatureNormalizer] = None, stats_path: Optional[str] = None):
        """
        Initialize author encoder
        
        Args:
            normalizer: FeatureNormalizer instance
            stats_path: Path to statistics pickle file (alternative to normalizer)
        """
        if normalizer is None and stats_path is not None:
            self.normalizer = FeatureNormalizer(stats_path=stats_path)
        else:
            self.normalizer = normalizer
        
        logger.info(f"AuthorNodeEncoder initialized with 8 features (no padding)")
    
    def encode(self, author_data: Dict[str, Any]) -> np.ndarray:
        """
        Encode author features
        
        Returns:
            Array of shape (8,) with normalized features
        """
        features = []
        
        # 1-7. Features from ML_Features (all historical, no leakage)
        for feature_name in self.ML_FEATURES:
            value = author_data.get(feature_name, 0)
            
            # Handle boolean features
            if isinstance(value, bool):
                features.append(1.0 if value else 0.0)
            # Handle numeric features
            elif isinstance(value, (int, float)):
                features.append(float(value))
            else:
                features.append(0.0)
        
        # 8. Commit count in current PR (no leakage - only current PR)
        commit_count = author_data.get('commit_count_in_pr', 0)
        features.append(float(commit_count))
        
        # Convert to numpy array
        feature_vector = np.array(features, dtype=np.float32)
        
        # Normalize using dataset statistics
        if self.normalizer is not None:
            feature_vector = self.normalizer.normalize('author', feature_vector)
        
        return feature_vector
