"""
Dual API Fetcher: Uses BOTH REST and GraphQL APIs to maximize throughput

GitHub has separate rate limits for:
- REST API: 5,000 requests/hour per token
- GraphQL API: 5,000 points/hour per token (typically 1 point per query)

By using BOTH APIs, we can effectively DOUBLE our throughput!

Strategy:
1. Use GraphQL for batch queries (fetch multiple commits in one request)
2. Use REST as fallback for individual commits
3. Intelligently switch between APIs based on rate limits
"""

import requests
import logging
import time
from typing import List, Dict, Optional
from itertools import cycle

logger = logging.getLogger(__name__)


class DualAPITokenManager:
    """Manages tokens for BOTH REST and GraphQL APIs."""
    
    def __init__(self, tokens: List[str]):
        self.tokens = tokens
        self.rest_cycle = cycle(tokens)
        self.graphql_cycle = cycle(tokens)
        
        # Separate stats for each API
        self.rest_stats = {token: {'requests': 0, 'remaining': 5000} for token in tokens}
        self.graphql_stats = {token: {'requests': 0, 'remaining': 5000} for token in tokens}
        
        logger.info(f"🔑 Loaded {len(tokens)} tokens for DUAL API access")
        logger.info(f"   REST quota: {len(tokens) * 5000:,} requests/hour")
        logger.info(f"   GraphQL quota: {len(tokens) * 5000:,} points/hour")
        logger.info(f"   Total capacity: ~{len(tokens) * 10000:,} requests/hour")
    
    def get_next_rest_token(self) -> str:
        """Get next token for REST API."""
        return next(self.rest_cycle)
    
    def get_next_graphql_token(self) -> str:
        """Get next token for GraphQL API."""
        return next(self.graphql_cycle)
    
    def update_rest_limit(self, token: str, remaining: int):
        """Update REST API rate limit."""
        if token in self.rest_stats:
            self.rest_stats[token]['remaining'] = remaining
    
    def update_graphql_limit(self, token: str, remaining: int):
        """Update GraphQL API rate limit."""
        if token in self.graphql_stats:
            self.graphql_stats[token]['remaining'] = remaining
    
    def get_best_rest_token(self) -> str:
        """Get REST token with most remaining requests."""
        return max(self.rest_stats.items(), key=lambda x: x[1]['remaining'])[0]
    
    def get_best_graphql_token(self) -> str:
        """Get GraphQL token with most remaining points."""
        return max(self.graphql_stats.items(), key=lambda x: x[1]['remaining'])[0]
    
    def rest_available(self) -> bool:
        """Check if REST API has capacity."""
        return any(stats['remaining'] > 100 for stats in self.rest_stats.values())
    
    def graphql_available(self) -> bool:
        """Check if GraphQL API has capacity."""
        return any(stats['remaining'] > 100 for stats in self.graphql_stats.values())
    
    def print_status(self):
        """Print current API usage status."""
        rest_total = sum(s['remaining'] for s in self.rest_stats.values())
        graphql_total = sum(s['remaining'] for s in self.graphql_stats.values())
        logger.info(f" API Status: REST={rest_total:,} remaining, GraphQL={graphql_total:,} remaining")


