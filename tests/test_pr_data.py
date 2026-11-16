from itertools import cycle
from unittest.mock import Mock

import mongomock
import pytest

from SZZAnalysis.pr_data import PRDataCollector


def test_rest_pagination_reads_all_pages():
    collector = PRDataCollector('test', 'project', mongomock.MongoClient().db.prs)
    collector.request = Mock(side_effect=[list(range(100)), [100, 101]])
    assert collector.pages('/pulls/1/commits') == list(range(102))
    assert collector.request.call_args_list[1].args[1]['page'] == 2


def test_more_than_250_commits_uses_graphql_pagination():
    collector = PRDataCollector('test', 'project', mongomock.MongoClient().db.prs)
    def page(start, end, has_next, cursor):
        return {'data': {'repository': {'pullRequest': {'commits': {
            'nodes': [{'commit': {'oid': str(i), 'message': f'commit {i}', 'author': None}}
                      for i in range(start, end)],
            'pageInfo': {'hasNextPage': has_next, 'endCursor': cursor}}}}}}
    collector.request = Mock(side_effect=[page(0, 100, True, 'a'), page(100, 200, True, 'b'), page(200, 251, False, 'c')])
    commits = collector.commits(7, 251)
    assert len(commits) == 251
    assert collector.request.call_args_list[1].kwargs['graphql']['variables']['cursor'] == 'a'
    assert commits[-1]['commit']['message'] == 'commit 250'


@pytest.fixture
def collector():
    collection = mongomock.MongoClient().db.prs
    collection.insert_one({'pr_number': 1, 'state': 'MERGED', 'updatedAt': '2021-01-01'})
    collector = PRDataCollector('test', 'project', collection, batch_size=0)
    collector.request = Mock(return_value={
        'commits': 1, 'changed_files': 1, 'head': {'sha': 'head'}, 'base': {'sha': 'base'},
        'title': 'TEST-1', 'body': 'fix', 'merge_commit_sha': 'merged'})
    commit = {'sha': 'head', 'commit': {'message': 'fix TEST-1', 'author': None}}
    collector.pages = Mock(side_effect=lambda path: [commit] if path.endswith('/commits') else
                           [{'filename': 'a.py'}] if path.endswith('/files') else [])
    return collector


def test_enrichment_preserves_schema_and_resumes(collector):
    collector.enrich()
    document = collector.collection.find_one()
    assert document['commits'][0]['sha'] == 'head'
    assert document['pr_szz']['head_sha'] == 'head'
    assert document['merge_commit_sha'] == 'merged'
    assert document['pr_szz']['version'] == 1
    assert collector.pages.call_count == 6
    collector.enrich()
    assert collector.pages.call_count == 6
    # The old basic collector may have replaced commits without messages.
    collector.collection.update_one({}, {'$set': {'commits': [{'sha': 'head'}]}})
    collector.enrich()
    assert collector.pages.call_count == 12


def test_truncated_commits_do_not_mark_metadata_complete(collector):
    collector.request.return_value['commits'] = 2
    with pytest.raises(RuntimeError, match='truncated'):
        collector.enrich()
    assert 'pr_szz' not in collector.collection.find_one()


def test_discussion_failure_leaves_pr_unenriched(collector):
    pages = collector.pages.side_effect
    def failing_pages(path):
        if path.endswith('/reviews'):
            raise RuntimeError('API unavailable')
        return pages(path)
    collector.pages.side_effect = failing_pages
    with pytest.raises(RuntimeError, match='unavailable'):
        collector.enrich()
    assert 'pr_szz' not in collector.collection.find_one()


def graphql_pr():
    def connection(nodes, count=False):
        result = {'nodes': nodes, 'pageInfo': {'hasNextPage': False}}
        if count:
            result['totalCount'] = len(nodes)
        return result
    return {
        'title': 'TEST-1', 'body': 'fix', 'headRefOid': 'head', 'baseRefOid': 'base',
        'mergeCommit': {'oid': 'merged'}, 'assignees': connection([{'login': 'developer'}]),
        'commits': connection([{'commit': {'oid': 'head', 'message': 'fix TEST-1', 'author': None}}], True),
        'files': connection([{'path': 'a.py'}], True),
        'comments': connection([{'body': 'issue discussion'}]),
        'reviews': connection([{'body': 'review body', 'comments': connection([{'body': 'line discussion'}])}]),
        'timelineItems': connection([{'source': {'url': 'https://github.com/test/project/pull/2'}}]),
    }


def test_graphql_batch_keeps_discussions_and_schema(collector):
    collector.batch_size = 10
    collector.request.return_value = {'data': {'repository': {'p0': graphql_pr()}}}
    collector.enrich()
    document = collector.collection.find_one()
    assert document['commits'][0]['message'] == 'fix TEST-1'
    assert document['pr_szz']['comments'] == [
        {'body': 'issue discussion'}, {'body': 'review body'}, {'body': 'line discussion'}]
    assert document['pr_szz']['linked_items'] == ['https://github.com/test/project/pull/2']
    assert document['pr_szz']['assignees'] == ['developer']
    assert collector.pages.call_count == 0


def test_paginated_nested_review_falls_back_to_complete_rest_data(collector):
    collector.batch_size = 10
    payload = graphql_pr()
    payload['reviews']['nodes'][0]['comments']['pageInfo']['hasNextPage'] = True
    rest_detail = collector.request.return_value
    collector.request.side_effect = [{'data': {'repository': {'p0': payload}}}, rest_detail]
    collector.enrich()
    assert collector.pages.call_count == 6
    assert collector.collection.find_one()['pr_szz']['version'] == 1


def test_rate_limited_token_rotates_without_abandoning_run(collector):
    collector.tokens = cycle(['first', 'second'])
    collector.token_values = ['first', 'second']
    limited = Mock(status_code=403, headers={'X-RateLimit-Remaining': '0', 'X-RateLimit-Reset': '9999999999'})
    success = Mock(status_code=200, headers={})
    success.json.return_value = {'ok': True}
    collector.session = Mock()
    collector.session.get.side_effect = [limited, success]
    # Restore the real request method replaced by the fixture.
    assert PRDataCollector.request(collector, '/pulls/1') == {'ok': True}
    assert collector.session.get.call_count == 2
    assert 'first' in collector.token_reset
