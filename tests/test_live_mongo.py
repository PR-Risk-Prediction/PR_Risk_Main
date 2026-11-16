"""Optional smoke test against a real local MongoDB; owns all databases it writes."""

from uuid import uuid4
import sys

from pymongo import MongoClient
import pytest

from conftest import issue, pr
from SZZAnalysis.compare_szz import compare_databases
from SZZAnalysis.experiments import prepare_databases
from SZZAnalysis.szz_orchestrator import SZZOrchestrator


def test_live_mongo_both_methods(history, tmp_path, monkeypatch, request):
    if not request.config.getoption('--run-live-mongo'):
        pytest.skip('Use --run-live-mongo to test persistence against local MongoDB')
    repo, commit = history
    client = MongoClient('mongodb://localhost:27017/', serverSelectionTimeoutMS=2000)
    client.admin.command('ping')
    source = 'szz_validation_' + uuid4().hex[:16]
    owned = [source, source + '__szz', source + '__pr_szz']
    assert all(name not in client.list_database_names() for name in owned)
    monkeypatch.chdir(tmp_path)
    try:
        bad = commit('initial', {'a.py': 'a = 1\n'}, 1)
        fix = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 10)
        client[source].Issues_TEST.insert_one(issue())
        client[source].PRs_test_project.insert_many([
            pr(1, [bad]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
        outputs = prepare_databases(client, source, 'test', 'project', 'TEST', ('szz', 'pr-szz'))
        from Mapping import pr_commit_mapper as mapper
        monkeypatch.setattr(mapper, 'MONGO_CLIENT', client)
        for method, database in outputs.items():
            runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', database, method, 'test', 'project', False, client)
            manifest = runner.run()
            assert manifest['result_count'] == 1
            assert runner.run()['signature'] == manifest['signature']
            monkeypatch.setattr(sys, 'argv', ['mapper', 'test', 'project', 'TEST', database, '--identify-non-buggy'])
            mapper.main()
        report = compare_databases(client[outputs['szz']], client[outputs['pr-szz']],
                                   'test', 'project', 'TEST', tmp_path / 'comparison')
        assert report['label_disagreements'] == 0
        assert report['methods']['szz']['risky'] == 1
        assert report['methods']['pr-szz']['non_risky'] == 1
    finally:
        for database in owned:
            client.drop_database(database)
        client.close()