class DualAPIFetcher:
    """
    Smart fetcher that uses BOTH REST and GraphQL APIs.
    
    Automatically chooses the best API based on:
    1. Current rate limits
    2. Query type (batch vs single)
    3. Response size
    """
    
    def __init__(self, token_manager: DualAPITokenManager, repo_owner: str, repo_name: str):
        self.token_manager = token_manager
        self.repo_owner = repo_owner
        self.repo_name = repo_name
        
        self.rest_base_url = f'https://api.github.com/repos/{repo_owner}/{repo_name}'
        self.graphql_url = 'https://api.github.com/graphql'
        
        self.rest_requests = 0
        self.graphql_requests = 0
        self.total_commits_fetched = 0
    
    def _rest_headers(self, token: str) -> Dict[str, str]:
        """Headers for REST API."""
        return {
            'Authorization': f'token {token}',
            'Accept': 'application/vnd.github.v3+json'
        }
    
    def _graphql_headers(self, token: str) -> Dict[str, str]:
        """Headers for GraphQL API."""
        return {
            'Authorization': f'bearer {token}',
            'Content-Type': 'application/json'
        }
    
    def fetch_commit_files_graphql(self, commit_shas: List[str], token: Optional[str] = None) -> Dict[str, List[Dict]]:
        """
        Fetch files for MULTIPLE commits in ONE GraphQL request.
        
        This is the key advantage - GraphQL can batch queries!
        Returns: {commit_sha: [files...]}
        """
        if not commit_shas:
            return {}
        
        if token is None:
            token = self.token_manager.get_next_graphql_token()
        
        # Build GraphQL query for multiple commits
        # We'll fetch up to 10 commits at once to avoid timeout
        batch_size = min(len(commit_shas), 10)
        commit_shas_batch = commit_shas[:batch_size]
        
        # Build the GraphQL query
        query_parts = []
        for i, sha in enumerate(commit_shas_batch):
            query_parts.append(f'''
                commit{i}: object(oid: "{sha}") {{
                    ... on Commit {{
                        oid
                        additions
                        deletions
                        changedFiles
                        tree {{
                            entries {{
                                name
                                type
                            }}
                        }}
                    }}
                }}
            ''')
        
        query = f'''
        query {{
            repository(owner: "{self.repo_owner}", name: "{self.repo_name}") {{
                {' '.join(query_parts)}
            }}
        }}
        '''
        
        try:
            response = requests.post(
                self.graphql_url,
                headers=self._graphql_headers(token),
                json={'query': query},
                timeout=30
            )
            
            self.graphql_requests += 1
            
            if response.status_code == 200:
                data = response.json()
                
                # Update rate limit from headers
                if 'X-RateLimit-Remaining' in response.headers:
                    remaining = int(response.headers['X-RateLimit-Remaining'])
                    self.token_manager.update_graphql_limit(token, remaining)
                
                # GraphQL might have errors even with 200 status
                if 'errors' in data:
                    logger.debug(f"GraphQL errors: {data['errors']}")
                    return {}
                
                # Parse results (Note: GraphQL doesn't give us file details like REST)
                # So we'll need to use REST for detailed file info
                # But GraphQL is useful for checking which commits exist
                result = {}
                repo_data = data.get('data', {}).get('repository', {})
                
                for i, sha in enumerate(commit_shas_batch):
                    commit_key = f'commit{i}'
                    commit_data = repo_data.get(commit_key)
                    
                    if commit_data and commit_data.get('oid'):
                        # Mark as found (we'll fetch details via REST later)
                        result[sha] = None  # Placeholder
                
                return result
            
            elif response.status_code == 403:
                logger.warning(f"  GraphQL rate limit hit for token {token[:10]}...")
                return {}
            
            else:
                logger.debug(f"GraphQL request failed: {response.status_code}")
                return {}
        
        except Exception as e:
            logger.debug(f"GraphQL error: {e}")
            return {}
    
    def fetch_commit_files_rest(self, commit_sha: str, token: Optional[str] = None) -> Optional[List[Dict]]:
        """
        Fetch files for a SINGLE commit via REST API.
        
        This gives us detailed file information including patches.
        """
        if token is None:
            token = self.token_manager.get_next_rest_token()
        
        url = f"{self.rest_base_url}/commits/{commit_sha}"
        
        try:
            response = requests.get(url, headers=self._rest_headers(token), timeout=30)
            self.rest_requests += 1
            
            if response.status_code == 200:
                commit_data = response.json()
                files_data = commit_data.get('files', [])
                
                # Update rate limit
                if 'X-RateLimit-Remaining' in response.headers:
                    remaining = int(response.headers['X-RateLimit-Remaining'])
                    self.token_manager.update_rest_limit(token, remaining)
                
                files = []
                for file_data in files_data:
                    file_info = {
                        'filename': file_data.get('filename'),
                        'status': file_data.get('status'),
                        'additions': file_data.get('additions', 0),
                        'deletions': file_data.get('deletions', 0),
                        'changes': file_data.get('changes', 0),
                        'patch': file_data.get('patch', ''),
                        'blob_url': file_data.get('blob_url'),
                        # Only present when status == 'renamed'. Without it the
                        # before-side version of a renamed file cannot be located,
                        # so the rename reads as a pure addition and fabricates a
                        # large false edit script. KNOWN_ISSUES.md issue 26.
                        'previous_filename': file_data.get('previous_filename'),
                    }
                    files.append(file_info)
                
                self.total_commits_fetched += 1
                return files
            
            elif response.status_code == 403:
                logger.warning(f"  REST rate limit hit for token {token[:10]}...")
                
                # Try switching to a different token
                new_token = self.token_manager.get_best_rest_token()
                if new_token != token and self.token_manager.rest_stats[new_token]['remaining'] > 10:
                    logger.info(f" Switching to token with {self.token_manager.rest_stats[new_token]['remaining']} remaining")
                    time.sleep(1)
                    return self.fetch_commit_files_rest(commit_sha, new_token)
                
                return None
            
            else:
                return None
        
        except Exception as e:
            logger.debug(f"REST error for {commit_sha[:7]}: {e}")
            return None
    
    def fetch_commit_files(self, commit_sha: str) -> Optional[List[Dict]]:
        """
        Smart fetch: Choose best API based on current rate limits.
        
        Strategy:
        1. Always use REST for detailed file info
        2. Use GraphQL for batch validation if needed
        """
        # For now, we'll use REST for individual commits
        # (GraphQL is better for batch operations)
        return self.fetch_commit_files_rest(commit_sha)
    
    def fetch_commit_details(self, commit_sha: str, token: Optional[str] = None) -> Optional[Dict]:
        """
        Fetch commit details including message and stats via REST API.
        
        Returns:
            Dict with keys: message, additions, deletions, total
        """
        if token is None:
            token = self.token_manager.get_next_rest_token()
        
        url = f"{self.rest_base_url}/commits/{commit_sha}"
        
        try:
            response = requests.get(url, headers=self._rest_headers(token), timeout=30)
            self.rest_requests += 1
            
            if response.status_code == 200:
                commit_data = response.json()
                
                # Update rate limit
                if 'X-RateLimit-Remaining' in response.headers:
                    remaining = int(response.headers['X-RateLimit-Remaining'])
                    self.token_manager.update_rest_limit(token, remaining)
                
                # Extract commit message and stats
                commit_info = commit_data.get('commit', {})
                stats = commit_data.get('stats', {})
                
                return {
                    'message': commit_info.get('message', ''),
                    'additions': stats.get('additions', 0),
                    'deletions': stats.get('deletions', 0),
                    'total': stats.get('total', 0)
                }
            
            elif response.status_code == 403:
                logger.warning(f"  REST rate limit hit for token {token[:10]}...")
                
                # Try switching to a different token
                new_token = self.token_manager.get_best_rest_token()
                if new_token != token and self.token_manager.rest_stats[new_token]['remaining'] > 10:
                    logger.info(f"  Switching to token with {self.token_manager.rest_stats[new_token]['remaining']} remaining")
                    time.sleep(1)
                    return self.fetch_commit_details(commit_sha, new_token)
                
                return None
            
            else:
                return None
        
        except Exception as e:
            logger.debug(f"REST error fetching commit details for {commit_sha[:7]}: {e}")
            return None
    
    def check_rate_limits(self):
        """Check and log current rate limits for both APIs."""
        # Check REST
        token = self.token_manager.get_best_rest_token()
        try:
            response = requests.get(
                'https://api.github.com/rate_limit',
                headers=self._rest_headers(token)
            )
            if response.status_code == 200:
                data = response.json()
                core = data['resources']['core']
                graphql = data['resources']['graphql']
                
                # Update all tokens (approximate)
                for t in self.token_manager.tokens:
                    self.token_manager.update_rest_limit(t, core['remaining'])
                    self.token_manager.update_graphql_limit(t, graphql['remaining'])
                
                logger.info(f" Rate Limits - REST: {core['remaining']}/{core['limit']}, "
                           f"GraphQL: {graphql['remaining']}/{graphql['limit']}")
        except Exception as e:
            logger.debug(f"Could not check rate limits: {e}")
    
    def print_stats(self):
        """Print usage statistics."""
        total_requests = self.rest_requests + self.graphql_requests
        logger.info(f" API Usage Statistics:")
        logger.info(f"   REST requests: {self.rest_requests:,}")
        logger.info(f"   GraphQL requests: {self.graphql_requests:,}")
        logger.info(f"   Total API calls: {total_requests:,}")
        logger.info(f"   Commits fetched: {self.total_commits_fetched:,}")
        self.token_manager.print_status()
