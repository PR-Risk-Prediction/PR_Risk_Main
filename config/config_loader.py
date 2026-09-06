"""
Simple YAML-based configuration loader for the pipeline.

Behavior:
- Attempts to read `config/pipeline_config.yml` from the repository root.
- Falls back to environment variables when set (env vars take precedence where applicable).
- Provides `get` helper to access nested config keys using dot notation.

Note: This loader uses PyYAML. If PyYAML is not installed, it will raise ImportError.
"""
from pathlib import Path
import os
import yaml
import logging

logger = logging.getLogger(__name__)

_DEFAULT_CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline_config.yml"

_config_cache = None


def load_config(path: Path = None) -> dict:
    global _config_cache
    if _config_cache is not None:
        return _config_cache

    if path is None:
        path = _DEFAULT_CONFIG_PATH

    config = {}
    try:
        if path.exists():
            with open(path, 'r') as f:
                config = yaml.safe_load(f) or {}
                logger.info(f"Loaded pipeline config from {path}")
        else:
            logger.info(f"Config file not found at {path}, using defaults and env vars.")
    except Exception as e:
        logger.warning(f"Failed to read config file {path}: {e}")
        config = {}

    _config_cache = config
    return _config_cache


def get(key: str, default=None):
    """Get a nested config value using dot notation.

    Example: get('jira.base_url', 'https://issues.jenkins.io')
    """
    cfg = load_config()
    if not key:
        return cfg or default

    parts = key.split('.')
    cur = cfg
    for p in parts:
        if isinstance(cur, dict) and p in cur:
            cur = cur[p]
        else:
            return default
    return cur


# Convenience accessors (small wrappers)

def get_jira_base_url(default=None):
    allow = get('allow_env_overrides', False)
    if allow:
        val = os.getenv('JIRA_BASE_URL')
        if val:
            return val
    return get('jira.base_url', default)


def get_mongo_connection_string(default=None):
    # YAML-first policy: only use env var when allow_env_overrides is true.
    allow = get('allow_env_overrides', False)
    if allow:
        env = os.getenv('MONGODB_CONNECTION_STRING')
        if env:
            return env
    # Fall back to the mongodb.* section in YAML
    return get('mongodb.connection_string', default)


def get_database_name(default=None):
    return get('jira.database_name', default)


def get_batch_size(default=None):
    return get('jira.batch_size', default)


def get_output_dir(default=None):
    return get('jira.output_dir', default)


def get_szz_regex(key: str, default=None):
    return get(f'szz.{key}', default)


def get_szz_list(key: str, default=None):
    return get(f'szz.{key}', default or [])


def get_feature_regex(key: str, default=None):
    """Read a regex string from feature_extractor.linked_issue.<key> with fallback.

    Example: get_feature_regex('fixes_like_regex')
    """
    return get(f'feature_extractor.linked_issue.{key}', default)


def get_feature_list(key: str, default=None):
    """Read a list setting from feature_extractor.linked_issue.<key> with fallback."""
    return get(f'feature_extractor.linked_issue.{key}', default or [])


def get_mapping(key: str, default=None):
    return get(f'mapping.{key}', default)


def get_mapping(key: str, default=None):
    return get(f'mapping.{key}', default)


def get_db_name(project_key: str = None, default=None):
    """Resolve DB name with optional per-project override.

    Resolution order:
      1. project_overrides.<PROJECT_KEY>.mongodb.database_name (if project_key supplied)
      2. env var MONGODB_DB_NAME (only if allow_env_overrides True)
      3. mongodb.database_name from YAML
      4. provided default
    """
    # 1) project-specific override
    if project_key:
        pval = get(f'project_overrides.{project_key}.mongodb.database_name')
        if pval:
            return pval

    # 2) env var only when allowed
    allow = get('allow_env_overrides', False)
    if allow:
        env = os.getenv('MONGODB_DB_NAME')
        if env:
            return env

    # 3) YAML global
    return get('mongodb.database_name', default)


def format_collection(template_key: str, **kwargs) -> str:
    """Format a collection name from naming.templates.<template_key>.

    Example: format_collection('issues', PROJECT_KEY='KAFKA') -> 'Issues_KAFKA'
    """
    tpl = get(f"naming.templates.{template_key}", None)
    if not tpl:
        raise KeyError(f"Unknown collection template: {template_key}")
    # Ensure PROJECT_KEY uppercased if provided
    if 'PROJECT_KEY' in kwargs and isinstance(kwargs['PROJECT_KEY'], str):
        kwargs['PROJECT_KEY'] = kwargs['PROJECT_KEY'].upper()
    return tpl.format(**kwargs)
