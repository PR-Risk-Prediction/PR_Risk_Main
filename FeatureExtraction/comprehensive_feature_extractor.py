"""Comprehensive feature extractor for PR-level bug-prediction experiments.

Extracts a wide set of inference-time features (textual, temporal, author and
source-code metrics) for PRs using configured MongoDB collections and optional
GitHub API enrichment. This header has been shortened for readability; the
implementation and feature set are unchanged.
"""

import os
import logging
import time
import re
import random
from datetime import datetime, timezone
from typing import Dict, Any, List, Optional
import threading

import pymongo
import requests
from config.config_loader import get_feature_regex, get_feature_list, get_mongo_connection_string

# =============================================================================
# CONFIGURATION
# =============================================================================

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
logger = logging.getLogger(__name__)

# MongoDB configuration (YAML-first)
MONGO_URI = get_mongo_connection_string("mongodb://localhost:27017/")

# These will be set from command line arguments or environment variables
DB_NAME = None
REPO_OWNER = None
REPO_NAME = None
PROJECT_KEY = None

# Global collections dictionary (initialized in main())
COLLECTIONS = {}

# Collection names will be dynamically constructed
def get_collection_names():
    """Get collection names based on repo configuration"""
    return {
        'prs': f'PRs_{REPO_OWNER}_{REPO_NAME}',
        'buggy_prs': f'Buggy_PRs_{REPO_OWNER}_{REPO_NAME}',
        'non_buggy_prs': f'NonBuggy_PRs_{REPO_OWNER}_{REPO_NAME}',
        'issues': f'Issues_{PROJECT_KEY}',
        'features': f'Features_{REPO_OWNER}_{REPO_NAME}'
    }


def extract_issue_keys_from_text(text: str, project_key: Optional[str] = None) -> List[str]:
    """Extract referenced issue keys from free text.

    Returns a list of normalized issue keys (e.g., 'KAFKA-1234').

    Matching strategy (priority order):
    1. Direct project-key matches (PROJECT-1234) if project_key supplied
    2. Fixes-like / closes-like references with numeric IDs ("fixes #1234")
    3. PR/GH style references ("PR #1234", "GH-1234")
    4. Contextual keywords near numbers ("issue 1234", "bug #1234")

    Numeric-only matches are conservatively mapped to project_key if provided.
    Guards avoid matching version numbers and hex SHAs.
    """
    if not text:
        return []

    text = str(text)
    found = []
    seen = set()

    # Guards - prefer feature_extractor.linked_issue config, fall back to defaults
    version_pattern = get_feature_regex('version_regex', r"\b\d+\.\d+(?:\.\d+)?\b")
    hex_sha_pattern = get_feature_regex('hex_sha_regex', r"\b[0-9a-f]{7,40}\b")
    version_re = re.compile(version_pattern)
    hex_sha_re = re.compile(hex_sha_pattern, re.IGNORECASE)

    # 1) Direct project-key matches (e.g., PROJECT-1234) - highest priority
    if project_key:
        pk_pattern_template = get_feature_regex('issue_key_regex', r"\b{PROJECT_KEY}-(\d{1,7})\b")
        try:
            pk_re = re.compile(pk_pattern_template.replace('{PROJECT_KEY}', re.escape(project_key)), re.IGNORECASE)
        except Exception:
            pk_re = re.compile(rf"\b{re.escape(project_key)}-(\d{{1,7}})\b", re.IGNORECASE)
        for m in pk_re.findall(text):
            key = f"{project_key.upper()}-{m}"
            if key not in seen:
                seen.add(key)
                found.append(key)

    # 2) Optional custom linked-issue pattern from YAML (next priority)
    # This allows projects to specify a single regex that captures either a
    # full issue key or a numeric id. Use named groups `issue` or `number` if
    # possible, otherwise the first capture is used.
    custom_pattern = get_feature_regex('linked_issue_key_pattern', None)
    if custom_pattern:
        try:
            pat_text = custom_pattern.replace('{PROJECT_KEY}', re.escape(project_key) if project_key else '{PROJECT_KEY}')
            custom_re = re.compile(pat_text, re.IGNORECASE)
        except Exception:
            custom_re = None

        if custom_re:
            for m in custom_re.finditer(text):
                captured = None
                try:
                    gd = m.groupdict()
                    if 'issue' in gd and gd['issue']:
                        captured = gd['issue']
                    elif 'number' in gd and gd['number']:
                        captured = gd['number']
                except Exception:
                    gd = {}

                if not captured:
                    groups = m.groups()
                    for g in groups:
                        if g:
                            captured = g
                            break

                if not captured:
                    captured = m.group(0)

                if not captured:
                    continue

                # If captured looks like a full issue key (e.g., HUDSON-1234 or KAFKA-1234),
                # accept it as-is. Otherwise, if it's numeric and a project_key is
                # provided, map the number to the project's issue key.
                # normalize whitespace to hyphens to support "HUDSON 1234" -> "HUDSON-1234"
                captured_norm = re.sub(r"\s+", "-", captured)
                if re.match(r"^[A-Za-z]+-\d+$", captured_norm, re.IGNORECASE):
                    key = captured_norm.upper()
                    if key not in seen:
                        seen.add(key)
                        found.append(key)
                else:
                    # If numeric, map to project_key if provided
                    num_m = re.search(r"(\d+)", captured)
                    if num_m and project_key:
                        key = f"{project_key.upper()}-{num_m.group(1)}"
                        if key not in seen:
                            seen.add(key)
                            found.append(key)

    # No further heuristics: only full-key matching and the optional
    # `linked_issue_key_pattern` are used. Return discovered keys.
    return found

# GitHub API configuration - Load from .env file
def load_github_tokens():
    """Load GitHub tokens from .env file"""
    tokens = []
    # .env lives at the project root, one level above this file's directory
    env_path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), '.env')

    # Try to load from .env file
    if os.path.exists(env_path):
        with open(env_path, 'r') as f:
            for line in f:
                line = line.strip()
                if line.startswith('GITHUB_TOKEN') and '=' in line:
                    token = line.split('=', 1)[1].strip()
                    if token:
                        tokens.append(token)

    # Fallback to environment variables (GITHUB_TOKEN, GITHUB_TOKEN_1, ...)
    if not tokens:
        for key, value in os.environ.items():
            if key.startswith('GITHUB_TOKEN') and value.strip():
                tokens.append(value.strip())

    return tokens

GITHUB_TOKENS = load_github_tokens()
CURRENT_TOKEN_INDEX = 0
GITHUB_TOKEN = GITHUB_TOKENS[0] if GITHUB_TOKENS else None

GITHUB_API = 'https://api.github.com'
GITHUB_GRAPHQL = 'https://api.github.com/graphql'

# Repository configuration
REPO_OWNER = 'apache'
REPO_NAME = 'kafka'

# API rate limiting
API_CALLS_MADE = 0
RATE_LIMIT_REMAINING = 5000 if GITHUB_TOKEN else 60
AUTHOR_CACHE = {}
PR_FILES_CACHE = {}

# Thread-safe locks for parallel processing
cache_lock = threading.Lock()
api_lock = threading.Lock()
db_lock = threading.Lock()

def rotate_token():
    """Rotate to next GitHub token"""
    global CURRENT_TOKEN_INDEX, GITHUB_TOKEN, HEADERS, GRAPHQL_HEADERS, RATE_LIMIT_REMAINING
    
    if len(GITHUB_TOKENS) <= 1:
        logger.warning("No additional tokens available for rotation")
        return False
    
    CURRENT_TOKEN_INDEX = (CURRENT_TOKEN_INDEX + 1) % len(GITHUB_TOKENS)
    GITHUB_TOKEN = GITHUB_TOKENS[CURRENT_TOKEN_INDEX]
    
    # Update headers
    HEADERS = {
        'Authorization': f'token {GITHUB_TOKEN}',
        'Accept': 'application/vnd.github.v3+json'
    }
    GRAPHQL_HEADERS = {
        'Authorization': f'bearer {GITHUB_TOKEN}',
        'Content-Type': 'application/json'
    }
    
    # Reset rate limit
    RATE_LIMIT_REMAINING = 5000
    
    logger.info(f" Rotated to token #{CURRENT_TOKEN_INDEX + 1} (total: {len(GITHUB_TOKENS)})")
    return True

# =============================================================================
# LOGGING SETUP
# =============================================================================

logger = logging.getLogger(__name__)

