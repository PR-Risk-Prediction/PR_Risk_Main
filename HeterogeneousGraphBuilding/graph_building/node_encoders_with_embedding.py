"""
Node feature encoding for heterogeneous graphs

This module encodes features for different node types:
- PR nodes: PR-level features from ML_Features collection + text embeddings
- Commit nodes: Commit-level features (computed) + message embeddings
- File nodes: File-level metrics (computed)
- Author nodes: Author features from ML_Features collection
"""
import numpy as np
import logging
import os
import torch
from typing import Dict, Any, List, Optional, Callable
from datetime import datetime
import hashlib
from transformers import AutoTokenizer, AutoModel

from utils import (
    get_file_extension, is_test_file, is_config_file, 
    get_file_type_category, safe_divide, truncate_string
)
from text_embedding.codebert_embedding import embed_with_codebert
from text_embedding.clean_text import clean_commit_message, clean_pr_title, clean_code_patch

logger = logging.getLogger(__name__)


# =============================================================================
# CODEBERT INITIALIZATION (LAZY SINGLETON)
# =============================================================================

_CODEBERT_MODEL = None
_CODEBERT_TOKENIZER = None


def _get_codebert():
    """
    Initialize CodeBERT model and tokenizer once and reuse it
    """
    global _CODEBERT_MODEL, _CODEBERT_TOKENIZER
    
    if _CODEBERT_MODEL is None or _CODEBERT_TOKENIZER is None:
        require_cuda = os.getenv("PRISM_REQUIRE_CUDA", "0") == "1"
        cuda_available = torch.cuda.is_available()
        device_count = torch.cuda.device_count() if cuda_available else 0
        cuda_version = torch.version.cuda
        logger.info(
            "Embedding init check (pid=%s): torch=%s, cuda_available=%s, cuda_version=%s, device_count=%s",
            os.getpid(),
            torch.__version__,
            cuda_available,
            cuda_version,
            device_count,
        )
        if require_cuda and not cuda_available:
            raise RuntimeError(
                "PRISM_REQUIRE_CUDA=1 but torch.cuda.is_available() is False in this worker process."
            )

        logger.info("Initializing CodeBERT model and tokenizer...")

        tokenizer = AutoTokenizer.from_pretrained("microsoft/codebert-base")
        model = AutoModel.from_pretrained("microsoft/codebert-base")
        
        # Move model to GPU if available
        device = torch.device("cuda" if cuda_available else "cpu")
        model = model.to(device)
        model.eval()
        
        if device.type == "cuda":
            try:
                dev_name = torch.cuda.get_device_name(0)
            except Exception:
                dev_name = "unknown"
            logger.info(
                "CodeBERT initialized successfully on device: %s (pid=%s, gpu=%s)",
                device, os.getpid(), dev_name
            )
        else:
            logger.info("CodeBERT initialized successfully on device: %s (pid=%s)", device, os.getpid())

        _CODEBERT_MODEL, _CODEBERT_TOKENIZER = model, tokenizer
    
    return _CODEBERT_MODEL, _CODEBERT_TOKENIZER

# =============================================================================
# EMBEDDING FUNCTIONS
# =============================================================================

def get_pr_text_embedding(title: str, description: str = '', max_length: int = 128) -> np.ndarray:
    """
    Generate embedding for PR title (and description) using CodeBERT
    
    Args:
        title: PR title
        description: PR description (optional)
        max_length: Maximum token length for CodeBERT
        
    Returns:
        768-dimensional numpy array (CodeBERT embedding)
    """
    model, tokenizer = _get_codebert()
    
    # Combine title and description for embedding
    clean_title = clean_pr_title(title)
    combined_text = f"{clean_title} {description}" if description else clean_title
        
    title_embedding = embed_with_codebert(
        text=combined_text, 
        tokenizer=tokenizer, 
        model=model, 
        max_length=max_length
    )

    np_title_embedding = title_embedding.detach().cpu().numpy()

    return np_title_embedding

def get_commit_message_embedding(message: str, max_length: int = 128) -> np.ndarray:
    """
    Generate embedding for commit message using CodeBERT
    
    Args:
        message: Commit message text
        max_length: Maximum token length for CodeBERT
        
    Returns:
        768-dimensional numpy array (CodeBERT embedding)
    """
    model, tokenizer = _get_codebert()
    
    clean_msg = clean_commit_message(message=message)
    msg_embedding = embed_with_codebert(
        text=clean_msg, 
        tokenizer=tokenizer, 
        model=model, 
        max_length=max_length
    )
    
    np_msg_embedding = msg_embedding.detach().cpu().numpy()
    return np_msg_embedding

