"""
File Content Fetcher
Fetches file content from GitHub blob URLs for import analysis
Supports multiple GitHub tokens for rate limit management
"""

import requests
import logging
from typing import Dict, Optional, List
import time
import os

logger = logging.getLogger(__name__)


class FileContentFetcher:
    """
    Fetches file content from GitHub blob URLs with token rotation support
    """
    
    def __init__(self, github_tokens: Optional[List[str]] = None):
        """
        Initialize the file content fetcher with token rotation
        
        Args:
            github_tokens: Optional list of GitHub personal access tokens for higher rate limits
                          If None, will try to load from environment variables:
                          GITHUB_TOKEN, GITHUB_TOKEN_1, GITHUB_TOKEN_2, etc.
        """
        # Load tokens from environment if not provided
        if github_tokens is None:
            github_tokens = self._load_tokens_from_env()
        
        self.github_tokens = github_tokens if github_tokens else []
        self.current_token_idx = 0
        
        # Create session
        self.session = requests.Session()
        self._update_session_token()
        
        # Rate limiting
        self.last_request_time = 0
        self.min_request_interval = 0.05 if self.github_tokens else 0.1  # Faster with tokens
        
        if self.github_tokens:
            logger.info(f"FileContentFetcher initialized with {len(self.github_tokens)} GitHub tokens")
        else:
            logger.warning("FileContentFetcher initialized without GitHub tokens (rate limits may apply)")
    
    def _load_tokens_from_env(self) -> List[str]:
        """
        Load GitHub tokens from environment variables
        First attempts to load from .env file, then checks environment variables:
        GITHUB_TOKEN, GITHUB_TOKEN_1, GITHUB_TOKEN_2, ..., GITHUB_TOKEN_10
        
        Returns:
            List of GitHub tokens
        """
        # Try to import and load dotenv, but don't fail if not available
        try:
            from dotenv import load_dotenv
            load_dotenv()
            logger.debug("✅ Loaded environment from .env file")
        except (ImportError, AttributeError) as e:
            # dotenv not available or load_dotenv not found
            # Try manual .env file loading as fallback
            logger.debug(f"⚠️  Could not load .env file with dotenv: {e}")
            
            env_file = os.path.join(os.path.dirname(__file__), '.env')
            if os.path.exists(env_file):
                logger.debug(f"📄 Manually loading {env_file}...")
                with open(env_file, 'r') as f:
                    for line in f:
                        line = line.strip()
                        if line and not line.startswith('#') and '=' in line:
                            key, value = line.split('=', 1)
                            # Remove quotes if present
                            value = value.strip().strip('"').strip("'")
                            os.environ[key.strip()] = value
                logger.debug("✅ Manually loaded environment from .env file")
            else:
                logger.debug(f"⚠️  No .env file found at {env_file}")
                logger.debug("⚠️  Using environment variables from system")
        
        tokens = []
        
        # Check GITHUB_TOKEN
        token = os.getenv('GITHUB_TOKEN')
        if token:
            tokens.append(token)
        
        # Check GITHUB_TOKEN_1, GITHUB_TOKEN_2, etc.
        for i in range(1, 11):  # Check up to GITHUB_TOKEN_10
            token = os.getenv(f'GITHUB_TOKEN_{i}')
            if token:
                tokens.append(token)
        
        return tokens
    
    def _update_session_token(self):
        """Update session with current token"""
        if self.github_tokens:
            token = self.github_tokens[self.current_token_idx]
            self.session.headers.update({'Authorization': f'token {token}'})
    
    def _rotate_token(self):
        """Rotate to next token (round-robin)"""
        if len(self.github_tokens) > 1:
            self.current_token_idx = (self.current_token_idx + 1) % len(self.github_tokens)
            self._update_session_token()
            logger.info(f"Rotated to GitHub token #{self.current_token_idx + 1}/{len(self.github_tokens)}")
    
    def convert_blob_url_to_raw_url(self, blob_url: str) -> str:
        """
        Convert GitHub blob URL to raw content URL
        
        Example:
        https://github.com/apache/kafka/blob/COMMIT_SHA/path/to/file.java
        -> https://raw.githubusercontent.com/apache/kafka/COMMIT_SHA/path/to/file.java
        
        Args:
            blob_url: GitHub blob URL
            
        Returns:
            Raw content URL
        """
        # Replace github.com with raw.githubusercontent.com and remove /blob/
        raw_url = blob_url.replace('github.com', 'raw.githubusercontent.com')
        raw_url = raw_url.replace('/blob/', '/')
        return raw_url
    
    def fetch_file_content(self, blob_url: str, max_retries: int = 3) -> Optional[str]:
        """
        Fetch file content from GitHub blob URL
        
        Args:
            blob_url: GitHub blob URL
            max_retries: Maximum number of retry attempts
            
        Returns:
            File content as string, or None if fetch failed
        """
        # Rate limiting
        elapsed = time.time() - self.last_request_time
        if elapsed < self.min_request_interval:
            time.sleep(self.min_request_interval - elapsed)
        
        raw_url = self.convert_blob_url_to_raw_url(blob_url)
        
        for attempt in range(max_retries):
            try:
                self.last_request_time = time.time()
                response = self.session.get(raw_url, timeout=10)
                
                if response.status_code == 200:
                    return response.text
                elif response.status_code == 404:
                    logger.warning(f"File not found: {blob_url}")
                    return None
                elif response.status_code == 403:
                    logger.warning(f"Rate limited or forbidden (token #{self.current_token_idx + 1}): {blob_url}")
                    # Rotate to next token if available
                    if len(self.github_tokens) > 1:
                        self._rotate_token()
                    # Wait longer before retry
                    time.sleep(2 ** attempt)
                else:
                    logger.warning(f"HTTP {response.status_code} for {blob_url}")
                    
            except requests.exceptions.RequestException as e:
                logger.warning(f"Request failed (attempt {attempt + 1}/{max_retries}): {e}")
                if attempt < max_retries - 1:
                    time.sleep(1)
        
        return None
    
    def fetch_multiple_files(self, blob_urls: Dict[int, str], 
                            batch_size: int = 50) -> Dict[int, str]:
        """
        Fetch content for multiple files with automatic token rotation
        
        Args:
            blob_urls: Dictionary mapping file index to blob URL
            batch_size: Number of files to fetch before logging progress and rotating token
            
        Returns:
            Dictionary mapping file index to file content
        """
        file_contents = {}
        total = len(blob_urls)
        
        for i, (file_idx, blob_url) in enumerate(blob_urls.items(), 1):
            content = self.fetch_file_content(blob_url)
            if content:
                file_contents[file_idx] = content
            
            # Rotate token periodically to distribute load
            if i % batch_size == 0:
                logger.info(f"Fetched {i}/{total} files ({len(file_contents)} successful)")
                if len(self.github_tokens) > 1:
                    self._rotate_token()
        
        logger.info(f"Fetched {len(file_contents)}/{total} files successfully")
        return file_contents
    
    def close(self):
        """Close the session"""
        self.session.close()