# Verify GitHub tokens and set up headers (do not log token material)
if GITHUB_TOKENS:
    logger.info("Loaded %d GitHub token(s)", len(GITHUB_TOKENS))
    logger.info("Rate limit per token: %d requests/hour", RATE_LIMIT_REMAINING)
    logger.info("Token rotation: %s", 'Enabled' if len(GITHUB_TOKENS) > 1 else 'Disabled (only 1 token)')

    HEADERS = {
        'Authorization': f'token {GITHUB_TOKEN}',
        'Accept': 'application/vnd.github.v3+json'
    }
    GRAPHQL_HEADERS = {
        'Authorization': f'bearer {GITHUB_TOKEN}',
        'Content-Type': 'application/json'
    }
else:
    logger.warning("No GitHub token found - using public API (60 req/hour). Add GITHUB_TOKEN to .env for higher limits")
    HEADERS = {'Accept': 'application/vnd.github.v3+json'}
    GRAPHQL_HEADERS = {'Content-Type': 'application/json'}

# =============================================================================
# TEXT ANALYSIS UTILITIES
# =============================================================================

def calculate_coleman_liau_index(text: str) -> float:
    """
    Calculate Coleman-Liau Index for text readability
    CLI = 0.0588 * L - 0.296 * S - 15.8
    where L = avg characters per 100 words, S = avg sentences per 100 words
    
    Note: Traditional CLI is clamped to 1-12 for grade levels, but technical
    text (PR descriptions, code, documentation) naturally scores much higher
    due to technical terms and jargon. We return the raw value for better
    discrimination between PRs.
    """
    if not text or not isinstance(text, str):
        return 0.0
    
    words = len(text.split())
    if words == 0:
        return 0.0
    
    chars = len(text.replace(' ', ''))
    sentences = len(re.findall(r'[.!?]+', text))
    if sentences == 0:
        sentences = 1
    
    L = (chars / words) * 100
    S = (sentences / words) * 100
    
    cli = 0.0588 * L - 0.296 * S - 15.8
    # Return raw value - technical text naturally scores > 12
    return round(cli, 2)


def calculate_text_complexity(text: str) -> Dict[str, Any]:
    """Calculate comprehensive text complexity metrics"""
    if not text or not isinstance(text, str):
        return {
            'word_count': 0,
            'sentence_count': 0,
            'unique_words': 0,
            'avg_word_length': 0.0,
            'capital_letter_ratio': 0.0
        }
    
    words = text.split()
    word_count = len(words)
    unique_words = len(set(word.lower().strip('.,!?;:"()[]{}') for word in words))
    avg_word_length = sum(len(word) for word in words) / max(word_count, 1)
    
    sentence_count = len(re.findall(r'[.!?]+', text))
    if sentence_count == 0 and word_count > 0:
        sentence_count = 1
    
    # Capital letter ratio (indicates technical terms, acronyms)
    capital_count = sum(1 for c in text if c.isupper())
    capital_ratio = capital_count / max(len(text), 1)
    
    return {
        'word_count': word_count,
        'sentence_count': sentence_count,
        'unique_words': unique_words,
        'avg_word_length': round(avg_word_length, 2),
        'capital_letter_ratio': round(capital_ratio, 3)
    }


def extract_technical_keywords(text: str) -> Dict[str, Any]:
    """Extract technical patterns and keywords from text"""
    if not text or not isinstance(text, str):
        return {
            'has_stack_trace': False,
            'has_code_blocks': False,
            'has_urls': False,
            'has_version_numbers': False,
            'technical_keyword_count': 0,
            'has_exception_keywords': False,
            'has_log_keywords': False
        }
    
    text_lower = text.lower()
    
    # Technical patterns
    has_stack_trace = bool(re.search(
        r'(stacktrace|exception|error|\.java:\d+|\.py:\d+|at\s+\w+\.\w+)', 
        text_lower
    ))
    has_code_blocks = bool(re.search(r'```|{code}|<code>|`\w+`', text))
    has_urls = bool(re.search(r'https?://', text_lower))
    has_version_numbers = bool(re.search(r'\d+\.\d+\.\d+|\bv\d+\.\d+', text_lower))
    has_exception_keywords = bool(re.search(
        r'\b(exception|throw|catch|error|fail)\b', 
        text_lower
    ))
    has_log_keywords = bool(re.search(
        r'\b(log|logger|logging|debug|trace|warn|info)\b', 
        text_lower
    ))
    
    # Technical keywords
    tech_keywords = [
        'api', 'database', 'sql', 'query', 'connection', 'timeout', 'performance',
        'memory', 'cpu', 'thread', 'lock', 'synchronization', 'race condition',
        'deadlock', 'cache', 'index', 'optimization', 'algorithm', 'data structure',
        'serialization', 'json', 'xml', 'http', 'rest', 'authentication',
        'authorization', 'security', 'encryption', 'ssl', 'tls', 'kafka',
        'broker', 'consumer', 'producer', 'partition', 'replication'
    ]
    
    technical_keyword_count = sum(1 for keyword in tech_keywords if keyword in text_lower)
    
    return {
        'has_stack_trace': has_stack_trace,
        'has_code_blocks': has_code_blocks,
        'has_urls': has_urls,
        'has_version_numbers': has_version_numbers,
        'technical_keyword_count': technical_keyword_count,
        'has_exception_keywords': has_exception_keywords,
        'has_log_keywords': has_log_keywords
    }


def analyze_issue_complexity(text: str) -> Dict[str, Any]:
    """Analyze issue complexity and severity indicators"""
    if not text:
        return {
            'has_error_keywords': False,
            'has_performance_keywords': False,
            'has_security_keywords': False,
            'has_data_loss_keywords': False,
            'severity_score': 0.0
        }
    
    text_lower = text.lower()
    
    # Keyword categories
    error_keywords = ['error', 'exception', 'fail', 'crash', 'bug', 'broken', 'wrong', 'incorrect']
    performance_keywords = ['slow', 'performance', 'speed', 'optimization', 'memory', 'cpu', 'timeout', 'latency']
    security_keywords = ['security', 'vulnerability', 'exploit', 'authentication', 'authorization', 'injection', 'xss']
    data_loss_keywords = ['data loss', 'corruption', 'lost data', 'missing data', 'data inconsistency']
    
    has_error_keywords = any(keyword in text_lower for keyword in error_keywords)
    has_performance_keywords = any(keyword in text_lower for keyword in performance_keywords)
    has_security_keywords = any(keyword in text_lower for keyword in security_keywords)
    has_data_loss_keywords = any(keyword in text_lower for keyword in data_loss_keywords)
    
    # Calculate severity score
    severity_score = 0.0
    if has_error_keywords:
        severity_score += 0.3
    if has_performance_keywords:
        severity_score += 0.2
    if has_security_keywords:
        severity_score += 0.5
    if has_data_loss_keywords:
        severity_score += 0.4
    
    severity_score = min(1.0, severity_score)
    
    return {
        'has_error_keywords': has_error_keywords,
        'has_performance_keywords': has_performance_keywords,
        'has_security_keywords': has_security_keywords,
        'has_data_loss_keywords': has_data_loss_keywords,
        'severity_score': round(severity_score, 2)
    }

# =============================================================================
# GITHUB API UTILITIES
# =============================================================================

def make_github_request(url: str, retries: int = 5) -> Optional[Dict]:
    """Make GitHub REST API request with retry logic and token rotation (thread-safe)"""
    global API_CALLS_MADE, RATE_LIMIT_REMAINING
    
    for attempt in range(retries):
        try:
            if attempt > 0:
                delay = min(2 ** attempt, 16) + random.uniform(0, 1)
                logger.debug(f"Retry {attempt + 1}/{retries} after {delay:.1f}s")
                time.sleep(delay)
            
            with api_lock:
                response = requests.get(url, headers=HEADERS, timeout=20)
                API_CALLS_MADE += 1
                RATE_LIMIT_REMAINING = int(response.headers.get('X-RateLimit-Remaining', RATE_LIMIT_REMAINING - 1))
            
            if response.status_code == 200:
                time.sleep(0.1)  # Be respectful (reduced for parallel)
                return response.json()
            elif response.status_code == 403:
                # Rate limited - try rotating token
                with api_lock:
                    logger.warning(f"Rate limited. Remaining: {RATE_LIMIT_REMAINING}")
                    if rotate_token():
                        logger.info("Retrying with new token...")
                        continue
                    else:
                        # No tokens to rotate, wait
                        logger.warning("Waiting 60s for rate limit reset...")
                        time.sleep(60)
                        continue
            elif response.status_code == 404:
                return None
            else:
                logger.warning(f"Request failed: {response.status_code}")
                if attempt < retries - 1:
                    continue
                return None
                
        except Exception as e:
            logger.error(f"Request error (attempt {attempt + 1}): {e}")
            if attempt < retries - 1:
                continue
            return None
    
    return None