def get_code_embedding(code_text: str, max_length: int = 128) -> np.ndarray:
    """
    Generate 40-dimensional embedding for code patch/diff
    
    Args:
        code_text: Code diff or patch text
        max_length: Maximum token length for CodeBERT
        
    Returns:
        768-dimensional numpy array (CodeBERT embedding)
    """
    model, tokenizer = _get_codebert()
    
    clean_code = clean_code_patch(code_text)

    code_embedding = embed_with_codebert(
        text=clean_code, 
        tokenizer=tokenizer, 
        model=model, 
        max_length=max_length
    )
    
    np_code_embedding = code_embedding.detach().cpu().numpy()
    return np_code_embedding

# =============================================================================
# NODE ENCODERS
# =============================================================================

class PRNodeEncoder:
    """
    Encodes PR-level features into a feature vector
    
    Uses features from ML_Features collection + CodeBERT text embeddings (768-dim)
    Total: 13 structured features + 768 embedding features = 781 features
    
    Features kept as per user specification:
    - total_churn, num_commits
    - test_inclusion, test_churn, test_files_count, test_to_src_ratio
    - src_churn, src_files_count
    - title_word_count, description_word_count
    - readability_cli, technical_keyword_count
    - bug_fix
    """
    
    # Features from ML_Features collection (13 features)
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
    
    def __init__(self, feature_dim: int = 781, text_embedding_fn: Optional[Callable] = None,
                 normalizer: Optional[Any] = None, stats_path: Optional[str] = None):
        """
        Initialize PR node encoder
        
        Args:
            feature_dim: Dimension of output feature vector (default: 781 = 13 features + 768 embedding)
            text_embedding_fn: Optional function to generate text embeddings
                              Should take (title, description) and return 768-dim vector
                              If None, uses CodeBERT embeddings
            normalizer: Optional FeatureNormalizer instance (not used in embedding version)
            stats_path: Path to statistics pickle file (not used in embedding version)
        """
        self.feature_dim = feature_dim
        self.text_embedding_fn = text_embedding_fn or get_pr_text_embedding
        # Note: normalizer and stats_path are accepted for API compatibility but not used
        logger.info(f"PRNodeEncoder initialized with {len(self.ML_FEATURES)} ML features + 768-dim CodeBERT embedding (total dimension: {feature_dim})")
    
    def encode(self, pr_features: Dict[str, Any]) -> np.ndarray:
        """
        Encode PR features into a numpy array
        
        Args:
            pr_features: Dictionary from ML_Features collection
            
        Returns:
            Feature vector as numpy array (dimension: feature_dim)
        """
        features = []
        
        # 1. Extract structured features from ML_Features (23 features)
        for feature_name in self.ML_FEATURES:
            value = pr_features.get(feature_name, 0)
            
            # Handle boolean values
            if isinstance(value, bool):
                value = 1.0 if value else 0.0
            # Handle None values
            elif value is None:
                value = 0.0
            # Convert to float
            else:
                try:
                    value = float(value)
                except (ValueError, TypeError):
                    value = 0.0
            
            features.append(value)
        
        # 2. Generate text embedding (768 features from CodeBERT)
        title = pr_features.get('pr_title', pr_features.get('title', ''))
        description = pr_features.get('pr_description', pr_features.get('body', ''))
        
        text_embedding = self.text_embedding_fn(str(title), str(description))
        features.extend(text_embedding.tolist())
        
        # Convert to numpy array
        features_array = np.array(features, dtype=np.float32)
        
        # Pad or truncate to feature_dim
        if len(features_array) < self.feature_dim:
            # Pad with zeros
            padding = np.zeros(self.feature_dim - len(features_array), dtype=np.float32)
            features_array = np.concatenate([features_array, padding])
        elif len(features_array) > self.feature_dim:
            # Truncate
            features_array = features_array[:self.feature_dim]
        
        return features_array
    
    def get_feature_names(self) -> List[str]:
        """Get list of feature names in order"""
        return self.ML_FEATURES + [f'text_emb_{i}' for i in range(768)]


