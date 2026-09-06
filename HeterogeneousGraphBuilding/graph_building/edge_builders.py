"""
Bottom-Up Edge Builders for Bug Prediction

This module builds bottom-up edges with explicit reverse relations:
- File → Commit (files inform commits about changes)
- Commit → PR (commits inform PR about patterns)
- Author → Commit (authors inform commits about expertise)
- Author → PR (author informs PR about history)
- File ↔ File (undirected import/directory relationships)

Philosophy: Information flows from code/developers TO PR prediction,
but reverse edges are added to enable bidirectional message passing.
"""
import numpy as np
import logging
import re
from typing import Dict, Any, List, Tuple, Set, Optional
from collections import defaultdict

logger = logging.getLogger(__name__)


class EdgeBuilder:
    """Base class for edge builders"""
    
    def build_edges(self, *args, **kwargs) -> np.ndarray:
        """
        Build edges and return edge_index array
        
        Returns:
            edge_index: [2, num_edges] numpy array where:
                - edge_index[0] = source node indices
                - edge_index[1] = target node indices
        """
        raise NotImplementedError


def reverse_edge_index(edge_index: np.ndarray) -> np.ndarray:
    """
    Reverse direction of edges in edge_index.

    Args:
        edge_index: [2, num_edges] array

    Returns:
        Reversed edge_index with shape [2, num_edges]
    """
    if edge_index is None or edge_index.size == 0:
        return np.array([[], []], dtype=np.int64)
    return edge_index[[1, 0], :]


class FileToCommitEdgeBuilder(EdgeBuilder):
    """
    Builds File → Commit edges (BOTTOM-UP)
    
    Semantics: Files inform commits about what code changed
    Direction: File (source) → Commit (target)
    """
    
    def build_edges(self, commit_to_files_mapping: List[List[int]]) -> np.ndarray:
        """
        Build File → Commit edges
        
        Args:
            commit_to_files_mapping: List where commit_to_files_mapping[i]
                                    contains file indices modified by commit i
        
        Returns:
            edge_index: [2, num_edges] where edges are File → Commit
        
        Example:
            If commit 0 modifies files [2, 5, 7]:
            Creates edges: (2→0), (5→0), (7→0)
        """
        edges = []
        
        for commit_idx, file_indices in enumerate(commit_to_files_mapping):
            for file_idx in file_indices:
                # File → Commit (file is source, commit is target)
                edges.append((file_idx, commit_idx))
        
        if not edges:
            logger.warning("No File→Commit edges created")
            return np.array([[], []], dtype=np.int64)
        
        source_nodes = np.array([e[0] for e in edges], dtype=np.int64)  # Files
        target_nodes = np.array([e[1] for e in edges], dtype=np.int64)  # Commits
        
        edge_index = np.vstack([source_nodes, target_nodes])
        
        logger.debug(f"Built {len(edges)} File→Commit edges")
        return edge_index


class CommitToPREdgeBuilder(EdgeBuilder):
    """
    Builds Commit → PR edges (BOTTOM-UP)
    
    Semantics: Commits inform PR about overall change patterns
    Direction: Commit (source) → PR (target, always node 0)
    """
    
    def build_edges(self, num_commits: int) -> np.ndarray:
        """
        Build Commit → PR edges
        
        Args:
            num_commits: Number of commits in the PR
        
        Returns:
            edge_index: [2, num_commits] where all commits point to PR (node 0)
        
        Example:
            If PR has 3 commits:
            Creates edges: (0→PR), (1→PR), (2→PR)
        """
        if num_commits == 0:
            logger.warning("No commits to create Commit→PR edges")
            return np.array([[], []], dtype=np.int64)
        
        # All commits → PR (node 0)
        source_nodes = np.arange(num_commits, dtype=np.int64)  # Commit indices
        target_nodes = np.zeros(num_commits, dtype=np.int64)   # All point to PR (0)
        
        edge_index = np.vstack([source_nodes, target_nodes])
        
        logger.debug(f"Built {num_commits} Commit→PR edges")
        return edge_index