def fetch_github_user(username: str, reference_date: Optional[datetime] = None) -> Dict[str, Any]:
    """Fetch comprehensive GitHub user data
    
    Args:
        username: GitHub username
        reference_date: Date to calculate account age from (e.g., PR creation date).
                       If None, uses current date. IMPORTANT: Pass PR creation date
                       to avoid data leakage in ML models.
    """
    global AUTHOR_CACHE
    
    # Thread-safe cache check (cache key includes reference date to avoid stale data)
    cache_key = f"{username}_{reference_date.isoformat() if reference_date else 'current'}"
    with cache_lock:
        if cache_key in AUTHOR_CACHE:
            return AUTHOR_CACHE[cache_key]
    
    default_data = {
        'author_total_repos': 0,
        'author_total_gists': 0,
        'author_followers': 0,
        'author_following': 0,
        'author_created_at': None,
        'author_company': '',
        'author_location': '',
        'author_bio': '',
        'author_public_repos': 0,
        'author_account_age_days': 0
    }
    
    if not username:
        return default_data
    
    url = f"{GITHUB_API}/users/{username}"
    user_data = make_github_request(url)
    
    if not user_data:
        with cache_lock:
            AUTHOR_CACHE[cache_key] = default_data
        return default_data
    
    # Calculate account age from reference date (PR creation date) to avoid data leakage
    account_age_days = 0
    if user_data.get('created_at'):
        try:
            created_date = datetime.fromisoformat(user_data['created_at'].replace('Z', '+00:00'))
            # Use reference_date if provided (PR creation date), otherwise use current date
            ref_date = reference_date if reference_date else datetime.now(timezone.utc)
            account_age_days = (ref_date - created_date).days
        except Exception:
            # If parsing fails, leave account_age_days as 0
            pass
    
    github_data = {
        'author_total_repos': user_data.get('public_repos', 0),
        'author_total_gists': user_data.get('public_gists', 0),
        'author_followers': user_data.get('followers', 0),
        'author_following': user_data.get('following', 0),
        'author_created_at': user_data.get('created_at'),
        'author_company': user_data.get('company', '') or '',
        'author_location': user_data.get('location', '') or '',
        'author_bio': user_data.get('bio', '') or '',
        'author_public_repos': user_data.get('public_repos', 0),
        'author_account_age_days': account_age_days
    }
    
    with cache_lock:
        AUTHOR_CACHE[cache_key] = github_data
    logger.debug("Fetched user %s: %d repos, %d followers, account age %d days (as of %s)", 
                 username, github_data['author_total_repos'], github_data['author_followers'],
                 account_age_days, (reference_date or datetime.now(timezone.utc)).date())
    
    return github_data


def fetch_pr_diff(pr_number: int) -> Optional[str]:
    """Fetch the raw diff/patch content for a PR from GitHub API.
    
    This is useful for:
    - Word2Vec / Code embeddings
    - Deep learning models that need raw code changes
    - Code change pattern analysis
    
    Returns the raw unified diff string, or None if unavailable.
    """
    global API_CALLS_MADE, RATE_LIMIT_REMAINING
    
    diff_url = f"{GITHUB_API}/repos/{REPO_OWNER}/{REPO_NAME}/pulls/{pr_number}"
    
    # Use Accept header to get diff format
    diff_headers = HEADERS.copy()
    diff_headers['Accept'] = 'application/vnd.github.v3.diff'
    
    try:
        with api_lock:
            response = requests.get(diff_url, headers=diff_headers, timeout=30)
            API_CALLS_MADE += 1
            RATE_LIMIT_REMAINING = int(response.headers.get('X-RateLimit-Remaining', RATE_LIMIT_REMAINING - 1))
        
        if response.status_code == 200:
            diff_content = response.text
            # Truncate if too large (>500KB) to avoid MongoDB document size issues
            max_size = 500 * 1024  # 500KB
            if len(diff_content) > max_size:
                logger.warning(f"PR #{pr_number}: Diff too large ({len(diff_content)//1024}KB), truncating to {max_size//1024}KB")
                diff_content = diff_content[:max_size] + "\n... [TRUNCATED - diff too large]"
            
            logger.debug(f"PR #{pr_number}: Fetched diff ({len(diff_content)} chars)")
            return diff_content
        elif response.status_code == 403:
            logger.warning(f"PR #{pr_number}: Rate limited fetching diff")
            if rotate_token():
                # Retry once with new token
                diff_headers['Authorization'] = f'token {GITHUB_TOKEN}'
                response = requests.get(diff_url, headers=diff_headers, timeout=30)
                if response.status_code == 200:
                    return response.text[:500*1024]
            return None
        elif response.status_code == 404:
            logger.warning(f"PR #{pr_number}: Diff not found (PR may be too old or deleted)")
            return None
        else:
            logger.warning(f"PR #{pr_number}: Failed to fetch diff (status {response.status_code})")
            return None
            
    except Exception as e:
        logger.error(f"PR #{pr_number}: Error fetching diff: {e}")
        return None


def clean_diff_for_embedding(raw_diff: str, max_chars: int = 10000) -> str:
    """
    Clean raw diff for CodeBERT/embedding models.
    
    Extracts only actual code changes (+/- lines), removes metadata/headers,
    and truncates to fit within typical model token limits (~512 tokens).
    
    Args:
        raw_diff: Raw unified diff string
        max_chars: Maximum characters (default 10000 ≈ 2500 tokens)
    
    Returns:
        Cleaned diff containing only actual code changes
    """
    if not raw_diff:
        return ''
    
    lines = raw_diff.split('\n')
    cleaned_lines = []
    
    for line in lines:
        # Keep only actual code change lines (+ and -)
        if line.startswith('+') or line.startswith('-'):
            # Skip file path headers (+++ and ---)
            if line.startswith('+++') or line.startswith('---'):
                continue
            # Skip "no newline" markers
            if line.startswith('\\ No newline'):
                continue
            cleaned_lines.append(line)
    
    # Join and truncate
    result = '\n'.join(cleaned_lines)
    
    if len(result) > max_chars:
        # Try to truncate at a line boundary
        truncated = result[:max_chars]
        last_newline = truncated.rfind('\n')
        if last_newline > max_chars * 0.8:  # Only if we keep at least 80%
            truncated = truncated[:last_newline]
        result = truncated + '\n[TRUNCATED]'
    
    return result


def fetch_pr_info_from_github(pr_url: str) -> Optional[Dict[str, Any]]:
    """Fetch PR details from GitHub REST API"""
    if not pr_url or 'github.com' not in pr_url:
        return None
    
    # Parse PR URL to get API endpoint
    # Format: https://github.com/apache/kafka/pull/1573
    parts = pr_url.rstrip('/').split('/')
    if len(parts) < 7:
        return None
    
    owner = parts[-4]
    repo = parts[-3]
    pr_number = parts[-1]
    
    api_url = f"{GITHUB_API}/repos/{owner}/{repo}/pulls/{pr_number}"
    
    pr_data = make_github_request(api_url)
    if not pr_data:
        return None
    
    # Extract relevant fields
    return {
        'additions': pr_data.get('additions', 0),
        'deletions': pr_data.get('deletions', 0),
        'changed_files': pr_data.get('changed_files', 0),
        'commits': pr_data.get('commits', 0),
        'title': pr_data.get('title'),
        'body': pr_data.get('body'),
        'state': pr_data.get('state'),
        'merged_at': pr_data.get('merged_at'),
        'closed_at': pr_data.get('closed_at'),
        'created_at': pr_data.get('created_at')
    }