class CommitNodeEncoder:
    """
    Encodes commit-level features into a feature vector
    
    Features include:
    - Commit-level code metrics: additions, deletions, total_changes (3 features)
    - Commit position and time (2 features)
    - File change counts: files_changed, files_added, files_deleted, files_modified, files_renamed (5 features)
    - CodeBERT commit message embedding (768-dim)
    
    Total: 10 computed features + 768 embedding features = 778 features
    """
    
    def __init__(self, feature_dim: int = 778, message_embedding_fn: Optional[Callable] = None,
                 normalizer: Optional[Any] = None, stats_path: Optional[str] = None):
        """
        Initialize commit node encoder
        
        Args:
            feature_dim: Dimension of output feature vector (default: 778 = 10 features + 768 embedding)
            message_embedding_fn: Optional function to generate commit message embeddings
                                Should take (message) and return 768-dim vector
                                If None, uses CodeBERT embeddings
            normalizer: Optional FeatureNormalizer instance (not used in embedding version)
            stats_path: Path to statistics pickle file (not used in embedding version)
        """
        self.feature_dim = feature_dim
        self.message_embedding_fn = message_embedding_fn or get_commit_message_embedding
        # Note: normalizer and stats_path are accepted for API compatibility but not used
        logger.info(f"CommitNodeEncoder initialized with 10 computed features + 768-dim CodeBERT embedding (total dimension: {feature_dim})")
    
    def encode(self, commit_data: Dict[str, Any], commit_position: int, 
               total_commits: int, pr_created_at: Optional[str] = None) -> np.ndarray:
        """
        Encode commit features into a numpy array
        
        Args:
            commit_data: Commit information from PRs_With_Files collection
            commit_position: Position of this commit in the PR (0-indexed)
            total_commits: Total number of commits in the PR
            pr_created_at: PR creation timestamp for time-based features
            
        Returns:
            Feature vector as numpy array (dimension: feature_dim)
        """
        features = []
        
        # 1. Additions (log-scaled)
        additions = commit_data.get('additions', 0)
        features.append(np.log1p(additions) / 10.0)
        
        # 2. Deletions (log-scaled)
        deletions = commit_data.get('deletions', 0)
        features.append(np.log1p(deletions) / 10.0)
        
        # 3. Total changes (log-scaled)
        total = commit_data.get('total', additions + deletions)
        features.append(np.log1p(total) / 10.0)
        
        # 4. Commit position in PR (normalized)
        features.append(commit_position / max(total_commits, 1))
        
        # 5. Time since PR creation (normalized days)
        if pr_created_at and 'date' in commit_data:
            try:
                from dateutil import parser
                pr_created = parser.parse(pr_created_at)
                commit_date = parser.parse(commit_data['date'])
                time_diff = (commit_date - pr_created).total_seconds() / 86400.0  # days
                features.append(min(time_diff / 30.0, 1.0))  # normalize to ~1 month
            except Exception:
                features.append(0.0)
        else:
            features.append(0.0)
        
        # NEW FEATURES - File change counts from commit.files[] array
        files = commit_data.get('files', [])
        
        # 6. Total files changed (log-scaled)
        features.append(np.log1p(len(files)) / 10.0)
        
        # 7. Files added (status='added', log-scaled)
        files_added = sum(1 for f in files if f.get('status') == 'added')
        features.append(np.log1p(files_added) / 10.0)
        
        # 8. Files deleted (status='removed', log-scaled)
        files_deleted = sum(1 for f in files if f.get('status') == 'removed')
        features.append(np.log1p(files_deleted) / 10.0)
        
        # 9. Files modified (status='modified', log-scaled)
        files_modified = sum(1 for f in files if f.get('status') == 'modified')
        features.append(np.log1p(files_modified) / 10.0)
        
        # 10. Files renamed (status='renamed', log-scaled)
        files_renamed = sum(1 for f in files if f.get('status') == 'renamed')
        features.append(np.log1p(files_renamed) / 10.0)
        
        # 11-778. Commit message embedding (768 features from CodeBERT)
        commit_message = commit_data.get('message', commit_data.get('commit_message', ''))
        message_embedding = self.message_embedding_fn(str(commit_message))
        features.extend(message_embedding.tolist())
        
        # Convert to numpy array
        features_array = np.array(features, dtype=np.float32)
        
        # Pad or truncate to feature_dim
        if len(features_array) < self.feature_dim:
            padding = np.zeros(self.feature_dim - len(features_array), dtype=np.float32)
            features_array = np.concatenate([features_array, padding])
        elif len(features_array) > self.feature_dim:
            features_array = features_array[:self.feature_dim]
        
        return features_array


