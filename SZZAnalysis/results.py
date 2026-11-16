"""The shared stage-3 schema consumed by the existing PR mapper."""

from datetime import datetime, timezone
from dateutil.parser import parse


METHODS = ('szz', 'pr-szz')
SCHEMA_VERSION = 1


def utc_date(value):
    if not value or str(value).lower() in ('nan', 'nat', 'none'):
        return None
    try:
        result = value if isinstance(value, datetime) else parse(str(value))
        return result.replace(tzinfo=timezone.utc) if result.tzinfo is None else result.astimezone(timezone.utc)
    except (ValueError, TypeError, OverflowError):
        return None


def normalize_results(results, method):
    """Keep one pair per issue, combining file evidence instead of overwriting it."""
    grouped = {}
    for result in results:
        for issue in result.get('issue_keys') or [result.get('issue_key', 'UNKNOWN')]:
            key = (result['bug_introducing_commit'], result['bug_fixing_commit'], issue)
            if key not in grouped:
                grouped[key] = {
                    k: v for k, v in result.items()
                    if k not in ('_id', 'file_path', 'files', 'evidence', 'issue_keys')
                }
                grouped[key].update(issue_key=issue, files=[], evidence=[],
                                    szz_method=method, schema_version=SCHEMA_VERSION,
                                    found_via=result.get('found_by', 'unknown'))
            document = grouped[key]
            paths = list(result.get('files') or [])
            if result.get('file_path'):
                paths.append(result['file_path'])
            document['files'] = sorted(set(document['files']) | set(paths))
            document['evidence'].extend(result.get('evidence', []))
    return [grouped[key] for key in sorted(grouped)]