def fetch_pr_files_graphql(pr_number: int) -> Optional[List[Dict]]:
    """Fetch PR files using GraphQL API (more efficient, thread-safe)"""
    global API_CALLS_MADE, PR_FILES_CACHE
    
    # Thread-safe cache check
    with cache_lock:
        if pr_number in PR_FILES_CACHE:
            return PR_FILES_CACHE[pr_number]
    
    query = """
    query($owner: String!, $repo: String!, $number: Int!) {
      repository(owner: $owner, name: $repo) {
        pullRequest(number: $number) {
          files(first: 100) {
            nodes {
              path
              additions
              deletions
              changeType
            }
          }
        }
      }
    }
    """
    
    variables = {
        'owner': REPO_OWNER,
        'repo': REPO_NAME,
        'number': pr_number
    }
    
    try:
        response = requests.post(
            GITHUB_GRAPHQL,
            headers=GRAPHQL_HEADERS,
            json={'query': query, 'variables': variables},
            timeout=20
        )
        with api_lock:
            API_CALLS_MADE += 1
        
        if response.status_code == 200:
            data = response.json()
            if 'data' in data and data['data']['repository']['pullRequest']:
                files = data['data']['repository']['pullRequest']['files']['nodes']
                with cache_lock:
                    PR_FILES_CACHE[pr_number] = files
                logger.debug(f"Fetched {len(files)} files for PR #{pr_number}")
                return files
        
        return None
        
    except Exception as e:
        logger.error(f"GraphQL error for PR #{pr_number}: {e}")
        return None

# =============================================================================
# FEATURE EXTRACTION FUNCTIONS
# =============================================================================

def is_test_file(filename: str) -> bool:
    """Detect if a file is a test file.

    This function is more conservative than a plain substring check. It:
    - matches path components named `test`, `tests`, `spec`, `specs`, or `__tests__`;
    - matches common test filename patterns like `test_*.py`, `*_test.py`, `*.test.js`, `*.spec.ts`;
    - matches Java-style `*Test.java` classes and common test suite names;
    - avoids false positives on words that merely contain the token "test" (e.g., "contest", "manifest").
    
    Args:
        filename: repository path or filename (can be full path)

    Returns:
        True if file is likely a test file, False otherwise
    """
    import os
    import re

    if not filename:
        return False

    # Normalize separators and lower-case for path checks
    path = filename.replace('\\', '/').lower()

    # 1) Path-segment checks: /test/, /tests/, /spec/, /specs/, __tests__
    parts = [p for p in path.split('/') if p]
    for p in parts:
        if p in ('test', 'tests', 'spec', 'specs', '__tests__'):
            return True

    # 2) Basename patterns
    base = os.path.basename(path)

    # File extensions commonly used for tests
    exts = r'(?:py|js|ts|java|kt|scala)'

    # Case-insensitive patterns for typical test filename conventions
    ci_patterns = [
        rf'^test[_\-.].+\.{exts}$',    # test_foo.py, test-foo.js
        rf'^.+[_\-.]test\.{exts}$',    # foo_test.py, foo-test.js
        rf'^.+\.test\.{exts}$',        # foo.test.js
        rf'^.+\.spec\.{exts}$',        # foo.spec.ts
        rf'^(?:testcase|testsuite)\.{exts}$'
    ]

    for pat in ci_patterns:
        if re.match(pat, base, re.IGNORECASE):
            return True

    # Case-sensitive patterns: Java/Kotlin/Scala test classes typically end with 'Test'
    # We only apply this rule to JVM languages and keep it case-sensitive to avoid
    # lower-case false-positives like 'integrationtest.py'.
    cs_pattern = re.compile(r'^.+Test\.(?:java|kt|scala)$')
    if cs_pattern.match(base):
        return True

    return False


def extract_source_code_metrics(pr_doc: Dict, pr_number: int) -> Dict[str, Any]:
    """Extract comprehensive source code metrics from PR data"""
    metrics = {
        # Basic metrics from MongoDB
        'files_changed': 0,
        'num_commits': 0,
        'additions': 0,
        'deletions': 0,
        'total_churn': 0,
        
        # Test-related metrics
        'test_inclusion': False,
        'test_churn': 0,
        'src_churn': 0,
        'test_files_count': 0,
        'src_files_count': 0,
        'test_to_src_ratio': 0.0,
        
        # Code quality indicators
        'bug_fix': False,
        'has_merge_conflicts': False,
        'files_modified': 0,
        'files_added': 0,
        'files_deleted': 0,
        'files_renamed': 0,
        
        # Size categories
        'is_small_pr': False,  # < 100 LOC changed
        'is_medium_pr': False,  # 100-500 LOC
        'is_large_pr': False,  # > 500 LOC
        
        # Language distribution
        'has_java_files': False,
        'has_scala_files': False,
        'has_python_files': False,
        'has_config_files': False,
        'has_doc_files': False
    }
    
    # Extract commits count from MongoDB
    if 'commits' in pr_doc:
        commits = pr_doc['commits']
        if isinstance(commits, list):
            metrics['num_commits'] = len(commits)
        elif isinstance(commits, str):
            try:
                import ast
                commits_list = ast.literal_eval(commits)
                metrics['num_commits'] = len(commits_list)
            except Exception:
                metrics['num_commits'] = 0
    
    # Check if code metrics are in MongoDB (old data might have them)
    if 'additions' in pr_doc and 'deletions' in pr_doc:
        metrics['additions'] = pr_doc.get('additions', 0)
        metrics['deletions'] = pr_doc.get('deletions', 0)
        metrics['total_churn'] = metrics['additions'] + metrics['deletions']
        if 'changedFiles' in pr_doc:
            metrics['files_changed'] = pr_doc['changedFiles']
    else:
        # Need to fetch from GitHub API
        logger.debug(f"PR #{pr_number}: Fetching code metrics from GitHub API...")
        pr_url = pr_doc.get('url', f'https://github.com/{REPO_OWNER}/{REPO_NAME}/pull/{pr_number}')
        github_pr_data = fetch_pr_info_from_github(pr_url)
        
        if github_pr_data:
            metrics['additions'] = github_pr_data.get('additions', 0)
            metrics['deletions'] = github_pr_data.get('deletions', 0)
            metrics['files_changed'] = github_pr_data.get('changed_files', 0)
            metrics['total_churn'] = metrics['additions'] + metrics['deletions']
            logger.debug(f"PR #{pr_number}: Fetched +{metrics['additions']}/-{metrics['deletions']} lines, {metrics['files_changed']} files")
        else:
            logger.warning(f"PR #{pr_number}: Could not fetch code metrics from GitHub")
            # Use defaults (0)
    
    # Detect bug fix from title/body
    title = (pr_doc.get('title') or '').lower()
    body = (pr_doc.get('body') or '').lower()
    bug_keywords = ['fix', 'bug', 'error', 'issue', 'problem', 'crash', 'fail', 'broken']
    metrics['bug_fix'] = any(keyword in title or keyword in body for keyword in bug_keywords)
    
    # Size categorization
    total_churn = metrics['total_churn']
    if total_churn < 100:
        metrics['is_small_pr'] = True
    elif total_churn < 500:
        metrics['is_medium_pr'] = True
    else:
        metrics['is_large_pr'] = True
    
    # Try to get detailed file information from GitHub API
    try:
        files = fetch_pr_files_graphql(pr_number)
        if files:
            test_churn = 0
            src_churn = 0
            test_files = 0
            src_files = 0
            
            # file_types was unused; remove to satisfy linter
            
            for file_info in files:
                filename = file_info.get('path', '')
                additions = file_info.get('additions', 0)
                deletions = file_info.get('deletions', 0)
                change_type = file_info.get('changeType', 'MODIFIED')
                
                file_churn = additions + deletions
                
                # Count change types
                if change_type == 'ADDED':
                    metrics['files_added'] += 1
                elif change_type == 'DELETED':
                    metrics['files_deleted'] += 1
                elif change_type == 'RENAMED':
                    metrics['files_renamed'] += 1
                else:
                    metrics['files_modified'] += 1
                
                # Detect file types
                if filename.endswith('.java'):
                    metrics['has_java_files'] = True
                elif filename.endswith('.scala'):
                    metrics['has_scala_files'] = True
                elif filename.endswith('.py'):
                    metrics['has_python_files'] = True
                elif any(filename.endswith(ext) for ext in ['.md', '.txt', '.rst']):
                    metrics['has_doc_files'] = True
                elif any(filename.endswith(ext) for ext in ['.xml', '.properties', '.yml', '.yaml', '.json']):
                    metrics['has_config_files'] = True
                
                # Classify as test or source
                if is_test_file(filename):
                    metrics['test_inclusion'] = True
                    test_churn += file_churn
                    test_files += 1
                else:
                    src_churn += file_churn
                    src_files += 1
            
            metrics['test_churn'] = test_churn
            metrics['src_churn'] = src_churn
            metrics['test_files_count'] = test_files
            metrics['src_files_count'] = src_files
            
            # Calculate test to source ratio
            if src_churn > 0:
                metrics['test_to_src_ratio'] = round(test_churn / src_churn, 3)
            
            logger.debug(f"PR #{pr_number}: {len(files)} files, {test_files} test, {src_files} src")
    
    except Exception as e:
        logger.warning(f"Could not fetch file details for PR #{pr_number}: {e}")
        # Use fallback: assume all churn is source code
        metrics['src_churn'] = metrics['total_churn']
    
    return metrics