class AuthorToCommitEdgeBuilder(EdgeBuilder):
    """
    Builds Author → Commit edges (BOTTOM-UP)
    
    Semantics: Authors inform commits about developer expertise
    Direction: Author (source) → Commit (target)
    """
    
    def build_edges(self, commit_to_author_mapping: Dict[int, int]) -> np.ndarray:
        """
        Build Author → Commit edges
        
        Args:
            commit_to_author_mapping: Dict mapping commit_idx → author_idx
        
        Returns:
            edge_index: [2, num_edges] where edges are Author → Commit
        
        Example:
            If author 3 wrote commits [0, 2, 5]:
            Creates edges: (3→0), (3→2), (3→5)
        """
        if not commit_to_author_mapping:
            logger.warning("No commit-author mapping, skipping Author→Commit edges")
            return np.array([[], []], dtype=np.int64)
        
        # Author → Commit
        edges = [(author_idx, commit_idx) 
                 for commit_idx, author_idx in commit_to_author_mapping.items()]
        
        source_nodes = np.array([e[0] for e in edges], dtype=np.int64)  # Authors
        target_nodes = np.array([e[1] for e in edges], dtype=np.int64)  # Commits
        
        edge_index = np.vstack([source_nodes, target_nodes])
        
        logger.debug(f"Built {len(edges)} Author→Commit edges")
        return edge_index


class AuthorToPREdgeBuilder(EdgeBuilder):
    """
    Builds Author → PR edge (BOTTOM-UP)
    
    Semantics: PR author's contribution history informs PR bug risk
    Direction: Author (source) → PR (target, always node 0)
    """
    
    def build_edges(self, pr_author_idx: Optional[int]) -> np.ndarray:
        """
        Build Author → PR edge
        
        Args:
            pr_author_idx: Index of PR author (or None if not found)
        
        Returns:
            edge_index: [2, 1] with single edge Author → PR, or empty if no author
        
        Example:
            If PR author is author 2:
            Creates edge: (2→PR)
        """
        if pr_author_idx is None:
            logger.warning("No PR author found, skipping Author→PR edge")
            return np.array([[], []], dtype=np.int64)
        
        # PR Author → PR (node 0)
        source_nodes = np.array([pr_author_idx], dtype=np.int64)
        target_nodes = np.array([0], dtype=np.int64)
        
        edge_index = np.vstack([source_nodes, target_nodes])
        
        logger.debug("Built 1 Author→PR edge")
        return edge_index


