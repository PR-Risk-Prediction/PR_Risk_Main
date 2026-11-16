from copy import deepcopy
import importlib
import json
import sys

import mongomock
import pytest

from conftest import issue, pr
from SZZAnalysis.compare_szz import compare_databases
from SZZAnalysis.experiments import prepare_databases
from SZZAnalysis.szz_orchestrator import SZZOrchestrator


def seed(client, repo, commit):
    bad = commit('initial defect', {'a.py': 'def calc(x):\n    return 100 / x\n'}, 1)
    fix = commit('protect zero', {'a.py': 'def calc(x):\n    return 100 / (x or 1)\n'}, 10)
    prs = [pr(1, [bad]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')]
    recent = deepcopy(prs[1])
    recent.update(pr_number=3, title='Recent feature', createdAt='2099-01-01T00:00:00Z',
                  mergedAt='2099-01-02T00:00:00Z', commits=[{'sha': 'e' * 40, 'message': 'Recent feature'}], merge_commit_sha='e' * 40)
    recent['pr_szz']['head_sha'] = 'e' * 40
    prs.append(recent)
    client.raw.Issues_TEST.insert_one(issue())
    client.raw.PRs_test_project.insert_many(prs)
    return bad, fix


def map_dataset(monkeypatch, client, name, force=False):
    from Mapping import pr_commit_mapper as mapper
    monkeypatch.setattr(mapper, 'MONGO_CLIENT', client)
    monkeypatch.setattr(sys, 'argv', ['mapper', 'test', 'project', 'TEST', name,
                                    '--identify-non-buggy'] + (['--force'] if force else []))
    mapper.main()


def test_both_methods_mapping_features_filter_and_comparison(history, tmp_path, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    bad, fix = seed(client, repo, commit)
    monkeypatch.chdir(tmp_path)
    outputs = prepare_databases(client, 'raw', 'test', 'project', 'TEST', ('szz', 'pr-szz'))
    for method, name in outputs.items():
        runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', name, method, 'test', 'project', False, client)
        first = runner.run()
        assert runner.run()['signature'] == first['signature']
        map_dataset(monkeypatch, client, name)

    assert client.raw.SZZ_TEST.count_documents({}) == 0
    assert client.raw__szz.Buggy_PRs_test_project.count_documents({}) == 0
    assert client.raw__pr_szz.Buggy_PRs_test_project.find_one()['pr_number'] == 1
    assert client.raw__pr_szz.NonBuggy_PRs_test_project.distinct('pr_number') == [2]
    assert client.raw__pr_szz.SZZ_TEST.find_one()['files'] == ['a.py']

    from FeatureExtraction import comprehensive_feature_extractor as features
    monkeypatch.setattr(features.pymongo, 'MongoClient', lambda *a, **kw: client)
    # Exercise the existing feature builder, label ingestion and persistence;
    # replace only network-bound categories with deterministic fixture metrics.
    monkeypatch.setattr(features, 'extract_source_code_metrics', lambda *a: {
        'has_python_files': True, 'src_files_count': 3, 'additions': 30, 'files_changed': 3})
    monkeypatch.setattr(features, 'extract_author_features', lambda *a: {'author_login': 'developer'})
    monkeypatch.setattr(features, 'extract_linked_issue_features', lambda *a: {})
    monkeypatch.setattr(features, 'fetch_pr_diff', lambda *a: '+value = 1')
    for name in outputs.values():
        monkeypatch.setattr(sys, 'argv', ['features', '--repo-owner', 'test', '--repo-name', 'project',
                                         '--project-key', 'TEST', '--db-name', name])
        features.main()
        documents = list(client[name].Features_test_project.find())
        assert len(documents) == 2
        assert all(doc['is_buggy'] == (doc['label'] == 'buggy') for doc in documents)
        assert sum(doc['is_buggy'] for doc in documents) == int(name.endswith('pr_szz'))
    # The filter connects at import time; the patched client keeps this offline.
    filtering = importlib.import_module('FeatureExtraction.ml_data_filter')
    monkeypatch.setattr(filtering, 'client', client)
    for name in outputs.values():
        monkeypatch.setattr(filtering, 'DB_NAME', name)
        monkeypatch.setattr(filtering, 'SOURCE_COLLECTION', 'Features_test_project')
        monkeypatch.setattr(filtering, 'TARGET_COLLECTION', 'ML_Features_test_project')
        filtering.create_ml_ready_collection()
        assert client[name].ML_Features_test_project.count_documents({}) == 2
    report = compare_databases(client.raw__szz, client.raw__pr_szz, 'test', 'project', 'TEST', tmp_path / 'report')
    assert report['label_disagreements'] == 1
    assert report['methods']['szz']['unlabeled'] == 1
    assert report['label_transitions']['non_risky -> risky'] == 1
    assert (tmp_path / 'report' / 'disagreements.csv').exists()


def test_corpus_rest_resolution_and_rejected_resolutions(history):
    repo, commit = history
    client = mongomock.MongoClient()
    accepted = issue()
    accepted['raw_data'] = {'fields': {'resolution': {'name': 'Fixed'}}}
    excluded = issue('TEST-2')
    excluded['raw_data']['Resolution'] = 'Duplicate'
    client.raw.Issues_TEST.insert_many([accepted, excluded])
    runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', 'raw', client=client)
    assert set(runner.prepare_issue_data()) == {'TEST-1'}


def test_snapshot_refuses_unowned_or_changed_data(history):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    client.raw__pr_szz.ExistingData.insert_one({'keep': True})
    with pytest.raises(RuntimeError, match='unowned'):
        prepare_databases(client, 'raw', 'test', 'project', 'TEST', ('szz', 'pr-szz'))
    assert client.raw__szz.list_collection_names() == []
    assert client.raw__pr_szz.ExistingData.count_documents({}) == 1
    prepare_databases(client, 'raw', 'test', 'project', 'TEST', ('szz',))
    client.raw.Issues_TEST.update_one({}, {'$set': {'title': 'Changed'}})
    with pytest.raises(RuntimeError, match='different corpus'):
        prepare_databases(client, 'raw', 'test', 'project', 'TEST', ('szz',))


def test_force_removes_stale_results_and_features(history, tmp_path, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    monkeypatch.chdir(tmp_path)
    outputs = prepare_databases(client, 'raw', 'test', 'project', 'TEST', ('pr-szz',))
    name = outputs['pr-szz']
    runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', name, 'pr-szz', 'test', 'project', False, client)
    runner.run()
    map_dataset(monkeypatch, client, name)
    client[name].Features_test_project.insert_one({'pr_number': 1, 'is_buggy': True})
    client[name].PRs_test_project.update_one({'pr_number': 2}, {'$set': {'title': 'No issue link'}})
    with pytest.raises(RuntimeError, match='--force'):
        runner.run()
    assert runner.run(force=True)['result_count'] == 0
    map_dataset(monkeypatch, client, name)
    assert client[name].Buggy_PRs_test_project.count_documents({}) == 0
    assert client[name].Features_test_project.count_documents({}) == 0
    assert set(client[name].NonBuggy_PRs_test_project.distinct('pr_number')) == {1, 2}


def test_method_isolation_even_with_force(history, tmp_path, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    monkeypatch.chdir(tmp_path)
    SZZOrchestrator(repo.working_tree_dir, 'TEST', 'raw', client=client).run()
    other = SZZOrchestrator(repo.working_tree_dir, 'TEST', 'raw', 'pr-szz', 'test', 'project', False, client)
    with pytest.raises(RuntimeError, match='another SZZ method'):
        other.run(force=True)


def test_failed_run_blocks_mapping(history, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    client.raw.SZZ_Runs.insert_one({'_id': 'TEST', 'method': 'pr-szz', 'status': 'failed'})
    with pytest.raises(RuntimeError, match='incomplete'):
        map_dataset(monkeypatch, client, 'raw')


def test_pipeline_routes_each_method_through_existing_stages(monkeypatch, tmp_path):
    import run_pipeline
    client = mongomock.MongoClient()
    calls = []
    monkeypatch.setattr(run_pipeline, 'MongoClient', lambda *a, **kw: client)
    monkeypatch.setattr(run_pipeline, 'clone_repo_if_not_exists', lambda *a: None)
    monkeypatch.setattr(run_pipeline, 'prepare_databases', lambda *a: {'szz': 'd__szz', 'pr-szz': 'd__pr_szz'})
    monkeypatch.setattr(run_pipeline, 'compare_databases', lambda *a: {'label_disagreements': 0})
    monkeypatch.setattr(run_pipeline, 'run_stage', lambda *args: calls.append(args))
    monkeypatch.setattr(sys, 'argv', ['pipeline', 'test', 'project', 'TEST', str(tmp_path), 'd',
                                     '--szz-method', 'both', '--skip-collection'])
    run_pipeline.main()
    assert calls[0][0] == 'SZZAnalysis/pr_data.py'
    assert [c[0] for c in calls[1:5]] == [
        'SZZAnalysis/szz_orchestrator.py', 'Mapping/pr_commit_mapper.py',
        'FeatureExtraction/comprehensive_feature_extractor.py', 'FeatureExtraction/ml_data_filter.py']
    assert [c[0] for c in calls[5:]] == [c[0] for c in calls[1:5]]
    assert all('d__szz' in c for c in calls[1:5])
    assert all('d__pr_szz' in c for c in calls[5:])


def test_forced_analyzer_startup_failure_invalidates_completed_run(history, tmp_path, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    monkeypatch.chdir(tmp_path)
    runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', 'raw', 'pr-szz', 'test', 'project', False, client)
    runner.run()
    client.raw.PRs_test_project.update_one({'pr_number': 1}, {'$unset': {'pr_szz': ''}})
    with pytest.raises(ValueError, match='enrichment'):
        runner.run(force=True)
    assert client.raw.SZZ_Runs.find_one()['status'] == 'failed'
    with pytest.raises(RuntimeError, match='incomplete'):
        map_dataset(monkeypatch, client, 'raw')


def test_missing_results_cannot_resume_as_success(history, tmp_path, monkeypatch):
    repo, commit = history
    client = mongomock.MongoClient()
    seed(client, repo, commit)
    monkeypatch.chdir(tmp_path)
    runner = SZZOrchestrator(repo.working_tree_dir, 'TEST', 'raw', 'pr-szz', 'test', 'project', False, client)
    runner.run()
    client.raw.SZZ_TEST.delete_many({})
    with pytest.raises(RuntimeError, match='do not match'):
        runner.run()