def extract_linked_issue_features(pr_doc: Dict, db) -> Dict[str, Any]:
    """Extract comprehensive features from linked issue"""
    features = {
        # Issue identification
        'has_linked_issue': False,
        'issue_key': '',
        
        # Basic issue metadata
        'linked_issue_type': '',
        'linked_issue_priority': '',
        'linked_issue_status': '',
        'linked_issue_resolution': '',
        'linked_issue_age_days': 0,
        'linked_issue_is_bug': False,
        'linked_issue_is_enhancement': False,
        'linked_issue_is_task': False,
        'linked_issue_is_improvement': False,
        
        # Issue textual features
        'linked_issue_title_length': 0,
        'linked_issue_description_length': 0,
        'linked_issue_title_word_count': 0,
        'linked_issue_description_word_count': 0,
        'linked_issue_title_unique_words': 0,
        'linked_issue_description_unique_words': 0,
        'linked_issue_title_avg_word_length': 0.0,
        'linked_issue_description_avg_word_length': 0.0,
        'linked_issue_readability_cli': 0.0,
        
        # Issue technical features
        'linked_issue_has_stack_trace': False,
        'linked_issue_has_code_blocks': False,
        'linked_issue_has_urls': False,
        'linked_issue_has_version_numbers': False,
        'linked_issue_technical_keyword_count': 0,
        'linked_issue_has_exception_keywords': False,
        'linked_issue_has_log_keywords': False,
        
        # Issue complexity
        'linked_issue_has_error_keywords': False,
        'linked_issue_has_performance_keywords': False,
        'linked_issue_has_security_keywords': False,
        'linked_issue_has_data_loss_keywords': False,
        'linked_issue_severity_score': 0.0,
        
        # Issue interaction metrics
        'linked_issue_comments_count': 0,
        'linked_issue_attachments_count': 0,
        'linked_issue_subtasks_count': 0,
        'linked_issue_components_count': 0,
        'linked_issue_has_assignee': False,
        'linked_issue_has_reporter': False,
        'linked_issue_total_interactions': 0
    }
    
    # Extract issue key from PR title or body
    title = pr_doc.get('title', '')
    body = pr_doc.get('body', '')
    combined_text = f"{title} {body}"
    
    # Extract referenced issue keys from title/body using improved helper
    issue_keys = extract_issue_keys_from_text(combined_text, project_key=PROJECT_KEY)
    if not issue_keys:
        return features

    # pick the first referenced issue (highest-confidence match)
    issue_key = issue_keys[0].upper()
    features['has_linked_issue'] = True
    features['issue_key'] = issue_key
    
    # Find issue in database
    issue_doc = db[COLLECTIONS['issues']].find_one({'issue_key': issue_key})
    if not issue_doc:
        logger.debug(f"Issue {issue_key} not found in database")
        return features
    
    # Extract issue metadata (with fallback to raw_data)
    features['linked_issue_type'] = issue_doc.get('issue_type', '')
    features['linked_issue_priority'] = issue_doc.get('priority', '')
    features['linked_issue_status'] = issue_doc.get('status', '')
    
    # Try to get resolution from raw_data if not in main document
    resolution = issue_doc.get('resolution', '')
    if not resolution and 'raw_data' in issue_doc:
        resolution = issue_doc['raw_data'].get('Resolution', '')
    features['linked_issue_resolution'] = resolution
    
    # Issue type classification
    issue_type = features['linked_issue_type'].lower()
    features['linked_issue_is_bug'] = 'bug' in issue_type
    features['linked_issue_is_enhancement'] = any(word in issue_type for word in ['enhancement', 'feature', 'new feature'])
    features['linked_issue_is_task'] = 'task' in issue_type
    features['linked_issue_is_improvement'] = 'improvement' in issue_type
    
    # Issue age - parse date from 'created' field (format: "19/Jul/11 21:32")
    created_at = issue_doc.get('created_at') or issue_doc.get('created')
    if created_at:
        try:
            if isinstance(created_at, str):
                # Try multiple date formats
                for date_format in ['%d/%b/%y %H:%M', '%Y-%m-%dT%H:%M:%S', '%Y-%m-%d %H:%M:%S']:
                    try:
                        created_date = datetime.strptime(created_at, date_format)
                        # Add timezone info
                        created_date = created_date.replace(tzinfo=timezone.utc)
                        features['linked_issue_age_days'] = (datetime.now(timezone.utc) - created_date).days
                        break
                    except ValueError:
                        continue
            else:
                created_date = created_at.replace(tzinfo=timezone.utc) if created_at.tzinfo is None else created_at
                features['linked_issue_age_days'] = (datetime.now(timezone.utc) - created_date).days
        except Exception as e:
            logger.debug(f"Error calculating issue age: {e}")
    
    # Extract text content
    issue_title = issue_doc.get('title', '') or issue_doc.get('summary', '') or ''
    issue_description = issue_doc.get('description', '') or ''
    
    features['linked_issue_title_length'] = len(issue_title)
    features['linked_issue_description_length'] = len(issue_description)
    
    # Text complexity analysis
    if issue_title:
        title_complexity = calculate_text_complexity(issue_title)
        features['linked_issue_title_word_count'] = title_complexity['word_count']
        features['linked_issue_title_unique_words'] = title_complexity['unique_words']
        features['linked_issue_title_avg_word_length'] = title_complexity['avg_word_length']
    
    if issue_description:
        desc_complexity = calculate_text_complexity(issue_description)
        features['linked_issue_description_word_count'] = desc_complexity['word_count']
        features['linked_issue_description_unique_words'] = desc_complexity['unique_words']
        features['linked_issue_description_avg_word_length'] = desc_complexity['avg_word_length']
    
    # Combined readability
    combined_issue_text = f"{issue_title} {issue_description}".strip()
    if combined_issue_text:
        features['linked_issue_readability_cli'] = calculate_coleman_liau_index(combined_issue_text)
    
    # Technical keyword analysis
    tech_analysis = extract_technical_keywords(combined_issue_text)
    features['linked_issue_has_stack_trace'] = tech_analysis['has_stack_trace']
    features['linked_issue_has_code_blocks'] = tech_analysis['has_code_blocks']
    features['linked_issue_has_urls'] = tech_analysis['has_urls']
    features['linked_issue_has_version_numbers'] = tech_analysis['has_version_numbers']
    features['linked_issue_technical_keyword_count'] = tech_analysis['technical_keyword_count']
    features['linked_issue_has_exception_keywords'] = tech_analysis['has_exception_keywords']
    features['linked_issue_has_log_keywords'] = tech_analysis['has_log_keywords']
    
    # Complexity analysis
    complexity = analyze_issue_complexity(combined_issue_text)
    features['linked_issue_has_error_keywords'] = complexity['has_error_keywords']
    features['linked_issue_has_performance_keywords'] = complexity['has_performance_keywords']
    features['linked_issue_has_security_keywords'] = complexity['has_security_keywords']
    features['linked_issue_has_data_loss_keywords'] = complexity['has_data_loss_keywords']
    features['linked_issue_severity_score'] = complexity['severity_score']
    
    # Interaction metrics - count from raw_data
    try:
        raw_data = issue_doc.get('raw_data', {})
        
        # Count comments - they appear as Comment, Comment.1, Comment.2, etc.
        comment_count = 0
        for key in raw_data.keys():
            if key.startswith('Comment') and (key == 'Comment' or key.split('.')[0] == 'Comment'):
                if raw_data[key]:  # Only count non-empty comments
                    comment_count += 1
        features['linked_issue_comments_count'] = comment_count
        
        # Count attachments - they appear as Attachment, Attachment.1, etc.
        attachment_count = 0
        for key in raw_data.keys():
            if key.startswith('Attachment') and (key == 'Attachment' or key.split('.')[0] == 'Attachment'):
                if raw_data[key]:  # Only count non-empty attachments
                    attachment_count += 1
        features['linked_issue_attachments_count'] = attachment_count
        
        # Count subtasks/child issues - look for issue links
        subtask_count = 0
        for key in raw_data.keys():
            if 'Child-Issue' in key and raw_data[key]:
                subtask_count += 1
        features['linked_issue_subtasks_count'] = subtask_count
        
        # Count components
        components = issue_doc.get('components', [])
        if not isinstance(components, list):
            components = []
        features['linked_issue_components_count'] = len(components)
        
        # Check assignee and reporter
        features['linked_issue_has_assignee'] = bool(issue_doc.get('assignee'))
        features['linked_issue_has_reporter'] = bool(issue_doc.get('reporter'))
        
        # Total interactions
        features['linked_issue_total_interactions'] = (
            features['linked_issue_comments_count'] + 
            features['linked_issue_attachments_count'] + 
            features['linked_issue_subtasks_count']
        )
        
        logger.debug(f"Issue {issue_key}: {comment_count} comments, {attachment_count} attachments, {subtask_count} subtasks")
        
    except Exception as e:
        logger.warning(f"Error extracting interaction metrics for {issue_key}: {e}")
    
    logger.debug("Extracted issue features for %s: type=%s, interactions=%d",
                 issue_key, features.get('linked_issue_type'), features.get('linked_issue_total_interactions'))
    
    return features


