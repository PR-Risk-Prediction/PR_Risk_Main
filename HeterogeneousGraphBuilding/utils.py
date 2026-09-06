"""
Utility functions for heterogeneous graph building
"""
import os
import logging
import pickle
from typing import Dict, Any, List, Optional, Tuple
from pathlib import Path
import numpy as np

logging.basicConfig(level=logging.INFO, format='%(asctime)s - %(levelname)s - %(message)s')
logger = logging.getLogger(__name__)


def ensure_dir(directory: str) -> Path:
    """Ensure directory exists, create if not"""
    path = Path(directory)
    path.mkdir(parents=True, exist_ok=True)
    return path


def save_graph(graph_data: Dict[str, Any], output_path: str):
    """
    Save graph data to file
    
    Args:
        graph_data: Dictionary containing graph structure and features
        output_path: Path to save the graph
    """
    with open(output_path, 'wb') as f:
        pickle.dump(graph_data, f)
    logger.debug(f"Saved graph to {output_path}")


def load_graph(file_path: str) -> Dict[str, Any]:
    """
    Load graph data from file
    
    Args:
        file_path: Path to the saved graph
        
    Returns:
        Dictionary containing graph structure and features
    """
    with open(file_path, 'rb') as f:
        graph_data = pickle.load(f)
    return graph_data


def normalize_features(features: np.ndarray, method='standard') -> np.ndarray:
    """
    Normalize feature matrix
    
    Args:
        features: Feature matrix [num_nodes, num_features]
        method: 'standard' (z-score) or 'minmax'
        
    Returns:
        Normalized features
    """
    if method == 'standard':
        mean = features.mean(axis=0, keepdims=True)
        std = features.std(axis=0, keepdims=True)
        # Avoid division by zero
        std = np.where(std == 0, 1, std)
        return (features - mean) / std
    elif method == 'minmax':
        min_val = features.min(axis=0, keepdims=True)
        max_val = features.max(axis=0, keepdims=True)
        # Avoid division by zero
        range_val = max_val - min_val
        range_val = np.where(range_val == 0, 1, range_val)
        return (features - min_val) / range_val
    else:
        raise ValueError(f"Unknown normalization method: {method}")


def get_file_extension(file_path: str) -> str:
    """
    Extract file extension from file path
    
    Args:
        file_path: Path to file
        
    Returns:
        File extension (without dot)
    """
    ext = os.path.splitext(file_path)[1]
    return ext[1:] if ext else ''


def is_test_file(file_path: str) -> bool:
    """
    Determine if a file is a test file
    
    Args:
        file_path: Path to file
        
    Returns:
        True if test file, False otherwise
    """
    path_lower = file_path.lower()
    test_indicators = [
        '/test/', '/tests/', '/testing/',
        'test_', '_test.', 'test.java', 'test.py',
        'spec.js', 'spec.ts', '.spec.', '.test.'
    ]
    return any(indicator in path_lower for indicator in test_indicators)


def is_config_file(file_path: str) -> bool:
    """
    Determine if a file is a configuration file
    
    Args:
        file_path: Path to file
        
    Returns:
        True if config file, False otherwise
    """
    config_extensions = ['xml', 'yml', 'yaml', 'json', 'properties', 'conf', 'cfg', 'ini', 'toml']
    config_files = ['pom.xml', 'build.gradle', 'package.json', 'setup.py', 'requirements.txt']
    
    ext = get_file_extension(file_path)
    basename = os.path.basename(file_path).lower()
    
    return ext in config_extensions or basename in config_files


def get_file_type_category(file_path: str) -> str:
    """
    Categorize file type
    
    Args:
        file_path: Path to file
        
    Returns:
        File type category: 'test', 'config', 'code', 'doc', 'other'
    """
    if is_test_file(file_path):
        return 'test'
    elif is_config_file(file_path):
        return 'config'
    
    ext = get_file_extension(file_path)
    
    # Code files
    code_extensions = ['java', 'py', 'js', 'ts', 'scala', 'kt', 'go', 'rs', 'c', 'cpp', 'h', 'hpp']
    if ext in code_extensions:
        return 'code'
    
    # Documentation
    doc_extensions = ['md', 'txt', 'rst', 'adoc', 'html', 'htm']
    if ext in doc_extensions:
        return 'doc'
    
    return 'other'


def truncate_string(text: str, max_length: int = 100) -> str:
    """
    Truncate string to max length
    
    Args:
        text: Input text
        max_length: Maximum length
        
    Returns:
        Truncated text
    """
    if not text:
        return ""
    return text[:max_length] + "..." if len(text) > max_length else text


def safe_divide(numerator: float, denominator: float, default: float = 0.0) -> float:
    """
    Safe division that handles division by zero
    
    Args:
        numerator: Numerator
        denominator: Denominator
        default: Default value if denominator is 0
        
    Returns:
        Result of division or default
    """
    return numerator / denominator if denominator != 0 else default


