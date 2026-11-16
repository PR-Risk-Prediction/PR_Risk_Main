from copy import deepcopy

import pytest

from conftest import issue, pr
from SZZAnalysis.pr_szz import PRSZZ
from SZZAnalysis.pr_lines import code_lines
from SZZAnalysis.pr_links import PRLinks
from SZZAnalysis.results import normalize_results
from SZZAnalysis.szz_pydriller_native_enhanced import PyDrillerNativeSZZEnhanced


def analyzer(repo, prs):
    return PRSZZ(repo.working_tree_dir, 'TEST', prs, 'test', 'project', fetch_pr_heads=False)


def test_pr_link_finds_fix_without_issue_in_commit(history):
    repo, commit = history
    commit('initial', {'a.py': 'def calc(x):\n    return x\n'}, 1)
    bad = commit('divide', {'a.py': 'def calc(x):\n    return 100 / x\n'}, 2)
    fix = commit('protect zero', {'a.py': 'def calc(x):\n    return 100 / (x or 1)\n'}, 10)
    prs = [pr(1, [bad]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')]
    rows = analyzer(repo, prs).run_szz_analysis({'TEST-1': issue()})
    assert {r['bug_introducing_commit'] for r in rows} == {bad.hexsha}
    assert rows[0]['found_by'] == 'pr_link'
    assert rows[0]['evidence'][0]['blamed_lines'][0]['original_line'] == 2
    baseline = PyDrillerNativeSZZEnhanced(repo.working_tree_dir, 'TEST', persist=False)
    assert baseline.run_szz_analysis({'TEST-1': issue()}) == []


def test_f1_skips_other_commits_inside_fixing_pr(history):
    repo, commit = history
    bad = commit('initial defect', {'a.py': 'def calc(x):\n    return 100 / x\n'}, 1)
    partial = commit('partial repair', {'a.py': 'def calc(x):\n    return 100 / int(x)\n'}, 7)
    fix = commit('TEST-1 fix', {'a.py': 'def calc(x):\n    return 100 / (int(x) or 1)\n'}, 10)
    model = analyzer(repo, [pr(1, [bad]), pr(2, [partial, fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
    rows = model.run_szz_analysis({'TEST-1': issue()})
    assert {r['bug_introducing_commit'] for r in rows} == {bad.hexsha}
    assert model.diagnostics['f1_base_changed'] == 1
    assert rows[0]['evidence'][0]['base_commit'] == bad.hexsha


def test_f2_f3_remove_unrelated_files_in_squashed_fix(history):
    repo, commit = history
    bad = commit('initial', {'a.py': 'a = 1\n', 'b.py': 'b = 1\n', 'c.py': 'c = 1\n'}, 1)
    repo.create_head('fix').checkout()
    inner_fix = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 7)
    incidental = commit('unrelated update', {'b.py': 'b = 2\n'}, 8)
    repo.heads.main.checkout()
    squash = commit('Integrate changes', {'a.py': 'a = 2\n', 'b.py': 'b = 2\n', 'c.py': 'c = 2\n'}, 10)
    model = analyzer(repo, [pr(1, [bad]), pr(2, [inner_fix, incidental], merge=squash,
                                               title='TEST-1', created='2021-01-06T00:00:00Z')])
    rows = model.run_szz_analysis({'TEST-1': issue()})
    assert [r['file_path'] for r in rows] == ['a.py']
    assert model.diagnostics['f2_files_removed'] == 1
    assert model.diagnostics['f3_files_removed'] == 1
    assert rows[0]['evidence'][0]['fixing_inner_commit'] == inner_fix.hexsha


def test_s1_respects_fix_pr_creation_before_issue(history):
    repo, commit = history
    commit('initial', {'a.py': 'value = 1\n'}, 1)
    bad = commit('change', {'a.py': 'value = 2\n'}, 4)
    fix = commit('TEST-1 fix', {'a.py': 'value = 3\n'}, 10)
    model = analyzer(repo, [pr(1, [bad]), pr(2, [fix], title='TEST-1', created='2021-01-03T00:00:00Z')])
    assert model.run_szz_analysis({'TEST-1': issue()}) == []
    assert model.diagnostics['s1_candidates_removed'] == 1


def test_s2_prefers_linked_suspect_over_newest(history):
    repo, commit = history
    first = commit('first change', {'a.py': 'a = 1\n', 'b.py': 'b = 1\n'}, 1)
    newer = commit('second change', {'b.py': 'b = 2\n'}, 2)
    fix = commit('TEST-1 fix', {'a.py': 'a = 3\n', 'b.py': 'b = 3\n'}, 10)
    model = analyzer(repo, [pr(1, [first]), pr(2, [newer]),
                           pr(3, [fix], title='TEST-1', body='Regression from #1', created='2021-01-06T00:00:00Z')])
    rows = model.run_szz_analysis({'TEST-1': issue()})
    assert {r['bug_introducing_commit'] for r in rows} == {first.hexsha}
    assert rows[0]['selection_reason'] == 'linked_pr'


def test_s3_localizes_squashed_inducing_commit(history):
    repo, commit = history
    commit('initial', {'a.py': 'a = 0\n', 'b.py': 'b = 0\n'}, 1)
    repo.create_head('feature').checkout()
    inner_bad = commit('new behavior', {'a.py': 'a = 1\n'}, 2)
    inner_other = commit('other file', {'b.py': 'b = 1\n'}, 3)
    repo.heads.main.checkout()
    squash = commit('Integrate feature', {'a.py': 'a = 1\n', 'b.py': 'b = 1\n'}, 4)
    fix = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 10)
    prs = [pr(1, [inner_bad, inner_other], merge=squash),
           pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')]
    rows = analyzer(repo, prs).run_szz_analysis({'TEST-1': issue()})
    assert rows[0]['bug_introducing_commit'] == squash.hexsha
    assert rows[0]['evidence'][0]['introducing_inner_commits'] == [inner_bad.hexsha]


def test_added_only_fix_blames_existing_method(history):
    repo, commit = history
    bad = commit('initial', {'a.py': 'def calc(x):\n    return 100 / x\n'}, 1)
    fix = commit('TEST-1 fix', {'a.py': 'def calc(x):\n    if not x:\n        return 0\n    return 100 / x\n'}, 10)
    rows = analyzer(repo, [pr(1, [bad]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')]).run_szz_analysis({'TEST-1': issue()})
    assert rows[0]['bug_introducing_commit'] == bad.hexsha
    assert rows[0]['evidence'][0]['methods']


def test_comments_imports_and_formatting_do_not_create_suspects(history):
    repo, commit = history
    first = commit('initial', {'a.py': 'import os\n# comment\nvalue = 1\n'}, 1)
    fix = commit('TEST-1 fix', {'a.py': 'import sys\n# different\nvalue  =  1\n'}, 10)
    rows = analyzer(repo, [pr(1, [first]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')]).run_szz_analysis({'TEST-1': issue()})
    assert rows == []
    assert code_lines('value = "a b"\n', 'a.py') != code_lines('value = "ab"\n', 'a.py')


def test_rebase_reconstruction(history):
    repo, commit = history
    commit('initial', {'a.py': 'a = 1\n', 'b.py': 'b = 1\n'}, 1)
    repo.create_head('fix').checkout()
    inner_a = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 7)
    inner_b = commit('finish', {'b.py': 'b = 2\n'}, 8)
    repo.heads.main.checkout()
    rebased_a = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 9)
    rebased_b = commit('finish', {'b.py': 'b = 2\n'}, 10)
    model = analyzer(repo, [pr(2, [inner_a, inner_b], merge=rebased_b, title='TEST-1', created='2021-01-06T00:00:00Z')])
    data = model.reconstruct(2)
    assert data['strategy'] == 'rebase'
    assert data['mapping'] == {inner_a.hexsha: rebased_a.hexsha, inner_b.hexsha: rebased_b.hexsha}


def test_squash_reconstruction_allows_repeated_inner_message(history):
    repo, commit = history
    commit('initial', {'a.py': 'a = 1\n'}, 1)
    repo.create_head('fix').checkout()
    inner_a = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 7)
    inner_b = commit('TEST-1 fix', {'a.py': 'a = 3\n'}, 8)
    repo.heads.main.checkout()
    squash = commit('TEST-1 fix', {'a.py': 'a = 3\n'}, 10)
    model = analyzer(repo, [pr(2, [inner_a, inner_b], merge=squash,
                                 title='TEST-1', created='2021-01-06T00:00:00Z')])
    data = model.reconstruct(2)
    assert data['strategy'] == 'squash'
    assert data['mapping'] == {inner_a.hexsha: squash.hexsha, inner_b.hexsha: squash.hexsha}


def test_requires_enrichment_and_missing_inner_history_fails(history):
    repo, commit = history
    first = commit('initial', {'a.py': 'a = 1\n'}, 1)
    document = pr(1, [first])
    document['pr_szz'] = {}
    with pytest.raises(ValueError, match='enrichment'):
        analyzer(repo, [document])
    document = pr(1, [first])
    document['commits'][0]['sha'] = 'f' * 40
    document['pr_szz']['head_sha'] = 'f' * 40
    with pytest.raises(RuntimeError, match='unavailable inner'):
        analyzer(repo, [document]).reconstruct(1)


def test_links_keep_jira_and_github_namespaces_separate(history):
    repo, commit = history
    first = commit('initial', {'a.py': 'a = 1\n'}, 1)
    prs = {1: pr(1, [first], title='Fix #123'), 2: pr(2, [first], title='Fix TEST-123'),
           3: pr(3, [first], body='other/project#123 https://github.com/other/project/pull/123'),
           4: pr(4, [first], body='Follow up #2')}
    links = PRLinks('TEST', 'test', 'project', prs, {'TEST-123': issue('TEST-123')})
    assert links.linked_prs('TEST-123') == {2, 4}
    assert not links.edges['github:3']


def test_normalization_preserves_multiple_files_and_issues():
    rows = [{'bug_introducing_commit': 'a', 'bug_fixing_commit': 'b', 'issue_keys': ['TEST-1', 'TEST-2'],
             'file_path': path} for path in ['a.py', 'b.py']]
    normalized = normalize_results(rows, 'pr-szz')
    assert len(normalized) == 2
    assert all(row['files'] == ['a.py', 'b.py'] for row in normalized)
    assert all(row['szz_method'] == 'pr-szz' for row in normalized)


def test_large_fix_is_reported_and_skipped(history):
    repo, commit = history
    first = commit('initial', {'a.py': 'a = 1\nb = 1\n'}, 1)
    fix = commit('TEST-1 fix', {'a.py': 'a = 2\nb = 2\n'}, 10)
    model = analyzer(repo, [pr(1, [first]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
    model.max_lines = 1
    assert model.run_szz_analysis({'TEST-1': issue()}) == []
    assert len(model.diagnostics['large_fixes_skipped']) == 1


def test_true_merge_reconstructs_and_traces_branch_history(history):
    repo, commit = history
    bad = commit('initial defect', {'a.py': 'a = 1\n'}, 1)
    repo.create_head('fix').checkout()
    inner = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 7)
    repo.heads.main.checkout()
    commit('parallel development', {'b.py': 'b = 1\n'}, 8)
    with repo.git.custom_environment(GIT_AUTHOR_NAME='Tester', GIT_AUTHOR_EMAIL='test@example.invalid',
                                    GIT_COMMITTER_NAME='Tester', GIT_COMMITTER_EMAIL='test@example.invalid',
                                    GIT_AUTHOR_DATE='2021-01-10T12:00:00+0000',
                                    GIT_COMMITTER_DATE='2021-01-10T12:00:00+0000'):
        repo.git.merge('fix', no_ff=True, m='Merge fix')
    model = analyzer(repo, [pr(1, [bad]), pr(2, [inner], merge=repo.head.commit,
                                               title='TEST-1', created='2021-01-06T00:00:00Z')])
    assert model.reconstruct(2)['strategy'] == 'merge'
    assert model.run_szz_analysis({'TEST-1': issue()})[0]['bug_introducing_commit'] == bad.hexsha


def test_pure_rename_does_not_label_original_code(history):
    repo, commit = history
    initial = commit('initial', {'a.py': 'def calc(x):\n    return x\n'}, 1)
    repo.git.mv('a.py', 'b.py')
    fix = commit('TEST-1 fix rename', {'b.py': 'def calc(x):\n    return x\n'}, 10)
    model = analyzer(repo, [pr(1, [initial]), pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
    assert model.run_szz_analysis({'TEST-1': issue()}) == []


def test_rebased_inducing_commit_maps_to_original_pr(history):
    repo, commit = history
    commit('initial', {'a.py': 'a = 0\n', 'b.py': 'b = 0\n'}, 1)
    repo.create_head('feature').checkout()
    inner_bad = commit('feature behavior', {'a.py': 'a = 1\n'}, 2)
    inner_other = commit('other behavior', {'b.py': 'b = 1\n'}, 3)
    repo.heads.main.checkout()
    rebased_bad = commit('feature behavior', {'a.py': 'a = 1\n'}, 3)
    rebased_other = commit('other behavior', {'b.py': 'b = 1\n'}, 4)
    fix = commit('TEST-1 fix', {'a.py': 'a = 2\n'}, 10)
    model = analyzer(repo, [pr(1, [inner_bad, inner_other], merge=rebased_other),
                           pr(2, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
    rows = model.run_szz_analysis({'TEST-1': issue()})
    assert rows[0]['bug_introducing_commit'] == rebased_bad.hexsha
    assert rows[0]['introducing_pr_number'] == 1
    assert rows[0]['evidence'][0]['introducing_inner_commits'] == [inner_bad.hexsha]


def test_all_suspects_variant_keeps_multiple_eligible_commits(history):
    repo, commit = history
    first = commit('first', {'a.py': 'a = 0\n', 'b.py': 'b = 0\n'}, 1)
    second = commit('second', {'b.py': 'b = 1\n'}, 2)
    fix = commit('TEST-1 fix', {'a.py': 'a = 2\n', 'b.py': 'b = 2\n'}, 10)
    model = analyzer(repo, [pr(1, [first]), pr(2, [second]),
                           pr(3, [fix], title='TEST-1', created='2021-01-06T00:00:00Z')])
    model.selection = 'all'
    assert {r['bug_introducing_commit'] for r in model.run_szz_analysis({'TEST-1': issue()})} == {first.hexsha, second.hexsha}


def test_baseline_keeps_each_issue_link_for_a_shared_fix(history):
    repo, commit = history
    bad = commit('initial', {'a.py': 'a = 1\n'}, 1)
    commit('TEST-1 TEST-2 fix', {'a.py': 'a = 2\n'}, 10)
    baseline = PyDrillerNativeSZZEnhanced(repo.working_tree_dir, 'TEST', persist=False)
    rows = normalize_results(baseline.run_szz_analysis({'TEST-1': issue(), 'TEST-2': issue('TEST-2')}), 'szz')
    assert {row['issue_key'] for row in rows} == {'TEST-1', 'TEST-2'}
    assert {row['bug_introducing_commit'] for row in rows} == {bad.hexsha}


def test_stale_or_truncated_metadata_requires_enrichment(history):
    repo, commit = history
    first = commit('initial', {'a.py': 'a = 1\n'}, 1)
    document = pr(1, [first])
    document['updatedAt'] = '2022-01-01T00:00:00Z'
    with pytest.raises(ValueError, match='enrichment'):
        analyzer(repo, [document])
    document = pr(1, [first])
    document['pr_szz']['commit_count'] = 2
    with pytest.raises(ValueError, match='enrichment'):
        analyzer(repo, [document])