class FileToFileEdgeBuilder(EdgeBuilder):
    """
    Builds edges between File nodes based on import relationships
    
    This is the most complex edge type. We analyze file paths and 
    (optionally) code content to determine import relationships.
    
    For Java files: Look for import statements
    For Python files: Look for import/from statements
    For general case: Use directory structure as proxy for relationships
    """
    
    def __init__(self, use_imports: bool = False, use_directory_structure: bool = True):
        """
        Initialize File-to-File edge builder
        
        Args:
            use_imports: Whether to parse import statements (requires code access)
            use_directory_structure: Use directory structure as proxy for relationships
        """
        super().__init__()
        self.use_imports = use_imports
        self.use_directory_structure = use_directory_structure
    
    def extract_java_imports(self, code: str, file_path: str) -> Set[str]:
        """
        Extract import statements from Java code
        
        Args:
            code: Java source code
            file_path: Path to the file
            
        Returns:
            Set of imported class paths
        """
        imports = set()
        
        # Match: import package.Class;
        import_pattern = r'import\s+(?:static\s+)?([a-zA-Z0-9_.]+)\s*;'
        matches = re.findall(import_pattern, code)
        
        for match in matches:
            imports.add(match)
        
        return imports
    
    def extract_python_imports(self, code: str, file_path: str) -> Set[str]:
        """
        Extract import statements from Python code
        
        Args:
            code: Python source code
            file_path: Path to the file
            
        Returns:
            Set of imported module paths
        """
        imports = set()
        
        # Match: import module or from module import ...
        import_patterns = [
            r'import\s+([a-zA-Z0-9_\.]+)',
            r'from\s+([a-zA-Z0-9_\.]+)\s+import'
        ]
        
        for pattern in import_patterns:
            matches = re.findall(pattern, code)
            imports.update(matches)
        
        return imports
    
    def get_directory(self, file_path: str) -> str:
        """Get directory path from file path"""
        parts = file_path.replace('\\', '/').split('/')
        if len(parts) > 1:
            return '/'.join(parts[:-1])
        return ''
    
    def are_files_related_by_directory(self, file_path1: str, file_path2: str,  max_depth_diff: int = 0) -> bool:
        """
        Check if two files are related based on directory structure
        
        Files are considered related if:
        - They are in the EXACT same directory (depth_diff=0)
        - They are in parent-child directories within max_depth_diff levels
        
        Args:
            file_path1: First file path
            file_path2: Second file path
            max_depth_diff: Maximum directory depth difference (0=same dir only, 1=parent-child, etc.)
            
        Returns:
            True if files are related, False otherwise
        """
        dir1 = self.get_directory(file_path1)
        dir2 = self.get_directory(file_path2)
        
        # Exact same directory
        if dir1 == dir2:
            return True
        
        # Check if within max depth difference
        if max_depth_diff > 0:
            if dir1.startswith(dir2 + '/') or dir2.startswith(dir1 + '/'):
                # Count levels difference
                diff = abs(dir1.count('/') - dir2.count('/'))
                if diff <= max_depth_diff:
                    return True
        
        return False
    
    def build_edges(self, files: List[Dict[str, Any]], 
                   file_codes: Dict[int, str] = None) -> np.ndarray:
        """
        Build File-to-File edges
        
        Args:
            files: List of file dictionaries with 'path' field
            file_codes: Optional dictionary mapping file index to code content
            
        Returns:
            Edge index array of shape [2, num_edges]
            Bidirectional edges (both directions)
        """
        num_files = len(files)
        if num_files <= 1:
            return np.array([[], []], dtype=np.int64)
        
        edges = set()  # Set of (source_idx, target_idx) tuples
        
        # Build file path to index mapping
        file_path_to_idx = {
            files[i].get('filename', files[i].get('path', files[i].get('file_path', ''))): i 
            for i in range(num_files)
        }
        
        # Strategy 1: Use import relationships (if code available)
        if self.use_imports and file_codes:
            for file_idx, file_data in enumerate(files):
                file_path = file_data.get('filename', file_data.get('path', file_data.get('file_path', '')))
                code = file_codes.get(file_idx, '')
                
                if not code:
                    continue
                
                # Extract imports based on file type
                imports = set()
                if file_path.endswith('.java'):
                    imports = self.extract_java_imports(code, file_path)
                elif file_path.endswith('.py'):
                    imports = self.extract_python_imports(code, file_path)
                
                # Match imports to other files in the PR
                for imported in imports:
                    for other_path, other_idx in file_path_to_idx.items():
                        if other_idx == file_idx:
                            continue
                        
                        # Check if import matches file path
                        # For Java: com.example.Class -> com/example/Class.java
                        # For Python: package.module -> package/module.py
                        if file_path.endswith('.java'):
                            expected_path = imported.replace('.', '/') + '.java'
                            # Also check for inner classes: com.example.Outer$Inner
                            base_class = imported.split('$')[0]
                            expected_base_path = base_class.replace('.', '/') + '.java'
                            if other_path.endswith(expected_path) or other_path.endswith(expected_base_path):
                                edges.add((file_idx, other_idx))
                                edges.add((other_idx, file_idx))
                        elif file_path.endswith('.py'):
                            expected_path = imported.replace('.', '/') + '.py'
                            if other_path.endswith(expected_path):
                                edges.add((file_idx, other_idx))
                                edges.add((other_idx, file_idx))
        
        # Strategy 2: Use directory structure (only same directory by default)
        if self.use_directory_structure:
            for i in range(num_files):
                for j in range(i + 1, num_files):
                    file_path1 = files[i].get('filename', files[i].get('path', files[i].get('file_path', '')))
                    file_path2 = files[j].get('filename', files[j].get('path', files[j].get('file_path', '')))
                    
                    # Only connect files in EXACT same directory (max_depth_diff=0)
                    # This avoids creating too many edges while still capturing module-level relationships
                    if self.are_files_related_by_directory(file_path1, file_path2, max_depth_diff=0):
                        # Add both directions (bidirectional)
                        edges.add((i, j))
                        edges.add((j, i))
        
        if not edges:
            return np.array([[], []], dtype=np.int64)
        
        # Convert to list for stable ordering
        edges = list(edges)
        
        # Convert to edge_index format
        source_nodes = np.array([e[0] for e in edges], dtype=np.int64)
        target_nodes = np.array([e[1] for e in edges], dtype=np.int64)
        
        edge_index = np.vstack([source_nodes, target_nodes])
        
        logger.debug(f"Built {len(edges)} File-to-File edges")
        return edge_index