def extract_repo_info_from_db_name(db_name: str) -> tuple:
    """
    Extract repo owner and repo name from database name
    
    Args:
        db_name: Database name (e.g., 'apache_kafka')
        
    Returns:
        Tuple of (repo_owner, repo_name)
    """
    parts = db_name.split('_', 1)
    if len(parts) == 2:
        return parts[0], parts[1]
    return None, None


def get_collection_names(repo_owner: str, repo_name: str):
    """
    Get MongoDB collection names for a repository
    
    Args:
        repo_owner: Repository owner (e.g., 'apache')
        repo_name: Repository name (e.g., 'kafka')
        
    Returns:
        Tuple of (ml_collection_name, files_collection_name, graph_collection_name)
    """
    ml_collection = f'ML_Features_{repo_owner}_{repo_name}_corrected'
    files_collection = f'PRs_With_Files_{repo_owner}_{repo_name}'
    graph_collection = f'Hetero_Graphs_{repo_owner}_{repo_name}'
    
    return ml_collection, files_collection, graph_collection


def resolve_collection_names(db, repo_owner: str, repo_name: str) -> Tuple[str, str, str]:
    """
    Resolve repository collection names with runtime fallback to existing names.

    ML features have historically existed in two variants:
    - ML_Features_{owner}_{repo}_corrected
    - ML_Features_{owner}_{repo}
    """
    available = set(db.list_collection_names())

    ml_candidates = [
        f"ML_Features_{repo_owner}_{repo_name}_corrected",
        f"ML_Features_{repo_owner}_{repo_name}",
    ]
    files_candidates = [f"PRs_With_Files_{repo_owner}_{repo_name}"]
    graph_candidates = [f"Hetero_Graphs_{repo_owner}_{repo_name}"]

    ml_collection = next((c for c in ml_candidates if c in available), ml_candidates[0])
    files_collection = next((c for c in files_candidates if c in available), files_candidates[0])
    graph_collection = next((c for c in graph_candidates if c in available), graph_candidates[0])

    return ml_collection, files_collection, graph_collection


def compute_statistics(graphs: List[Dict[str, Any]]) -> Dict[str, Any]:
    """
    Compute statistics across all graphs
    
    Args:
        graphs: List of graph dictionaries
        
    Returns:
        Dictionary of statistics
    """
    stats = {
        'total_graphs': len(graphs),
        'buggy_count': 0,
        'non_buggy_count': 0,
        'avg_commits_per_pr': 0,
        'avg_files_per_pr': 0,
        'avg_files_per_commit': 0,
        'max_commits': 0,
        'max_files': 0,
        'min_commits': float('inf'),
        'min_files': float('inf'),
    }
    
    if not graphs:
        return stats
    
    total_commits = 0
    total_files = 0
    
    for graph in graphs:
        # Count labels
        if graph.get('label') == 'buggy' or graph.get('is_buggy'):
            stats['buggy_count'] += 1
        else:
            stats['non_buggy_count'] += 1
        
        # Count nodes
        num_commits = len(graph.get('commit_nodes', []))
        num_files = len(graph.get('file_nodes', []))
        
        total_commits += num_commits
        total_files += num_files
        
        stats['max_commits'] = max(stats['max_commits'], num_commits)
        stats['max_files'] = max(stats['max_files'], num_files)
        stats['min_commits'] = min(stats['min_commits'], num_commits)
        stats['min_files'] = min(stats['min_files'], num_files)
    
    stats['avg_commits_per_pr'] = total_commits / len(graphs)
    stats['avg_files_per_pr'] = total_files / len(graphs)
    stats['avg_files_per_commit'] = safe_divide(total_files, total_commits)
    
    # Handle case of no files/commits
    if stats['min_commits'] == float('inf'):
        stats['min_commits'] = 0
    if stats['min_files'] == float('inf'):
        stats['min_files'] = 0
    
    return stats


def print_statistics(stats: Dict[str, Any]):
    """Pretty print graph statistics"""
    logger.info("=" * 70)
    logger.info("GRAPH STATISTICS")
    logger.info("=" * 70)
    logger.info(f"Total Graphs: {stats['total_graphs']}")
    logger.info(f"  - Buggy: {stats['buggy_count']} ({stats['buggy_count']/stats['total_graphs']*100:.1f}%)")
    logger.info(f"  - Non-buggy: {stats['non_buggy_count']} ({stats['non_buggy_count']/stats['total_graphs']*100:.1f}%)")
    logger.info("")
    logger.info(f"Commits per PR:")
    logger.info(f"  - Average: {stats['avg_commits_per_pr']:.2f}")
    logger.info(f"  - Range: [{stats['min_commits']}, {stats['max_commits']}]")
    logger.info("")
    logger.info(f"Files per PR:")
    logger.info(f"  - Average: {stats['avg_files_per_pr']:.2f}")
    logger.info(f"  - Range: [{stats['min_files']}, {stats['max_files']}]")
    logger.info("")
    logger.info(f"Average Files per Commit: {stats['avg_files_per_commit']:.2f}")
    logger.info("=" * 70)
