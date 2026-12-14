"""
Build and store heterogeneous graphs for all PRs in the collection

This script:
1. Iterates through all PRs in PRs_With_Files collection
2. Builds a heterogeneous graph for each PR
3. Stores graphs in MongoDB collection (Hetero_Graphs_{repo})
4. Optionally saves pickle files for backup
5. Tracks progress and handles errors gracefully
"""

import os
import sys
import logging
import argparse
import pickle
from pathlib import Path
from typing import Dict, Any, Optional, List
from datetime import datetime, timezone
from tqdm import tqdm
import pymongo
from pymongo import MongoClient
import numpy as np
from multiprocessing import Pool, cpu_count
from functools import partial

BASE_DIR = Path(__file__).resolve().parents[1]
if str(BASE_DIR) not in sys.path:
    sys.path.insert(0, str(BASE_DIR))

from build_hetero_graph_bottom_up import build_heterogeneous_graph_bottom_up
from utils import ensure_dir, resolve_collection_names

logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(levelname)s - %(message)s',
    handlers=[
        logging.FileHandler('build_all_graphs.log'),
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

BASE_DIR = Path(__file__).resolve().parents[2]
DEFAULT_GRAPHS_DIR = BASE_DIR / "graphs"
STRIP_FILE_PATCH_FOR_MONGO = True


def _is_mongo_connectivity_error(exc: Exception) -> bool:
    """Return True when exception represents a MongoDB connectivity failure."""
    connectivity_errors = (
        pymongo.errors.ServerSelectionTimeoutError,
        pymongo.errors.AutoReconnect,
        pymongo.errors.ConnectionFailure,
        pymongo.errors.NetworkTimeout,
    )
    current = exc
    while current is not None:
        if isinstance(current, connectivity_errors):
            return True
        current = current.__cause__
    return False


def _is_mongo_document_too_large_error(exc: Exception) -> bool:
    """Return True when exception indicates MongoDB document size limit exceeded."""
    size_errors = (
        pymongo.errors.DocumentTooLarge,
        pymongo.errors.OperationFailure,
    )
    current = exc
    while current is not None:
        if isinstance(current, size_errors):
            msg = str(current).lower()
            if "document too large" in msg or "bsonobj size" in msg:
                return True
        current = current.__cause__
    return False


def _build_oversize_stub_doc(
    pr_number: int,
    graph: Dict[str, Any],
    repo_owner: str,
    repo_name: str,
    output_path: Optional[Path] = None,
) -> Dict[str, Any]:
    """Create a small MongoDB document when full graph exceeds 16MB."""
    return {
        "pr_number": pr_number,
        "repo_owner": repo_owner,
        "repo_name": repo_name,
        "label": graph.get("label"),
        "too_large_for_mongo": True,
        "stored_to_disk_only": True,
        "graph_pickle_path": str(output_path) if output_path else None,
        "created_at": datetime.now(timezone.utc),
        "graph_version": "1.0",
    }


def _verify_graph_edges(graph: Dict[str, Any], use_file_file_edges: bool) -> bool:
    """
    Lightweight verification of key edge types.

    Returns:
        bool: True if checks pass, False if any expected edges are missing.
    """
    if graph is None:
        return False

    ok = True

    if use_file_file_edges:
        file_nodes = graph.get('file', {}).get('num_nodes', 0)
        file_file_key = ('file', 'relates_to', 'file')
        edge_block = graph.get(file_file_key)
        edge_index = edge_block.get('edge_index') if isinstance(edge_block, dict) else None
        edge_count = 0
        if isinstance(edge_index, np.ndarray) and edge_index.size > 0:
            edge_count = edge_index.shape[1]

        if file_nodes > 1 and edge_count == 0:
            logger.warning(
                "File-to-file edges enabled but none created (files=%s).",
                file_nodes
            )
            ok = False

    return ok


def _serialize_graph_for_mongo(graph: Dict[str, Any]) -> Dict[str, Any]:
    """
    Convert graph dictionary to MongoDB-compatible format.
    Drops `file.patch` by default to keep documents below MongoDB 16MB limit.
    """
    mongo_graph: Dict[str, Any] = {}

    for key, value in graph.items():
        if isinstance(key, tuple):
            edge_key = f"{key[0]}_{key[1]}_{key[2]}"
            mongo_graph[edge_key] = {
                'edge_index': value['edge_index'].tolist() if isinstance(value['edge_index'], np.ndarray) else value['edge_index']
            }
        elif isinstance(value, dict):
            mongo_graph[key] = {}
            for sub_key, sub_value in value.items():
                if STRIP_FILE_PATCH_FOR_MONGO and key == 'file' and sub_key == 'patch':
                    continue
                if isinstance(sub_value, np.ndarray):
                    mongo_graph[key][sub_key] = sub_value.tolist()
                else:
                    mongo_graph[key][sub_key] = sub_value
        else:
            mongo_graph[key] = value

    mongo_graph['created_at'] = datetime.now(timezone.utc)
    mongo_graph['graph_version'] = '1.0'
    return mongo_graph


def _build_single_pr_worker(args_tuple):
    """
    Standalone worker function for parallel graph building
    This function is picklable (no self reference)
    
    Args:
        args_tuple: (pr_number, config_dict)
    """
    pr_number, config = args_tuple
    
    result = {
        'pr_number': pr_number,
        'success': False,
        'skipped': False,
        'failed': False
    }
    
    try:
        # Create new MongoDB connection for this process
        client = MongoClient(config['mongo_uri'])
        db = client[config.get('work_db_name') or config['db_name']]
        graph_collection = db[config['graph_collection_name']]
        save_to_mongo = config.get('save_to_mongo', True)
        
        # Check if graph already exists
        if config['skip_if_exists']:
            if save_to_mongo:
                existing = graph_collection.find_one({'pr_number': pr_number})
            else:
                existing = (Path(config['output_dir']) / f"PR_{pr_number}.pkl").exists()
            if existing:
                result['skipped'] = True
                client.close()
                return result
        
        # Build the graph
        graph = build_heterogeneous_graph_bottom_up(
            pr_number=pr_number,
            repo_owner=config['repo_owner'],
            repo_name=config['repo_name'],
            db_name=config['db_name'],
            mongo_uri=config['mongo_uri'],
            use_file_file_edges=config['use_file_file_edges'],
            use_imports=config['use_imports'],
            use_embeddings=config['use_embeddings'],
            disable_file_code_embedding=config['disable_file_code_embedding'],
            n_similar_prs=config.get('n_similar_prs', 0),
            similar_pr_mode=config.get('similar_pr_mode', 'cosine')
        )
        
        if graph is None:
            result['failed'] = True
            client.close()
            return result

        if config.get('verify_edges', True):
            _verify_graph_edges(graph, config['use_file_file_edges'])
        
        # Serialize for MongoDB, only when the graph goes there
        mongo_graph = _serialize_graph_for_mongo(graph) if save_to_mongo else None
        
        output_path = None
        if config['save_to_disk']:
            output_path = Path(config['output_dir']) / f"PR_{pr_number}.pkl"

        # Store in MongoDB
        try:
            if save_to_mongo:
                graph_collection.update_one(
                    {'pr_number': pr_number},
                    {'$set': mongo_graph},
                    upsert=True
                )
        except Exception as e:
            if _is_mongo_document_too_large_error(e):
                logger.warning("PR #%s exceeds MongoDB doc size; using disk+stub fallback.", pr_number)
                if config['save_to_disk']:
                    with open(output_path, 'wb') as f:
                        pickle.dump(graph, f)
                stub_doc = _build_oversize_stub_doc(
                    pr_number=pr_number,
                    graph=graph,
                    repo_owner=config['repo_owner'],
                    repo_name=config['repo_name'],
                    output_path=output_path
                )
                graph_collection.update_one(
                    {'pr_number': pr_number},
                    {'$set': stub_doc},
                    upsert=True
                )
                result['success'] = True
                client.close()
                return result
            raise

        # Optionally save to disk
        if config['save_to_disk']:
            with open(output_path, 'wb') as f:
                pickle.dump(graph, f)
        
        result['success'] = True
        client.close()
        return result
        
    except Exception as e:
        logger.error(f"Error in parallel worker for PR #{pr_number}: {e}")
        result['failed'] = True
        return result


class GraphBuilder:
    """Build and store graphs for all PRs"""
    
    def __init__(
        self,
        db_name: str,
        repo_owner: str,
        repo_name: str,
        mongo_uri: str = "mongodb://localhost:27017/",
        save_to_disk: bool = True,
        output_dir: str = None,
        use_file_file_edges: bool = True,
        use_imports: bool = False,
        disable_file_code_embedding: bool = False,
        verify_edges: bool = True,
        batch_size: int = 100,
        use_embeddings: bool = False,
        n_similar_prs: int = 0,
        similar_pr_mode: str = "cosine",
        save_to_mongo: bool = True,
        work_db_name: Optional[str] = None,
        pr_list: Optional[List[int]] = None
    ):
        self.db_name = db_name
        # Graphs and the author index cache go to work_db_name when it is given, so that the
        # source database is only read. pr_list restricts the build to those PRs.
        self.save_to_mongo = save_to_mongo
        self.work_db_name = work_db_name
        self.pr_list = pr_list
        self.repo_owner = repo_owner
        self.repo_name = repo_name
        self.mongo_uri = mongo_uri
        self.save_to_disk = save_to_disk
        self.use_file_file_edges = use_file_file_edges
        self.use_imports = use_imports
        self.disable_file_code_embedding = disable_file_code_embedding
        self.verify_edges = verify_edges
        self.batch_size = batch_size
        self.use_embeddings = use_embeddings
        self.n_similar_prs = n_similar_prs
        self.similar_pr_mode = similar_pr_mode
        
        # Setup output directory
        if output_dir is None:
            output_dir = DEFAULT_GRAPHS_DIR / f"{repo_owner}_{repo_name}"
        self.output_dir = ensure_dir(output_dir)
        
        # Connect to MongoDB
        self.client = MongoClient(mongo_uri)
        try:
            self.client.admin.command("ping")
        except Exception as e:
            raise RuntimeError(
                f"Cannot connect to MongoDB at '{mongo_uri}'. "
                "Start MongoDB or pass a reachable URI with --mongo-uri / MONGO_URI."
            ) from e
        self.db = self.client[db_name]
        
        # Get collection names with fallback for ML_Features naming variants
        ml_collection, files_collection, graph_collection = resolve_collection_names(
            self.db, repo_owner, repo_name
        )
        
        self.ml_collection = self.db[ml_collection]
        self.files_collection = self.db[files_collection]
        self.graph_collection_name = graph_collection
        self.graph_collection = self.client[work_db_name or db_name][graph_collection]
        
        # Create indexes for efficient querying
        if self.save_to_mongo:
            self._create_indexes()
        
        # Statistics
        self.stats = {
            'total_prs': 0,
            'successful': 0,
            'failed': 0,
            'skipped': 0,
            'start_time': None,
            'end_time': None
        }
    
    def _create_indexes(self):
        """Create indexes on graph collection for efficient querying"""
        try:
            # Index on PR number for fast lookup
            self.graph_collection.create_index([('pr_number', pymongo.ASCENDING)], unique=True)
            # Index on label for filtering buggy/non-buggy
            self.graph_collection.create_index([('label', pymongo.ASCENDING)])
            # Index on repository
            self.graph_collection.create_index([
                ('repo_owner', pymongo.ASCENDING),
                ('repo_name', pymongo.ASCENDING)
            ])
            # Compound index for common queries
            self.graph_collection.create_index([
                ('repo_owner', pymongo.ASCENDING),
                ('repo_name', pymongo.ASCENDING),
                ('label', pymongo.ASCENDING)
            ])
            logger.info(f"✅ Created indexes on {self.graph_collection_name}")
        except Exception as e:
            logger.warning(f"Index creation warning: {e}")
    
    def _serialize_graph_for_mongo(self, graph: Dict[str, Any]) -> Dict[str, Any]:
        """
        Convert graph dictionary to MongoDB-compatible format
        Converts numpy arrays to lists for storage
        """
        return _serialize_graph_for_mongo(graph)
    
    def _save_to_disk(self, graph: Dict[str, Any], pr_number: int):
        """Save graph as pickle file"""
        try:
            output_path = self.output_dir / f"PR_{pr_number}.pkl"
            with open(output_path, 'wb') as f:
                pickle.dump(graph, f)
            logger.debug(f"Saved graph to {output_path}")
        except Exception as e:
            logger.error(f"Failed to save graph to disk for PR #{pr_number}: {e}")
    
    def build_and_store_graph(self, pr_number: int, skip_if_exists: bool = True) -> bool:
        """
        Build graph for a single PR and store it
        
        Args:
            pr_number: PR number to build graph for
            skip_if_exists: If True, skip if graph already exists
        
        Returns:
            bool: True if successful, False otherwise
        """
        try:
            # Check if graph already exists (only if skip_if_exists is True)
            if skip_if_exists:
                if self.save_to_mongo:
                    existing = self.graph_collection.find_one({'pr_number': pr_number})
                else:
                    existing = (self.output_dir / f"PR_{pr_number}.pkl").exists()
                if existing:
                    logger.debug(f"Graph for PR #{pr_number} already exists, skipping...")
                    self.stats['skipped'] += 1
                    return True
            
            # Build the graph
            graph = build_heterogeneous_graph_bottom_up(
                pr_number=pr_number,
                repo_owner=self.repo_owner,
                repo_name=self.repo_name,
                db_name=self.db_name,
                mongo_uri=self.mongo_uri,
                use_file_file_edges=self.use_file_file_edges,
                use_imports=self.use_imports,
                use_embeddings=self.use_embeddings,
                disable_file_code_embedding=self.disable_file_code_embedding,
                n_similar_prs=self.n_similar_prs,
                similar_pr_mode=self.similar_pr_mode
            )

            
            if graph is None:
                logger.warning(f"Failed to build graph for PR #{pr_number}")
                self.stats['failed'] += 1
                return False

            if self.verify_edges:
                _verify_graph_edges(graph, self.use_file_file_edges)
            
            mongo_graph = self._serialize_graph_for_mongo(graph) if self.save_to_mongo else None
            output_path = None
            if self.save_to_disk:
                output_path = self.output_dir / f"PR_{pr_number}.pkl"

            try:
                if self.save_to_mongo:
                    self.graph_collection.update_one(
                        {'pr_number': pr_number},
                        {'$set': mongo_graph},
                        upsert=True
                    )
            except Exception as e:
                if _is_mongo_document_too_large_error(e):
                    logger.warning("PR #%s exceeds MongoDB doc size; using disk+stub fallback.", pr_number)
                    if self.save_to_disk:
                        with open(output_path, 'wb') as f:
                            pickle.dump(graph, f)
                    stub_doc = _build_oversize_stub_doc(
                        pr_number=pr_number,
                        graph=graph,
                        repo_owner=self.repo_owner,
                        repo_name=self.repo_name,
                        output_path=output_path
                    )
                    self.graph_collection.update_one(
                        {'pr_number': pr_number},
                        {'$set': stub_doc},
                        upsert=True
                    )
                    self.stats['successful'] += 1
                    return True
                raise

            # Optionally save to disk
            if self.save_to_disk:
                self._save_to_disk(graph, pr_number)
            
            self.stats['successful'] += 1
            return True
            
        except Exception as e:
            if _is_mongo_connectivity_error(e):
                self.stats['failed'] += 1
                raise RuntimeError(
                    f"MongoDB connectivity lost while processing PR #{pr_number}. "
                    "Aborting run to avoid repeated timeout failures. "
                    "Restart MongoDB / fix MONGO_URI and rerun."
                ) from e
            logger.error(f"Error building graph for PR #{pr_number}: {e}")
            self.stats['failed'] += 1
            return False
    

    
    def build_all_graphs_parallel(self, limit: Optional[int] = None, skip_existing: bool = True, workers: int = 4):
        """
        Build graphs for all PRs using parallel processing
        
        Args:
            limit: Maximum number of PRs to process (None = all)
            skip_existing: Skip PRs that already have graphs
            workers: Number of parallel workers (default: 4)
        """
        logger.info("="*70)
        logger.info(f"Building Graphs in PARALLEL MODE with {workers} workers")
        logger.info(f"Repository: {self.repo_owner}/{self.repo_name}")
        logger.info("="*70)
        
        # Get all PR numbers
        query = {}
        pr_cursor = self.files_collection.find(query, {'pr_number': 1, '_id': 0})
        
        pr_numbers = [doc['pr_number'] for doc in pr_cursor]
        if self.pr_list is not None:
            wanted = set(self.pr_list)
            pr_numbers = [n for n in pr_numbers if n in wanted]
        if limit:
            pr_numbers = pr_numbers[:limit]
        self.stats['total_prs'] = len(pr_numbers)
        
        logger.info(f"Found {len(pr_numbers)} PRs to process")
        logger.info(f"Output directory: {self.output_dir}")
        logger.info(f"MongoDB collection: {self.graph_collection_name}")
        logger.info(f"Save to disk: {self.save_to_disk}")
        logger.info(f"Use file-to-file edges: {self.use_file_file_edges}")
        logger.info("="*70)
        
        if skip_existing:
            if self.save_to_mongo:
                existing_count = self.graph_collection.count_documents({})
                logger.info(f"Found {existing_count} existing graphs in MongoDB")
            else:
                existing_count = len(list(self.output_dir.glob("PR_*.pkl")))
                logger.info(f"Found {existing_count} existing graph files on disk")
        
        self.stats['start_time'] = datetime.now(timezone.utc)
        
        # Create configuration dict (picklable, no MongoDB connections)
        config = {
            'repo_owner': self.repo_owner,
            'repo_name': self.repo_name,
            'db_name': self.db_name,
            'mongo_uri': self.mongo_uri,
            'graph_collection_name': self.graph_collection_name,
            'use_file_file_edges': self.use_file_file_edges,
            'use_imports': self.use_imports,
            'use_embeddings': self.use_embeddings,
            'disable_file_code_embedding': self.disable_file_code_embedding,
            'n_similar_prs': self.n_similar_prs,
            'similar_pr_mode': self.similar_pr_mode,
            'verify_edges': self.verify_edges,
            'save_to_disk': self.save_to_disk,
            'output_dir': str(self.output_dir),
            'skip_if_exists': skip_existing,
            'save_to_mongo': self.save_to_mongo,
            'work_db_name': self.work_db_name
        }
        
        # Create argument tuples for each PR
        args_list = [(pr_num, config) for pr_num in pr_numbers]
        
        # Process in parallel with progress bar
        with Pool(processes=workers) as pool:
            results = list(tqdm(
                pool.imap(_build_single_pr_worker, args_list),
                total=len(pr_numbers),
                desc=f"Building graphs ({workers} workers)"
            ))
        
        # Aggregate results
        for result in results:
            if result['success']:
                self.stats['successful'] += 1
            elif result['skipped']:
                self.stats['skipped'] += 1
            elif result['failed']:
                self.stats['failed'] += 1
        
        self.stats['end_time'] = datetime.now(timezone.utc)
        self._log_final_summary()
    
    def build_all_graphs(self, limit: Optional[int] = None, skip_existing: bool = True):
        """
        Build graphs for all PRs in the collection (SEQUENTIAL)
        
        Args:
            limit: Maximum number of PRs to process (None = all)
            skip_existing: Skip PRs that already have graphs
        """
        logger.info("="*70)
        logger.info(f"Building Heterogeneous Graphs for {self.repo_owner}/{self.repo_name}")
        logger.info("="*70)
        
        # Get all PR numbers from files collection
        query = {}
        pr_cursor = self.files_collection.find(query, {'pr_number': 1, '_id': 0})
        
        pr_numbers = [doc['pr_number'] for doc in pr_cursor]
        if self.pr_list is not None:
            wanted = set(self.pr_list)
            pr_numbers = [n for n in pr_numbers if n in wanted]
        if limit:
            pr_numbers = pr_numbers[:limit]
        self.stats['total_prs'] = len(pr_numbers)
        
        logger.info(f"Found {len(pr_numbers)} PRs to process")
        logger.info(f"Output directory: {self.output_dir}")
        logger.info(f"MongoDB collection: {self.graph_collection_name}")
        logger.info(f"Save to disk: {self.save_to_disk}")
        logger.info(f"Use file-to-file edges: {self.use_file_file_edges}")
        logger.info("="*70)
        
        # Check existing graphs
        if skip_existing:
            if self.save_to_mongo:
                existing_count = self.graph_collection.count_documents({})
                logger.info(f"Found {existing_count} existing graphs in MongoDB")
            else:
                existing_count = len(list(self.output_dir.glob("PR_*.pkl")))
                logger.info(f"Found {existing_count} existing graph files on disk")
        
        self.stats['start_time'] = datetime.now(timezone.utc)
        
        # Process PRs with progress bar
        with tqdm(total=len(pr_numbers), desc="Building graphs") as pbar:
            for pr_number in pr_numbers:
                success = self.build_and_store_graph(pr_number, skip_if_exists=skip_existing)
                
                pbar.update(1)
                pbar.set_postfix({
                    'Success': self.stats['successful'],
                    'Failed': self.stats['failed'],
                    'Skipped': self.stats['skipped']
                })
                
                # Periodic logging
                if (self.stats['successful'] + self.stats['failed']) % 100 == 0:
                    self._log_progress()
        
        self.stats['end_time'] = datetime.now(timezone.utc)
        self._log_final_summary()
    
    def _log_progress(self):
        """Log current progress"""
        total_processed = self.stats['successful'] + self.stats['failed']
        success_rate = (self.stats['successful'] / total_processed * 100) if total_processed > 0 else 0
        
        logger.info(f"Progress: {total_processed}/{self.stats['total_prs']} "
                   f"| Success: {self.stats['successful']} "
                   f"| Failed: {self.stats['failed']} "
                   f"| Skipped: {self.stats['skipped']} "
                   f"| Success Rate: {success_rate:.1f}%")
    
    def _log_final_summary(self):
        """Log final summary statistics"""
        duration = (self.stats['end_time'] - self.stats['start_time']).total_seconds()
        success_rate = (self.stats['successful'] / self.stats['total_prs'] * 100) if self.stats['total_prs'] > 0 else 0
        
        logger.info("="*70)
        logger.info("FINAL SUMMARY")
        logger.info("="*70)
        logger.info(f"Total PRs: {self.stats['total_prs']}")
        logger.info(f"Successfully built: {self.stats['successful']}")
        logger.info(f"Failed: {self.stats['failed']}")
        logger.info(f"Skipped (existing): {self.stats['skipped']}")
        logger.info(f"Success rate: {success_rate:.1f}%")
        logger.info(f"Duration: {duration:.1f} seconds ({duration/60:.1f} minutes)")
        logger.info(f"Average time per graph: {duration/self.stats['total_prs']:.2f} seconds")
        logger.info(f"MongoDB collection: {self.graph_collection_name}")
        logger.info(f"Total graphs in collection: {self.graph_collection.count_documents({})}")
        if self.save_to_disk:
            logger.info(f"Graphs saved to: {self.output_dir}")
        logger.info("="*70)
    
    def get_statistics(self) -> Dict[str, Any]:
        """Get collection statistics"""
        stats = {
            'total_graphs': self.graph_collection.count_documents({}),
            'buggy_graphs': self.graph_collection.count_documents({'label': 1}),
            'non_buggy_graphs': self.graph_collection.count_documents({'label': 0}),
        }
        
        # Get node/edge statistics from a sample
        sample = self.graph_collection.find_one({})
        if sample:
            stats['sample_pr'] = sample.get('pr_number')
            stats['sample_structure'] = {
                'pr_nodes': sample.get('pr', {}).get('num_nodes', 0),
                'commit_nodes': sample.get('commit', {}).get('num_nodes', 0),
                'file_nodes': sample.get('file', {}).get('num_nodes', 0),
                'author_nodes': sample.get('author', {}).get('num_nodes', 0),
            }
        
        return stats
    
    def close(self):
        """Close MongoDB connection"""
        self.client.close()


def main():
    parser = argparse.ArgumentParser(
        description='Build heterogeneous graphs for all PRs and store in MongoDB'
    )
    parser.add_argument('--db-name', type=str, required=True, 
                       help='Database name')
    parser.add_argument('--repo-owner', type=str, required=True,
                       help='Repository owner (e.g., apache)')
    parser.add_argument('--repo-name', type=str, required=True,
                       help='Repository name (e.g., kafka)')
    parser.add_argument('--mongo-uri', type=str, default=os.getenv('MONGO_URI', 'mongodb://localhost:27017/'),
                       help='MongoDB connection URI')
    parser.add_argument('--output-dir', type=str, default=None,
                       help='Directory to save pickle files (default: PRism_Data_Collection/graphs/{owner}_{repo})')
    parser.add_argument('--save-to-disk', action='store_true', default=True,
                       help='Save graphs as pickle files (default: True)')
    parser.add_argument('--no-save-to-disk', action='store_false', dest='save_to_disk',
                       help='Do not save graphs as pickle files')
    parser.add_argument('--use-file-file-edges', action='store_true', default=True,
                       help='Include file-to-file edges (default: True)')
    parser.add_argument('--no-file-file-edges', action='store_false', dest='use_file_file_edges',
                       help='Exclude file-to-file edges')
    parser.add_argument('--use-embeddings', action='store_true', default=False,
                       help='Use node encoders with text embeddings (default: False)')
    parser.add_argument('--use-imports', action='store_true', default=False,
                       help='Parse file imports for file-to-file edges (default: False)')
    parser.add_argument('--disable-file-code-embedding', action='store_true', default=False,
                       help='Skip CodeBERT for file patches (use zeros)')
    parser.add_argument('--n-similar-prs', type=int, default=0,
                       help='Number of related PRs to link to each PR (default: 0)')
    parser.add_argument('--similar-pr-mode', type=str, default='cosine',
                       choices=['cosine', 'same_author_recent', 'author_overlap_recent'],
                       help='How to choose related PRs when n-similar-prs > 0')
    parser.add_argument('--no-verify-edges', action='store_false', dest='verify_edges',
                       help='Disable lightweight edge verification warnings')
    parser.add_argument('--limit', type=int, default=None,
                       help='Limit number of PRs to process (default: all)')
    parser.add_argument('--skip-existing', action='store_true', default=True,
                       help='Skip PRs with existing graphs (default: True)')
    parser.add_argument('--rebuild-all', action='store_false', dest='skip_existing',
                       help='Rebuild all graphs, overwriting existing ones')
    parser.add_argument('--batch-size', type=int, default=100,
                       help='Batch size for progress logging (default: 100)')
    parser.add_argument('--no-save-to-mongo', action='store_false', dest='save_to_mongo', default=True,
                       help='Do not store graphs in MongoDB; keep only the pickle files')
    parser.add_argument('--work-db-name', type=str, default=None,
                       help='Database for built graphs and the author index cache '
                            '(default: --db-name). Leaves the source database untouched.')
    parser.add_argument('--pr-list', type=str, default=None,
                       help='CSV with a pr_number column, or one PR number per line: build only these PRs')
    parser.add_argument('--parallel', action='store_true', default=False,
                       help='Use parallel processing for faster builds')
    parser.add_argument('--workers', type=int, default=None,
                       help='Number of parallel workers (default: CPU count)')
    code = parser.add_argument_group(
        'code nodes (S9)',
        'Graph version 6: method and AST nodes from each PR\'s real change, read from a local clone with '
        'the PR heads under refs/prrisk/pr/<n> (tools/fetch_pr_refs.py). Builds the inherited part as '
        'model A does. Graphs are stored as pickles; MongoDB gets a small index row per PR. '
        'See docs/studies/S9_BUILD_PLAN.md.')
    code.add_argument('--code-nodes', action='store_true', default=False,
                      help='Build version 6 graphs with method and AST nodes')
    code.add_argument('--repo-path', type=str, default=None,
                      help='Local git clone of the repository (required with --code-nodes)')
    code.add_argument('--allow-version-mismatch', action='store_true', default=False,
                      help='Build even if lizard or tree-sitter differ from requirements-graph.txt '
                           '(the versions are recorded in every graph)')
    code.add_argument('--text-embeddings', action='store_true', default=False,
                      help='With --code-nodes: add the seniors\' CodeBERT embeddings to the PR, commit and file '
                           'nodes. The code text is each file\'s own PR diff from the clone (base to head), '
                           'not one commit\'s stored patch. Uses the GPU when there is one')
    code.add_argument('--skip-code-nodes', action='store_true', default=False,
                      help='With --code-nodes: build from the real change but leave the method and ast '
                           'stores empty (the model without the new nodes)')
    code.add_argument('--summarise', action='store_true', default=False,
                      help='Only summarise an existing version 6 build in --output-dir '
                           '(build_summary.json and build_summary.md)')

    args = parser.parse_args()
    
    # Auto-detect worker count if parallel mode enabled
    if args.parallel and args.workers is None:
        args.workers = cpu_count()
    
    if args.work_db_name:
        # Read by build_hetero_graph_bottom_up (also in worker processes) for the author index cache.
        os.environ['PRISM_WORK_DB'] = args.work_db_name
    
    pr_list = None
    if args.pr_list:
        import csv as _csv
        with open(args.pr_list, newline='') as f:
            first = f.readline()
            f.seek(0)
            if 'pr_number' in first:
                pr_list = [int(r['pr_number']) for r in _csv.DictReader(f)]
            else:
                pr_list = [int(line.strip()) for line in f if line.strip()]
        logger.info(f"Restricting the build to {len(pr_list)} PRs from {args.pr_list}")

    if args.code_nodes or args.summarise:
        from build_code_graphs import run_code_build
        return run_code_build(args, pr_list)

    # Create graph builder
    builder = GraphBuilder(
        db_name=args.db_name,
        repo_owner=args.repo_owner,
        repo_name=args.repo_name,
        mongo_uri=args.mongo_uri,
        save_to_disk=args.save_to_disk,
        output_dir=args.output_dir,
        use_file_file_edges=args.use_file_file_edges,
        use_imports=args.use_imports,
        disable_file_code_embedding=args.disable_file_code_embedding,
        verify_edges=args.verify_edges,
        batch_size=args.batch_size,
        use_embeddings=args.use_embeddings,
        n_similar_prs=args.n_similar_prs,
        similar_pr_mode=args.similar_pr_mode,
        save_to_mongo=args.save_to_mongo,
        work_db_name=args.work_db_name,
        pr_list=pr_list
    )
    
    try:
        # Build all graphs (parallel or sequential)
        if args.parallel:
            logger.info(f"🚀 Using PARALLEL mode with {args.workers} workers")
            builder.build_all_graphs_parallel(
                limit=args.limit,
                skip_existing=args.skip_existing,
                workers=args.workers
            )
        else:
            logger.info("📝 Using SEQUENTIAL mode")
            builder.build_all_graphs(
                limit=args.limit,
                skip_existing=args.skip_existing
            )
        
        # Show statistics
        logger.info("\n" + "="*70)
        logger.info("COLLECTION STATISTICS")
        logger.info("="*70)
        stats = builder.get_statistics()
        for key, value in stats.items():
            logger.info(f"{key}: {value}")
        logger.info("="*70)
        
    except KeyboardInterrupt:
        logger.warning("\n⚠️  Process interrupted by user")
        builder._log_final_summary()
    except Exception as e:
        logger.error(f"Fatal error: {e}", exc_info=True)
    finally:
        builder.close()


if __name__ == '__main__':
    sys.exit(main() or 0)