def extract_pr_textual_features(pr_doc: Dict) -> Dict[str, Any]:
    """Extract textual features from PR title and description"""
    features = {
        # Basic text metrics
        'pr_title': pr_doc.get('title', ''),
        'pr_description': pr_doc.get('body', ''),
        'title_length': 0,
        'description_length': 0,
        'title_word_count': 0,
        'description_word_count': 0,
        'title_unique_words': 0,
        'description_unique_words': 0,
        'title_avg_word_length': 0.0,
        'description_avg_word_length': 0.0,
        'title_capital_ratio': 0.0,
        'description_capital_ratio': 0.0,
        
        # Combined readability
        'readability_cli': 0.0,
        
        # Technical content
        'has_stack_trace': False,
        'has_code_blocks': False,
        'has_urls': False,
        'has_version_numbers': False,
        'technical_keyword_count': 0,
        'has_exception_keywords': False,
        'has_log_keywords': False,
        
        # PR description quality
        'has_description': False,
        'description_is_short': False,  # < 50 chars
        'description_is_detailed': False,  # > 500 chars
        'has_checklist': False,
        'has_screenshots': False
    }
    
    title = pr_doc.get('title', '') or ''
    description = pr_doc.get('body', '') or ''
    
    features['title_length'] = len(title)
    features['description_length'] = len(description)
    features['has_description'] = len(description.strip()) > 0
    
    if description:
        if len(description) < 50:
            features['description_is_short'] = True
        elif len(description) > 500:
            features['description_is_detailed'] = True
        
        # Check for checklist and screenshots
        features['has_checklist'] = bool(re.search(r'\[[ xX]\]', description))
        features['has_screenshots'] = bool(re.search(r'!\[.*\]\(.*\)', description))
    
    # Title complexity
    if title:
        title_complexity = calculate_text_complexity(title)
        features['title_word_count'] = title_complexity['word_count']
        features['title_unique_words'] = title_complexity['unique_words']
        features['title_avg_word_length'] = title_complexity['avg_word_length']
        features['title_capital_ratio'] = title_complexity['capital_letter_ratio']
    
    # Description complexity
    if description:
        desc_complexity = calculate_text_complexity(description)
        features['description_word_count'] = desc_complexity['word_count']
        features['description_unique_words'] = desc_complexity['unique_words']
        features['description_avg_word_length'] = desc_complexity['avg_word_length']
        features['description_capital_ratio'] = desc_complexity['capital_letter_ratio']
    
    # Combined readability
    combined_text = f"{title} {description}".strip()
    if combined_text:
        features['readability_cli'] = calculate_coleman_liau_index(combined_text)
    
    # Technical analysis
    tech_analysis = extract_technical_keywords(combined_text)
    features.update(tech_analysis)
    
    return features


def extract_temporal_features(pr_doc: Dict) -> Dict[str, Any]:
    """Extract time-based features from PR"""
    features = {
        'pr_created_at': None,
        'pr_merged_at': None,
        'pr_closed_at': None,
        'pr_lifespan_days': 0.0,
        'pr_lifespan_hours': 0.0,
        'pr_created_day_of_week': 0,  # 0=Monday, 6=Sunday
        'pr_created_hour': 0,
        'pr_created_is_weekend': False,
        'pr_created_is_business_hours': False,  # 9am-5pm
        'pr_time_to_merge_days': 0.0,
        'pr_was_merged_quickly': False,  # < 1 day
        'pr_was_merged_slowly': False,  # > 7 days
    }
    
    # Parse dates
    created_at_str = pr_doc.get('createdAt')
    merged_at_str = pr_doc.get('mergedAt')
    closed_at_str = pr_doc.get('closedAt')
    
    if created_at_str:
        try:
            created_at = datetime.fromisoformat(created_at_str.replace('Z', '+00:00'))
            features['pr_created_at'] = created_at_str
            features['pr_created_day_of_week'] = created_at.weekday()
            features['pr_created_hour'] = created_at.hour
            features['pr_created_is_weekend'] = created_at.weekday() >= 5
            features['pr_created_is_business_hours'] = 9 <= created_at.hour < 17
            
            # Calculate lifespan
            if merged_at_str:
                merged_at = datetime.fromisoformat(merged_at_str.replace('Z', '+00:00'))
                features['pr_merged_at'] = merged_at_str
                time_to_merge = (merged_at - created_at).total_seconds()
                features['pr_time_to_merge_days'] = round(time_to_merge / 86400, 2)
                features['pr_lifespan_days'] = features['pr_time_to_merge_days']
                features['pr_lifespan_hours'] = round(time_to_merge / 3600, 2)
                
                if features['pr_time_to_merge_days'] < 1:
                    features['pr_was_merged_quickly'] = True
                elif features['pr_time_to_merge_days'] > 7:
                    features['pr_was_merged_slowly'] = True
            
            elif closed_at_str:
                closed_at = datetime.fromisoformat(closed_at_str.replace('Z', '+00:00'))
                features['pr_closed_at'] = closed_at_str
                time_to_close = (closed_at - created_at).total_seconds()
                features['pr_lifespan_days'] = round(time_to_close / 86400, 2)
                features['pr_lifespan_hours'] = round(time_to_close / 3600, 2)
            
        except Exception as e:
            logger.debug(f"Error parsing dates: {e}")
    
    return features


