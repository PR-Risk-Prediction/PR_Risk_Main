"""Run either SZZ method and publish the same downstream collection schema."""

import argparse
import hashlib
import json
from importlib.metadata import version
import logging
from pathlib import Path
import sys
import time
from datetime import datetime, timezone

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from git import Repo
from pymongo import MongoClient
from config.config_loader import get, get_mongo_connection_string, format_collection
from SZZAnalysis.results import METHODS, normalize_results, utc_date
from SZZAnalysis.szz_pydriller_native_enhanced import PyDrillerNativeSZZEnhanced

logger = logging.getLogger(__name__)
ACCEPTED_RESOLUTIONS = ['Fixed', 'Done', 'Done-Errata', 'Resolved', 'Closed']


class SZZOrchestrator:
    def __init__(self, repo_path, project_key, db_name, method='szz',
                 repo_owner=None, repo_name=None, fetch_pr_heads=True, client=None):
        if method not in METHODS:
            raise ValueError(f'Unknown SZZ method: {method}')
        if method == 'pr-szz' and (not repo_owner or not repo_name):
            raise ValueError('PR-SZZ requires --repo-owner and --repo-name')
        self.repo_path = str(Path(repo_path).resolve())
        self.project_key = project_key.upper()
        self.method = method
        self.repo_owner, self.repo_name = repo_owner, repo_name
        self.fetch_pr_heads = fetch_pr_heads
        self.client = client if client is not None else MongoClient(
            get_mongo_connection_string('mongodb://localhost:27017/'))
        self.db = self.client[db_name]
        self.issues_collection = self.db[format_collection('issues', PROJECT_KEY=self.project_key)]
        self.szz_collection = self.db[format_collection('szz', PROJECT_KEY=self.project_key)]
        self.runs = self.db['SZZ_Runs']
        db_key = hashlib.sha256(db_name.encode()).hexdigest()[:12]
        self.results_dir = Path('szz_results') / self.project_key / db_key / method

    def prepare_issue_data(self):
        query = {
            'issue_type': 'Bug', 'status': {'$in': ['Closed', 'Resolved', 'Done']},
            'resolved': {'$exists': True, '$ne': None},
            '$or': [{'raw_data.Resolution': {'$in': ACCEPTED_RESOLUTIONS}},
                    {'raw_data.fields.resolution.name': {'$in': ACCEPTED_RESOLUTIONS}},
                    {'resolution': {'$in': ACCEPTED_RESOLUTIONS}}],
        }
        issues = {}
        for bug in self.issues_collection.find(query, {'_id': 0}):
            if not utc_date(bug.get('resolved')):
                continue
            bug['resolutiondate'] = bug['resolved']
            issues[bug['issue_key']] = bug
        logger.info('Prepared %d resolved bugs from %s', len(issues), self.issues_collection.full_name)
        return issues

    def _signature(self, issues):
        repository = Repo(self.repo_path)
        if repository.git.rev_parse('--is-shallow-repository').strip() == 'true':
            raise ValueError('SZZ needs full Git history; unshallow the target repository first')
        payload = {'method': self.method, 'implementation': 1,
                   'repo_path': self.repo_path, 'head': repository.head.commit.hexsha,
                   'issues': issues, 'szz_config': get('szz'), 'pr_szz_config': get('pr_szz')}
        self.signature_metadata = {
            'implementation': 1, 'szz_config': get('szz'), 'pr_szz_config': get('pr_szz'),
            'toolchain': {name: version(name) for name in ('pydriller', 'GitPython', 'Pygments', 'lizard')},
            'git_version': repository.git.version(),
        }
        payload.update(self.signature_metadata)
        if self.repo_owner and self.repo_name:
            collection = self.db[format_collection('prs', owner=self.repo_owner, repo=self.repo_name)]
            payload['prs'] = list(collection.find({}, {'_id': 0}).sort('pr_number', 1))
        digest = hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()
        return digest, payload['head']

    def _store_szz_results(self, results):
        for field in ('bug_introducing_commit', 'bug_fixing_commit', 'issue_key'):
            self.szz_collection.create_index(field)
        if results:
            self.szz_collection.insert_many([dict(result) for result in results])

    def run(self, force=False):
        issues = self.prepare_issue_data()
        if not issues:
            raise RuntimeError('No accepted resolved bugs found. Collect Jira issues before running SZZ.')
        signature, head = self._signature(issues)
        run_id = self.project_key
        previous = self.runs.find_one({'_id': run_id})
        methods = set(self.szz_collection.distinct('szz_method'))
        if self.szz_collection.count_documents({'szz_method': {'$exists': False}}):
            methods.add('szz')  # Untagged legacy documents came from PyDriller.
        if (previous and previous['method'] != self.method) or (methods - {self.method}):
            raise RuntimeError('This database belongs to another SZZ method. Use a separate output database.')
        if previous and previous.get('status') == 'complete' and previous.get('signature') == signature and not force:
            if self.szz_collection.count_documents({}) != previous.get('result_count'):
                raise RuntimeError('Stored SZZ results do not match the completed run; use --force to rebuild')
            logger.info('Reusing completed %s run in %s', self.method, self.db.name)
            return previous
        if not force and (previous or self.szz_collection.count_documents({})):
            raise RuntimeError('Existing or changed SZZ results require --force, or a new database name.')
        started = time.monotonic()
        manifest = {'_id': run_id, 'method': self.method, 'signature': signature,
                    'repository_head': head, 'issue_count': len(issues),
                    'status': 'running', 'started_at': datetime.now(timezone.utc)}
        manifest.update(self.signature_metadata)
        self.runs.replace_one({'_id': run_id}, manifest, upsert=True)
        try:
            if self.method == 'szz':
                analyzer = PyDrillerNativeSZZEnhanced(self.repo_path, self.project_key, persist=False)
            else:
                from SZZAnalysis.pr_szz import PRSZZ
                prs = list(self.db[format_collection('prs', owner=self.repo_owner, repo=self.repo_name)].find())
                analyzer = PRSZZ(self.repo_path, self.project_key, prs, self.repo_owner,
                                 self.repo_name, fetch_pr_heads=self.fetch_pr_heads)
            results = normalize_results(analyzer.run_szz_analysis(issues), self.method)
            self.szz_collection.delete_many({})
            self._store_szz_results(results)
            diagnostic = self.db[format_collection('szz_enhanced', PROJECT_KEY=self.project_key)]
            diagnostic.delete_many({})
            if results:
                diagnostic.insert_many([dict(row) for row in results])
            manifest.update(status='complete', result_count=len(results),
                            elapsed_seconds=round(time.monotonic() - started, 3),
                            diagnostics=analyzer.diagnostics,
                            fixing_links=getattr(analyzer, 'fixing_links', {}))
            self.results_dir.mkdir(parents=True, exist_ok=True)
            (self.results_dir / 'szz_results.json').write_text(
                json.dumps(results, indent=2, default=str), encoding='utf-8')
            (self.results_dir / 'run.json').write_text(
                json.dumps(manifest, indent=2, default=str), encoding='utf-8')
            self.runs.replace_one({'_id': run_id}, manifest)
            logger.info('%s completed: %d results in %s', self.method, len(results), self.db.name)
            return manifest
        except Exception as error:
            failure = {'status': 'failed', 'error': str(error)}
            if 'analyzer' in locals():
                failure['diagnostics'] = getattr(analyzer, 'diagnostics', {})
                failure['fixing_links'] = getattr(analyzer, 'fixing_links', {})
            self.runs.update_one({'_id': run_id}, {'$set': failure})
            raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo_path')
    parser.add_argument('project_key')
    parser.add_argument('db_name')
    parser.add_argument('--method', choices=METHODS, default='szz')
    parser.add_argument('--repo-owner')
    parser.add_argument('--repo-name')
    parser.add_argument('--no-fetch-pr-heads', action='store_true')
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    SZZOrchestrator(args.repo_path, args.project_key, args.db_name, args.method,
                    args.repo_owner, args.repo_name, not args.no_fetch_pr_heads).run(args.force)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    main()