class FileNodeEncoder:
    """
    Encodes file-level features into a feature vector
    
    Features include:
    - Numerical features (10): additions, deletions, file type flags, change type, extension
    - CodeBERT code embedding (768-dim): embedding of code patch/diff
    
    Total: 10 numerical features + 768 embedding features = 778 features
    """
    
    # Common file extensions mapped to indices
    EXTENSION_MAP = {
        'java': 0, 'py': 1, 'js': 2, 'ts': 3, 'scala': 4, 
        'kt': 5, 'go': 6, 'rs': 7, 'c': 8, 'cpp': 9,
        'xml': 10, 'json': 11, 'yaml': 12, 'yml': 12, 'properties': 13,
        'md': 14, 'txt': 15, 'html': 16, 'css': 17, 'sql': 18
    }
    
    def __init__(self, feature_dim: int = 778, code_embedding_fn: Optional[Callable] = None,
                 disable_code_embedding: bool = False,
                 normalizer: Optional[Any] = None, stats_path: Optional[str] = None):
        """
        Initialize file node encoder
        
        Args:
            feature_dim: Dimension of output feature vector (default: 778 = 10 features + 768 embedding)
            code_embedding_fn: Optional function to generate code embeddings
                             Should take (code_text) and return 768-dim vector
                             If None, uses CodeBERT embeddings
            disable_code_embedding: If True, skip CodeBERT for file patches and use zeros instead
            normalizer: Optional FeatureNormalizer instance (not used in embedding version)
            stats_path: Path to statistics pickle file (not used in embedding version)
        """
        self.feature_dim = feature_dim
        self.code_embedding_fn = code_embedding_fn or get_code_embedding
        self.disable_code_embedding = disable_code_embedding
        # Note: normalizer and stats_path are accepted for API compatibility but not used
        if self.disable_code_embedding:
            logger.info(
                "FileNodeEncoder initialized with 10 numerical features + 768-dim ZERO padding (code embeddings disabled)."
            )
        else:
            logger.info(
                f"FileNodeEncoder initialized with 10 numerical features + 768-dim CodeBERT embedding (total dimension: {feature_dim})"
            )
    
    def encode(self, file_data: Dict[str, Any]) -> np.ndarray:
        """
        Encode file features into a feature vector
        
        Args:
            file_data: Dictionary containing file information with keys:
                - filename: str (file path)
                - additions: int (lines added)
                - deletions: int (lines deleted)
                - status: str (added/modified/deleted/renamed)
                - patch: str (optional, for future use)
        
        Returns:
            numpy array of shape (feature_dim,) containing file features
        """
        features = []
        
        # 1-2. Change metrics (log-scaled)
        additions = file_data.get('additions', 0)
        deletions = file_data.get('deletions', 0)
        features.append(np.log1p(additions) / 10.0)  # Log-scaled additions
        features.append(np.log1p(deletions) / 10.0)  # Log-scaled deletions
        
        # Get file path
        filename = file_data.get('filename', '')
        
        # 3-5. File type flags
        is_test = is_test_file(filename)
        is_config = is_config_file(filename)
        is_source = not is_test and not is_config and filename.strip() != ''
        
        features.append(1.0 if is_test else 0.0)
        features.append(1.0 if is_config else 0.0)
        features.append(1.0 if is_source else 0.0)
        
        # 6-9. Change type (one-hot encoding)
        status = file_data.get('status', '').lower()
        features.append(1.0 if status == 'added' else 0.0)
        features.append(1.0 if status == 'modified' else 0.0)
        features.append(1.0 if status == 'deleted' or status == 'removed' else 0.0)
        features.append(1.0 if status == 'renamed' else 0.0)
        
        # 10. File extension (normalized index)
        extension = filename.split('.')[-1].lower() if '.' in filename else ''
        ext_index = self.EXTENSION_MAP.get(extension, len(self.EXTENSION_MAP))
        features.append(ext_index / (len(self.EXTENSION_MAP) + 1))  # Normalize to [0, 1]
        
        # 11-778. Code embedding (768 features from CodeBERT)
        if self.disable_code_embedding:
            features.extend([0.0] * 768)
        else:
            # Extract code patch/diff for embedding
            code_text = file_data.get('patch', file_data.get('diff', ''))
            if code_text:
                code_embedding = self.code_embedding_fn(str(code_text))
                features.extend(code_embedding.tolist())
            else:
                # No code available, use zeros
                features.extend([0.0] * 768)
        
        # Convert to numpy array
        feature_vector = np.array(features, dtype=np.float32)
        
        # Pad or truncate to feature_dim
        if len(feature_vector) < self.feature_dim:
            feature_vector = np.pad(
                feature_vector,
                (0, self.feature_dim - len(feature_vector)),
                mode='constant',
                constant_values=0
            )
        elif len(feature_vector) > self.feature_dim:
            feature_vector = feature_vector[:self.feature_dim]
        
        return feature_vector