def extract_author_features(pr_doc: Dict, db) -> Dict[str, Any]:
    """
    Extract comprehensive author features with TEMPORAL AWARENESS.
    
    CRITICAL: All historical metrics are computed ONLY from PRs created BEFORE
    the current PR's creation date to prevent data leakage.
    
    Features renamed to 'author_prior_*' to clarify temporal constraints.
    """
    features = {
        # Basic author info
        'author_login': pr_doc.get('author', ''),
        
        # GitHub profile metrics (from API) - These are current state, acceptable
        'author_total_repos': 0,
        'author_total_gists': 0,
        'author_followers': 0,
        'author_following': 0,
        'author_created_at': None,
        'author_company': '',
        'author_location': '',
        'author_bio': '',
        'author_public_repos': 0,
        'author_account_age_days': 0,
        
        # TEMPORAL-AWARE Historical contribution metrics (PRIOR to current PR only)
        'author_prior_prs_in_project': 0,  # Renamed from author_total_prs_in_project
        'author_prior_buggy_prs': 0,       # Renamed from author_total_buggy_prs
        'author_prior_non_buggy_prs': 0,   # Renamed from author_total_non_buggy_prs
        'author_prior_bug_rate': 0.0,      # Renamed from author_bug_rate
        'author_prior_avg_pr_size': 0.0,   # Renamed from author_avg_pr_size
        'author_is_first_pr': False,       # NEW: True if this is author's first PR
        'author_is_core_contributor': False,  # > 10 prior PRs
        'author_is_frequent_contributor': False,  # > 5 prior PRs
        
        # Social metrics
        'author_has_company': False,
        'author_has_location': False,
        'author_has_bio': False,
        'author_follower_following_ratio': 0.0
    }
    
    author_login = pr_doc.get('author', '')
    features['author_login'] = author_login
    
    if not author_login:
        return features
    
    # Get PR creation date for temporal-aware calculations
    current_pr_created_at_str = pr_doc.get('createdAt')
    pr_creation_date = None
    if current_pr_created_at_str:
        try:
            pr_creation_date = datetime.fromisoformat(current_pr_created_at_str.replace('Z', '+00:00'))
        except Exception as e:
            logger.warning(f"Could not parse PR creation date '{current_pr_created_at_str}': {e}")
    
    # Fetch GitHub profile data with PR creation date to calculate account age correctly
    # This prevents data leakage - account age will be calculated as of PR creation time
    github_data = fetch_github_user(author_login, reference_date=pr_creation_date)
    features.update(github_data)
    
    # Social metrics
    features['author_has_company'] = bool(github_data.get('author_company', '').strip())
    features['author_has_location'] = bool(github_data.get('author_location', '').strip())
    features['author_has_bio'] = bool(github_data.get('author_bio', '').strip())
    
    if github_data['author_following'] > 0:
        features['author_follower_following_ratio'] = round(
            github_data['author_followers'] / github_data['author_following'], 2
        )
    
    # =========================================================================
    # TEMPORAL-AWARE Historical contribution analysis
    # CRITICAL: Only count PRs created BEFORE the current PR to prevent data leakage
    # =========================================================================
    try:
        # Get the current PR's creation date for temporal filtering
        current_pr_created_at = pr_doc.get('createdAt')
        
        if not current_pr_created_at:
            logger.warning(f"PR #{pr_doc.get('number')} missing createdAt - cannot compute temporal features safely")
            features['author_is_first_pr'] = True  # Conservative assumption
            return features
        
        # Build the temporal filter: only PRs BEFORE current PR's creation
        prior_prs_filter = {
            'author': author_login,
            'createdAt': {'$lt': current_pr_created_at}
        }
        
        # Count PRs by this author BEFORE current PR
        prior_prs_count = db[COLLECTIONS['prs']].count_documents(prior_prs_filter)
        features['author_prior_prs_in_project'] = prior_prs_count
        features['author_is_first_pr'] = (prior_prs_count == 0)
        
        # Count buggy PRs BEFORE current PR
        prior_buggy_filter = {
            'author': author_login,
            'createdAt': {'$lt': current_pr_created_at}
        }
        prior_buggy_prs = db[COLLECTIONS['buggy_prs']].count_documents(prior_buggy_filter)
        features['author_prior_buggy_prs'] = prior_buggy_prs
        
        # Count non-buggy PRs BEFORE current PR
        prior_non_buggy_prs = db[COLLECTIONS['non_buggy_prs']].count_documents(prior_buggy_filter)
        features['author_prior_non_buggy_prs'] = prior_non_buggy_prs
        
        # Calculate prior bug rate
        total_prior_validated_prs = prior_buggy_prs + prior_non_buggy_prs
        if total_prior_validated_prs > 0:
            features['author_prior_bug_rate'] = round(prior_buggy_prs / total_prior_validated_prs, 3)
        
        # Calculate average PR size from Features collection (not PRs, which lacks churn data)
        # NOTE: This queries previously extracted features. For accurate results:
        # 1. PRs should be processed in chronological order (oldest first)
        # 2. On first run, this may be incomplete; re-run with --force for accuracy
        prior_features = db[COLLECTIONS['features']].find(
            {
                'author_login': author_login,
                'pr_created_at': {'$lt': current_pr_created_at}
            },
            {'additions': 1, 'deletions': 1, 'total_churn': 1}
        )
        
        total_churn = 0
        pr_count = 0
        for feat_doc in prior_features:
            # Try total_churn first, fall back to additions + deletions
            churn = feat_doc.get('total_churn', 0) or 0
            if churn == 0:
                additions = feat_doc.get('additions', 0) or 0
                deletions = feat_doc.get('deletions', 0) or 0
                churn = additions + deletions
            
            if churn > 0:
                total_churn += churn
                pr_count += 1
        
        if pr_count > 0:
            features['author_prior_avg_pr_size'] = round(total_churn / pr_count, 1)
        
        # Contributor level based on PRIOR contributions only
        if prior_prs_count > 10:
            features['author_is_core_contributor'] = True
        elif prior_prs_count > 5:
            features['author_is_frequent_contributor'] = True
        
        logger.debug(f"Author {author_login}: {prior_prs_count} prior PRs, "
                     f"prior_bug_rate={features['author_prior_bug_rate']:.2%}, "
                     f"is_first_pr={features['author_is_first_pr']}")
        
    except Exception as e:
        logger.warning(f"Error extracting historical author metrics: {e}")
    
    return features


def build_comprehensive_features(pr_number: int, label: str, db) -> Optional[Dict[str, Any]]:
    """Build comprehensive feature set for a PR"""
    logger.info(f"Extracting features for PR #{pr_number} (label={label})")
    
    # Get PR document from database
    pr_doc = db[COLLECTIONS['prs']].find_one({'pr_number': pr_number})
    if not pr_doc:
        logger.warning(f"PR #{pr_number} not found in PRs collection")
        return None
        return None
    
    # Initialize feature record
    features = {
        'pr_number': pr_number,
        'label': label,
        'is_buggy': (label == 'buggy'),
        'extraction_date': datetime.now(timezone.utc),
        'data_source': 'comprehensive_extraction'
    }
    
    # Extract different feature categories
    try:
        # 1. Source code metrics
        logger.debug(f"PR #{pr_number}: Extracting source code metrics...")
        source_metrics = extract_source_code_metrics(pr_doc, pr_number)
        features.update(source_metrics)
        
        # 2. Textual features
        logger.debug(f"PR #{pr_number}: Extracting textual features...")
        textual_features = extract_pr_textual_features(pr_doc)
        features.update(textual_features)
        
        # 3. Temporal features
        logger.debug(f"PR #{pr_number}: Extracting temporal features...")
        temporal_features = extract_temporal_features(pr_doc)
        features.update(temporal_features)
        
        # 4. Author features
        logger.debug(f"PR #{pr_number}: Extracting author features...")
        author_features = extract_author_features(pr_doc, db)
        features.update(author_features)
        
        # 5. Linked issue features
        logger.debug(f"PR #{pr_number}: Extracting linked issue features...")
        issue_features = extract_linked_issue_features(pr_doc, db)
        features.update(issue_features)
        
        # 6. Raw diff for embeddings (Word2Vec, Code2Vec, etc.)
        logger.debug(f"PR #{pr_number}: Fetching raw diff for embeddings...")
        raw_diff = fetch_pr_diff(pr_number)
        features['raw_diff'] = raw_diff if raw_diff else ''
        features['has_raw_diff'] = bool(raw_diff)
        features['raw_diff_length'] = len(raw_diff) if raw_diff else 0
        
        # 7. Cleaned diff for CodeBERT/embedding models
        cleaned_diff = clean_diff_for_embedding(raw_diff) if raw_diff else ''
        features['cleaned_diff'] = cleaned_diff
        features['cleaned_diff_length'] = len(cleaned_diff)
        
        logger.debug("Successfully extracted %d features for PR #%d", len(features), pr_number)
        return features
        
    except Exception as e:
        logger.error(f"Error extracting features for PR #{pr_number}: {e}")
        import traceback
        traceback.print_exc()
        return None

# =============================================================================
# MAIN EXTRACTION PIPELINE
# =============================================================================

