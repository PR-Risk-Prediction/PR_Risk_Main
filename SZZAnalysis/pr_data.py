"""Collect the discussion and complete commit lists needed by PR-SZZ."""

import argparse
from concurrent.futures import ThreadPoolExecutor, as_completed
from itertools import cycle
import logging
import os
from pathlib import Path
import sys
import time
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import requests
from dotenv import load_dotenv
from pymongo import MongoClient
from config.config_loader import format_collection, get_mongo_connection_string

logger = logging.getLogger(__name__)
DATA_VERSION = 1


def has_complete_pr_data(pr):
    metadata = pr.get('pr_szz', {})
    commits = pr.get('commits') or []
    return (metadata.get('version') == DATA_VERSION and
            metadata.get('source_updated_at') == pr.get('updatedAt') and
            bool(commits) and metadata.get('commit_count') == len(commits) and
            metadata.get('head_sha') == commits[-1].get('sha') and
            all('message' in commit for commit in commits))


class PRDataCollector:
    def __init__(self, owner, repo, collection, session=None, batch_size=10):
        load_dotenv()
        tokens = [t.strip() for t in os.getenv('GITHUB_TOKENS', '').split(',') if t.strip()]
        tokens += [value for key, value in os.environ.items()
                   if key.startswith('GITHUB_TOKEN') and key != 'GITHUB_TOKENS' and value]
        self.token_values = list(dict.fromkeys(tokens)) or [None]
        self.tokens = cycle(self.token_values)
        self.token_reset = {}
        self.batch_size = batch_size if tokens else 0
        self.owner, self.repo_name = owner, repo
        self.base = f'https://api.github.com/repos/{owner}/{repo}'
        self.collection = collection
        self.session = session
        self.local = threading.local()

    def http_session(self):
        if self.session is not None:
            return self.session
        if not hasattr(self.local, 'session'):
            self.local.session = requests.Session()
        return self.local.session

    def available_token(self):
        while True:
            for _ in self.token_values:
                token = next(self.tokens)
                if self.token_reset.get(token, 0) <= time.time():
                    return token
            delay = max(1, min(self.token_reset.values()) - time.time())
            logger.info('GitHub quota exhausted; waiting %.0f seconds for quota renewal', delay)
            time.sleep(min(delay, 30))

    def request(self, path, params=None, graphql=None):
        attempt = 0
        while attempt < 6:
            token = self.available_token()
            headers = {'Accept': 'application/vnd.github+json', 'X-GitHub-Api-Version': '2022-11-28'}
            if token:
                headers['Authorization'] = f'Bearer {token}'
            if graphql:
                response = self.http_session().post('https://api.github.com/graphql', json=graphql, headers=headers, timeout=60)
            else:
                response = self.http_session().get(self.base + path, params=params, headers=headers, timeout=60)
            if response.status_code == 403 and response.headers.get('X-RateLimit-Remaining') == '0':
                self.token_reset[token] = max(time.time() + 1, float(response.headers.get('X-RateLimit-Reset', time.time() + 60)))
                continue
            if response.status_code in (429, 500, 502, 503, 504) or (
                    response.status_code == 403 and (
                        response.headers.get('X-RateLimit-Remaining') == '0' or 'Retry-After' in response.headers)):
                time.sleep(min(2 ** attempt, 30))
                attempt += 1
                continue
            response.raise_for_status()
            data = response.json()
            if graphql and data.get('errors'):
                if all(error.get('type') == 'RATE_LIMITED' for error in data['errors']):
                    self.token_reset[token] = time.time() + 60
                    continue
                raise RuntimeError(f'GitHub GraphQL error while collecting {path}: {data["errors"]}')
            return data
        raise RuntimeError(f'GitHub retries exhausted for {path}; enrichment can be resumed')

    def pages(self, path):
        result = []
        page = 1
        while True:
            items = self.request(path, {'per_page': 100, 'page': page})
            if not isinstance(items, list):
                raise RuntimeError(f'Expected a paginated GitHub list at {path}')
            result.extend(items)
            if len(items) < 100:
                return result
            page += 1

    def commits(self, number, expected):
        if expected <= 250:
            return self.pages(f'/pulls/{number}/commits')
        # REST caps this endpoint at 250 commits even when pagination is used.
        owner, name = self.base.rsplit('/', 2)[-2:]
        query = '''query($owner: String!, $name: String!, $number: Int!, $cursor: String) {
          repository(owner: $owner, name: $name) {
            pullRequest(number: $number) {
              commits(first: 100, after: $cursor) {
                nodes { commit { oid message author { name email date } } }
                pageInfo { hasNextPage endCursor }
              }
            }
          }
        }'''
        cursor, result = None, []
        while True:
            response = self.request(f'/pulls/{number}/commits', graphql={
                'query': query, 'variables': {'owner': owner, 'name': name, 'number': number, 'cursor': cursor}})
            connection = response['data']['repository']['pullRequest']['commits']
            for node in connection['nodes']:
                commit = node['commit']
                result.append({'sha': commit['oid'], 'commit': {
                    'message': commit['message'], 'author': commit['author']}})
            if not connection['pageInfo']['hasNextPage']:
                return result
            next_cursor = connection['pageInfo']['endCursor']
            if not next_cursor or next_cursor == cursor:
                raise RuntimeError(f'PR #{number}: GitHub commit pagination did not advance')
            cursor = next_cursor

    def store_pr(self, pr, detail, commits, files, comments, linked_items):
        if len(commits) != detail['commits'] or len(files) != detail['changed_files']:
            raise RuntimeError(f'PR #{pr["pr_number"]}: GitHub returned a truncated commit/file list; refusing incomplete labels')
        metadata = {
                'version': DATA_VERSION, 'source_updated_at': pr.get('updatedAt'),
                'commit_count': len(commits),
                'head_sha': detail['head']['sha'], 'base_sha': detail['base']['sha'],
                'assignees': [a['login'] for a in detail.get('assignees', [])],
                'files': [{'filename': f['filename'], 'previous_filename': f.get('previous_filename')}
                          for f in files],
                'comments': [{'body': c.get('body') or ''} for c in comments],
                'linked_items': linked_items,
            }
        # Preserve the schema used by the mapper and feature extractor.
        normalized = [{
                'sha': c['sha'], 'message': c['commit']['message'],
                'author_name': (c['commit'].get('author') or {}).get('name'),
                'author_email': (c['commit'].get('author') or {}).get('email'),
                'date': (c['commit'].get('author') or {}).get('date'),
            } for c in commits]
        self.collection.update_one({'pr_number': pr['pr_number']}, {'$set': {
                'pr_szz': metadata, 'commits': normalized,
                'title': detail['title'], 'body': detail.get('body') or '',
                'merge_commit_sha': detail['merge_commit_sha'],
            }})

    def enrich_rest(self, pr):
        number = pr['pr_number']
        path = f'/pulls/{number}'
        detail = self.request(path)
        commits = self.commits(number, detail['commits'])
        files = self.pages(path + '/files')
        if len(commits) != detail['commits'] or len(files) != detail['changed_files']:
            raise RuntimeError(f'PR #{number}: GitHub returned a truncated commit/file list; refusing incomplete labels')
        comments = self.pages(f'/issues/{number}/comments')
        reviews = self.pages(path + '/reviews')
        review_comments = self.pages(path + '/comments')
        timeline = self.pages(f'/issues/{number}/timeline')
        linked = [event.get('source', {}).get('issue', {}).get('html_url')
                  for event in timeline if event.get('event') == 'cross-referenced']
        self.store_pr(pr, detail, commits, files, comments + reviews + review_comments, linked)

    def enrich_batch(self, batch):
        fragment = '''fragment PRData on PullRequest {
          title body headRefOid baseRefOid mergeCommit { oid }
          assignees(first: 20) { nodes { login } pageInfo { hasNextPage } }
          commits(first: 100) {
            totalCount nodes { commit { oid message author { name email date } } }
            pageInfo { hasNextPage }
          }
          files(first: 100) { totalCount nodes { path } pageInfo { hasNextPage } }
          comments(first: 100) { nodes { body } pageInfo { hasNextPage } }
          reviews(first: 20) {
            nodes { body comments(first: 20) { nodes { body } pageInfo { hasNextPage } } }
            pageInfo { hasNextPage }
          }
          timelineItems(first: 100, itemTypes: [CROSS_REFERENCED_EVENT]) {
            nodes { ... on CrossReferencedEvent {
              source { ... on Issue { url } ... on PullRequest { url } }
            } }
            pageInfo { hasNextPage }
          }
        }'''
        selections = ' '.join(f'p{i}: pullRequest(number: {int(pr["pr_number"])}) {{ ...PRData }}'
                              for i, pr in enumerate(batch))
        query = ('query($owner: String!, $name: String!) { repository(owner: $owner, name: $name) { '
                 + selections + ' } } ' + fragment)
        response = self.request('/pulls/batch', graphql={
            'query': query, 'variables': {'owner': self.owner, 'name': self.repo_name}})
        repository = response['data']['repository']
        for index, pr in enumerate(batch):
            data = repository.get(f'p{index}')
            if not data:
                raise RuntimeError(f'GitHub returned no metadata for PR #{pr["pr_number"]}')
            connections = [data.get(name) for name in ('assignees', 'commits', 'files', 'comments', 'reviews', 'timelineItems')]
            connections += [review['comments'] for review in (data.get('reviews') or {}).get('nodes', [])]
            if any(connection is None or connection['pageInfo']['hasNextPage'] for connection in connections):
                self.enrich_rest(pr)
                continue
            detail = {'title': data['title'], 'body': data['body'],
                      'head': {'sha': data['headRefOid']}, 'base': {'sha': data['baseRefOid']},
                      'merge_commit_sha': (data['mergeCommit'] or {}).get('oid'),
                      'assignees': data['assignees']['nodes'],
                      'commits': data['commits']['totalCount'], 'changed_files': data['files']['totalCount']}
            commits = [{'sha': node['commit']['oid'], 'commit': {
                'message': node['commit']['message'], 'author': node['commit']['author']}}
                       for node in data['commits']['nodes']]
            files = [{'filename': node['path']} for node in data['files']['nodes']]
            comments = list(data['comments']['nodes'])
            for review in data['reviews']['nodes']:
                comments.append({'body': review['body']})
                comments.extend(review['comments']['nodes'])
            links = [(event.get('source') or {}).get('url') for event in data['timelineItems']['nodes']]
            self.store_pr(pr, detail, commits, files, comments, links)

    def enrich(self, force=False, workers=4):
        pending = [pr for pr in self.collection.find({'state': 'MERGED'}).sort('pr_number', 1)
                   if force or not has_complete_pr_data(pr)]
        logger.info('PR-SZZ enrichment: %d PRs pending, batch size %d', len(pending), self.batch_size)
        size = self.batch_size or 1
        def collect(batch):
            if self.batch_size:
                self.enrich_batch(batch)
            else:
                self.enrich_rest(batch[0])
            return len(batch), batch[-1]['pr_number']
        completed = 0
        with ThreadPoolExecutor(max_workers=workers) as pool:
            futures = [pool.submit(collect, pending[start:start + size]) for start in range(0, len(pending), size)]
            try:
                for future in as_completed(futures):
                    count, number = future.result()
                    completed += count
                    if completed % 50 == 0 or completed == len(pending):
                        logger.info('Enriched %d/%d PRs; latest completed batch ends at #%d', completed, len(pending), number)
            except BaseException:
                for future in futures:
                    future.cancel()
                raise
        logger.info('PR-SZZ enrichment complete: %d PRs updated', len(pending))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo_owner')
    parser.add_argument('repo_name')
    parser.add_argument('db_name')
    parser.add_argument('--force', action='store_true')
    args = parser.parse_args()
    with MongoClient(get_mongo_connection_string('mongodb://localhost:27017/')) as client:
        collection = client[args.db_name][format_collection('prs', owner=args.repo_owner, repo=args.repo_name)]
        PRDataCollector(args.repo_owner, args.repo_name, collection).enrich(args.force)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    main()
