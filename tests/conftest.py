import os
from datetime import datetime, timezone
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import pytest
from git import Actor, Repo


def pytest_addoption(parser):
    parser.addoption('--run-live-mongo', action='store_true', help='Run the isolated local MongoDB smoke test')


@pytest.fixture
def history(tmp_path, monkeypatch):
    monkeypatch.setenv('GIT_CONFIG_GLOBAL', os.devnull)
    monkeypatch.setenv('GIT_CONFIG_NOSYSTEM', '1')
    repo = Repo.init(tmp_path / 'repo', initial_branch='main')
    actor = Actor('Test Developer', 'test@example.invalid')

    def commit(message, files, day):
        for filename, content in files.items():
            path = Path(repo.working_tree_dir) / filename
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
        repo.index.add(list(files))
        date = datetime(2021, 1, day, 12, tzinfo=timezone.utc)
        return repo.index.commit(message, author=actor, committer=actor, author_date=date, commit_date=date)

    return repo, commit


def pr(number, commits, merge=None, title='Feature', created='2021-01-01T00:00:00Z', body=''):
    end = merge or commits[-1]
    return {
        'pr_number': number, 'title': title, 'body': body, 'author': 'developer',
        'url': f'https://github.com/test/project/pull/{number}', 'state': 'MERGED',
        'createdAt': created, 'mergedAt': end.committed_datetime.isoformat(),
        'closedAt': end.committed_datetime.isoformat(), 'updatedAt': end.committed_datetime.isoformat(),
        'merge_commit_sha': end.hexsha,
        'commits': [{'sha': c.hexsha, 'message': c.message, 'date': c.authored_datetime.isoformat()} for c in commits],
        'pr_szz': {'version': 1, 'source_updated_at': end.committed_datetime.isoformat(),
                   'commit_count': len(commits),
                   'head_sha': commits[-1].hexsha, 'comments': [], 'linked_items': [], 'assignees': []},
    }


def issue(key='TEST-1', created='2021-01-05T00:00:00Z'):
    return {'issue_key': key, 'issue_type': 'Bug', 'status': 'Resolved', 'title': 'Division error',
            'created': created, 'resolved': '2021-01-10T00:00:00Z',
            'resolutiondate': '2021-01-10T00:00:00Z', 'raw_data': {'Resolution': 'Fixed'}}