def main():
    import argparse
    global DB_NAME, REPO_OWNER, REPO_NAME, PROJECT_KEY
    
    parser = argparse.ArgumentParser(
        description='Comprehensive Feature Extraction for Bug Prediction'
    )
    parser.add_argument('--repo-owner', type=str, default='apache',
                       help='GitHub repository owner (default: apache)')
    parser.add_argument('--repo-name', type=str, default='kafka',
                       help='GitHub repository name (default: kafka)')
    parser.add_argument('--project-key', type=str, default='KAFKA',
                       help='Jira project key (default: KAFKA)')
    parser.add_argument('--db-name', type=str, default=None,
                       help='MongoDB database name (default: {repo_owner}_{repo_name})')
    parser.add_argument('--limit', type=int, default=None,
                       help='Limit number of PRs to process (default: all)')
    parser.add_argument('--batch-size', type=int, default=100,
                       help='Batch size for MongoDB inserts (default: 100)')
    parser.add_argument('--workers', type=int, default=4,
                       help='Number of parallel workers (default: 4)')
    parser.add_argument('--force', action='store_true',
                       help='Force re-extraction of all PRs (overwrite existing)')
    parser.add_argument('--buggy-only', action='store_true',
                       help='Extract features only for buggy PRs')
    parser.add_argument('--non-buggy-only', action='store_true',
                       help='Extract features only for non-buggy PRs')
    
    args = parser.parse_args()
    
    # Set global configuration
    global REPO_OWNER, REPO_NAME, PROJECT_KEY, DB_NAME, COLLECTIONS
    REPO_OWNER = args.repo_owner
    REPO_NAME = args.repo_name
    PROJECT_KEY = args.project_key
    DB_NAME = args.db_name if args.db_name else f"{REPO_OWNER}_{REPO_NAME}"
    
    # Get collection names and set global
    COLLECTIONS = get_collection_names()
    collections = COLLECTIONS  # Keep local alias for compatibility
    
    logger.info("="*70)
    logger.info("Starting comprehensive feature extraction: %s/%s DB=%s collection=%s workers=%d limit=%s resume=%s",
                REPO_OWNER, REPO_NAME, DB_NAME, collections['features'], args.workers,
                args.limit if args.limit else 'None', 'disabled' if args.force else 'enabled')
    
    # Connect to MongoDB
    client = pymongo.MongoClient(MONGO_URI)
    db = client[DB_NAME]
    
    # Create indexes
    try:
        db[collections['features']].create_index([("pr_number", 1)], unique=True)
        db[collections['features']].create_index([("is_buggy", 1)])
        db[collections['features']].create_index([("label", 1)])
        logger.info("✅ Database indexes created")
    except Exception as e:
        logger.info(f"Indexes already exist or error: {e}")
    
    # Track progress (thread-safe counters)
    progress_lock = threading.Lock()
    progress = {
        'processed': 0,
        'buggy': 0,
        'non_buggy': 0,
        'skipped': 0,
        'errors': 0
    }
    
    start_time = time.time()
    
    # Get existing PR numbers for resume capability (default behavior)
    existing_prs = set()
    if not args.force:
        existing_prs = set(db[collections['features']].distinct('pr_number'))
        if existing_prs:
            logger.info("Resume mode: Found %d PRs with existing features (will skip)", len(existing_prs))
        else:
            logger.info("No existing features found. Starting fresh extraction.")
    
    def process_single_pr(pr_data: tuple) -> Optional[Dict]:
        """Process a single PR - designed for parallel execution"""
        pr_number, label = pr_data
        
        # Skip if already exists (resume capability)
        if not args.force and pr_number in existing_prs:
            with progress_lock:
                progress['skipped'] += 1
            return None
        
        # Extract features (uses thread-safe API calls internally)
        features = build_comprehensive_features(pr_number, label, db)
        
        if features:
            # Save immediately to DB (thread-safe)
            try:
                with db_lock:
                    db[collections['features']].update_one(
                        {"pr_number": features["pr_number"]},
                        {"$set": features},
                        upsert=True
                    )
                
                with progress_lock:
                    progress['processed'] += 1
                    if label == 'buggy':
                        progress['buggy'] += 1
                    else:
                        progress['non_buggy'] += 1
                    
                    # Log progress every 10 PRs
                    if progress['processed'] % 10 == 0:
                        logger.info(f"⚡ Progress: {progress['processed']} features "
                                   f"({progress['buggy']} buggy, {progress['non_buggy']} non-buggy)")
                
                return features
            except Exception as e:
                logger.error(f"Error saving PR #{pr_number}: {e}")
                with progress_lock:
                    progress['errors'] += 1
                return None
        else:
            with progress_lock:
                progress['errors'] += 1
            return None
    
    # Collect all PRs to process
    pr_tasks = []
    
    # Process buggy PRs
    if not args.non_buggy_only:
        logger.info("\n" + "="*70)
        logger.info("COLLECTING BUGGY PRs")
        logger.info("="*70)
        
        buggy_limit = args.limit // 2 if args.limit else None
        buggy_query = db[COLLECTIONS['buggy_prs']].find()
        if buggy_limit:
            buggy_query = buggy_query.limit(buggy_limit)
        
        for buggy_pr in buggy_query:
            pr_tasks.append((buggy_pr['pr_number'], 'buggy'))
        
        logger.info(f"📋 Found {len(pr_tasks)} buggy PRs to process")
    
    # Collect non-buggy PRs
    if not args.buggy_only:
        logger.info("\n" + "="*70)
        logger.info("COLLECTING NON-BUGGY PRs")
        logger.info("="*70)
        
        non_buggy_limit = args.limit // 2 if args.limit else None
        non_buggy_query = db[COLLECTIONS['non_buggy_prs']].find()
        if non_buggy_limit:
            non_buggy_query = non_buggy_query.limit(non_buggy_limit)
        
        buggy_count = len(pr_tasks)
        for non_buggy_pr in non_buggy_query:
            pr_tasks.append((non_buggy_pr['pr_number'], 'non-buggy'))
        
        logger.info(f"📋 Found {len(pr_tasks) - buggy_count} non-buggy PRs to process")
    
    # =========================================================================
    # CRITICAL: Sort PRs by creation date (oldest first) for accurate historical features
    # This ensures that when we compute author_prior_avg_pr_size for a PR,
    # all prior PRs by that author have already been processed and are in Features collection
    # =========================================================================
    logger.info("\n� Sorting PRs chronologically (oldest first) for accurate historical features...")
    
    # Get creation dates for all PRs
    pr_dates = {}
    for pr_number, label in pr_tasks:
        pr_doc = db[COLLECTIONS['prs']].find_one({'pr_number': pr_number}, {'createdAt': 1})
        if pr_doc and pr_doc.get('createdAt'):
            pr_dates[pr_number] = pr_doc['createdAt']
        else:
            pr_dates[pr_number] = '9999-12-31'  # Put PRs without dates at the end
    
    # Sort by creation date
    pr_tasks_sorted = sorted(pr_tasks, key=lambda x: pr_dates.get(x[0], '9999-12-31'))
    pr_tasks = pr_tasks_sorted
    
    logger.info(f"✅ Sorted {len(pr_tasks)} PRs chronologically")
    if pr_tasks:
        first_pr = pr_tasks[0]
        last_pr = pr_tasks[-1]
        logger.info(f"   First PR: #{first_pr[0]} (created: {pr_dates.get(first_pr[0], 'unknown')})")
        logger.info(f"   Last PR:  #{last_pr[0]} (created: {pr_dates.get(last_pr[0], 'unknown')})")
    
    # NOTE: For accurate historical features, we process SEQUENTIALLY (not parallel)
    # This ensures each PR's features are saved before the next PR queries them
    logger.info("Starting sequential extraction for %d PRs", len(pr_tasks))
    logger.info("(Sequential processing ensures accurate historical author features)")
    
    # Execute sequentially for accurate historical features
    for task in pr_tasks:
        try:
            process_single_pr(task)
        except Exception as e:
            logger.error("Task error: %s", e)
            with progress_lock:
                progress['errors'] += 1
    
    # Summary
    elapsed_time = time.time() - start_time
    
    logger.info("\n" + "="*70)
    logger.info("EXTRACTION COMPLETE")
    logger.info("="*70)
    logger.info(f"Total PRs processed: {progress['processed']}")
    if progress['processed'] > 0:
        logger.info(f"  ✓ Buggy PRs: {progress['buggy']} ({progress['buggy']/progress['processed']*100:.1f}%)")
        logger.info(f"  ✓ Non-buggy PRs: {progress['non_buggy']} ({progress['non_buggy']/progress['processed']*100:.1f}%)")
    else:
        logger.info("  ✓ Buggy PRs: 0")
        logger.info("  ✓ Non-buggy PRs: 0")
    logger.info(f"  ⊗ Skipped (existing): {progress['skipped']}")
    logger.info(f"  ✗ Errors: {progress['errors']}")
    logger.info(f"Time elapsed: {elapsed_time/60:.1f} minutes")
    if progress['processed'] > 0:
        logger.info(f"Average time per PR: {elapsed_time/progress['processed']:.1f}s")
        logger.info(f"Throughput: {progress['processed']/elapsed_time*60:.1f} PRs/min")
    logger.info(f"GitHub API calls made: {API_CALLS_MADE}")
    logger.info(f"Rate limit remaining: {RATE_LIMIT_REMAINING}")
    logger.info(f"Authors cached: {len(AUTHOR_CACHE)}")
    logger.info(f"PR files cached: {len(PR_FILES_CACHE)}")
    logger.info(f"Workers used: {args.workers}")
    logger.info("="*70)
    
    # Display sample features
    sample = db[collections['features']].find_one({'is_buggy': True})
    if sample:
        logger.info("\nSample feature keys extracted:")
        for i, key in enumerate(sorted(sample.keys())[:30], 1):
            logger.info(f"  {i}. {key}")
        logger.info(f"  ... and {len(sample.keys()) - 30} more")


if __name__ == '__main__':
    main()