def build_all_edges_bottom_up(
    commits: List[Dict[str, Any]], 
    files: List[Dict[str, Any]],
    commit_to_files: List[List[int]],
    commit_to_author: Dict[int, int],
    pr_author_idx: Optional[int],
    use_file_imports: bool = False,
    file_codes: Dict[int, str] = None
) -> Dict[str, np.ndarray]:
    """
    Build all bottom-up edge types for a single PR graph
    
    Args:
        commits: List of commit dictionaries
        files: List of file dictionaries
        commit_to_files: Mapping of commit index to file indices
        commit_to_author: Mapping of commit index to author index
        pr_author_idx: Index of PR author (or None)
        use_file_imports: Whether to use import relationships for file-to-file edges
        file_codes: Optional code content for files
        
    Returns:
        Dictionary with edge indices for all bottom-up edge types,
        including reverse relations for bidirectional message passing.
    """
    # Build File → Commit edges
    file_to_commit_builder = FileToCommitEdgeBuilder()
    file_to_commit_edges = file_to_commit_builder.build_edges(commit_to_files)
    
    # Build Commit → PR edges
    commit_to_pr_builder = CommitToPREdgeBuilder()
    commit_to_pr_edges = commit_to_pr_builder.build_edges(len(commits))
    
    # Build Author → Commit edges
    author_to_commit_builder = AuthorToCommitEdgeBuilder()
    author_to_commit_edges = author_to_commit_builder.build_edges(commit_to_author)
    
    # Build Author → PR edge
    author_to_pr_builder = AuthorToPREdgeBuilder()
    author_to_pr_edges = author_to_pr_builder.build_edges(pr_author_idx)
    
    # Build File ↔ File edges
    file_file_builder = FileToFileEdgeBuilder(
        use_imports=use_file_imports,
        use_directory_structure=True
    )
    file_to_file_edges = file_file_builder.build_edges(files, file_codes)
    
    # Reverse edges for bidirectional message passing
    commit_to_file_edges = reverse_edge_index(file_to_commit_edges)
    pr_to_commit_edges = reverse_edge_index(commit_to_pr_edges)
    commit_to_author_edges = reverse_edge_index(author_to_commit_edges)
    pr_to_author_edges = reverse_edge_index(author_to_pr_edges)

    return {
        'file_to_commit': file_to_commit_edges,
        'commit_to_file': commit_to_file_edges,
        'commit_to_pr': commit_to_pr_edges,
        'pr_to_commit': pr_to_commit_edges,
        'author_to_commit': author_to_commit_edges,
        'commit_to_author': commit_to_author_edges,
        'author_to_pr': author_to_pr_edges,
        'pr_to_author': pr_to_author_edges,
        'file_to_file': file_to_file_edges,
    }