def encode_all_nodes(pr_features: Dict[str, Any], 
                     commits: List[Dict[str, Any]], 
                     files: List[Dict[str, Any]],
                     pr_encoder: PRNodeEncoder = None,
                     commit_encoder: CommitNodeEncoder = None,
                     file_encoder: FileNodeEncoder = None) -> Dict[str, np.ndarray]:
    """
    Encode all nodes (PR, commits, files) for a single PR graph
    
    Args:
        pr_features: PR features from ML_Features collection
        commits: List of commit dictionaries
        files: List of file dictionaries
        pr_encoder: PR node encoder (created if None)
        commit_encoder: Commit node encoder (created if None)
        file_encoder: File node encoder (created if None)
        
    Returns:
        Dictionary with encoded features for all node types
    """
    # Create encoders if not provided
    if pr_encoder is None:
        pr_encoder = PRNodeEncoder()
    if commit_encoder is None:
        commit_encoder = CommitNodeEncoder()
    if file_encoder is None:
        file_encoder = FileNodeEncoder()
    
    # Encode PR node (single node)
    pr_node_features = pr_encoder.encode(pr_features)
    
    # Encode commit nodes
    pr_created_at = pr_features.get('pr_created_at')
    commit_node_features = []
    for i, commit in enumerate(commits):
        commit_features = commit_encoder.encode(
            commit, 
            commit_position=i,
            total_commits=len(commits),
            pr_created_at=pr_created_at
        )
        commit_node_features.append(commit_features)
    
    # Encode file nodes
    file_node_features = []
    for file_data in files:
        file_features = file_encoder.encode(
            file_path=file_data.get('path', file_data.get('file_path', '')),
            additions=file_data.get('additions', 0),
            deletions=file_data.get('deletions', 0),
            change_type=file_data.get('changeType', file_data.get('change_type', 'MODIFIED'))
        )
        file_node_features.append(file_features)
    
    return {
        'pr_node': pr_node_features,
        'commit_nodes': np.array(commit_node_features, dtype=np.float32) if commit_node_features else np.array([[]]),
        'file_nodes': np.array(file_node_features, dtype=np.float32) if file_node_features else np.array([[]])
    }


class AuthorNodeEncoder:
    """
    Encodes author-level features into a feature vector (8 features: ALL from historical data, NO LEAKAGE, NO padding)
    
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
    
    # Features from ML_Features collection (exact field names)
    ML_FEATURES = [
        'author_prior_prs_in_project',
        'author_prior_buggy_prs',
        'author_prior_non_buggy_prs',
        'author_prior_bug_rate',
        'author_prior_avg_pr_size',
        'author_is_core_contributor',
        'author_is_first_pr'
    ]
    
    def __init__(self, feature_dim: int = 8, normalizer: Optional[Any] = None, stats_path: Optional[str] = None):
        """
        Initialize author node encoder
        
        Args:
            feature_dim: Dimension of output feature vector (default: 8, NO padding)
            normalizer: Optional FeatureNormalizer instance (not used in embedding version)
            stats_path: Path to statistics pickle file (not used in embedding version)
        """
        self.feature_dim = feature_dim
        # Note: normalizer and stats_path are accepted for API compatibility but not used
        logger.info(f"AuthorNodeEncoder initialized with 8 features (no padding, no leakage)")
    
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
        
        # Convert to numpy array (8 features, NO padding)
        feature_vector = np.array(features, dtype=np.float32)
        
        return feature_vector
