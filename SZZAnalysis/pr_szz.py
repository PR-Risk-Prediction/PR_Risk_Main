"""PR-aware SZZ adapted from Bludau and Pretschner (SANER 2022), Section III.

See SZZAnalysis/README.md for the implemented filters, selection rules, and
differences from the paper's experimental tooling and multi-ITS corpus.
"""

from collections import defaultdict
from difflib import SequenceMatcher
from functools import lru_cache
import logging
import re

from git import Repo
from pydriller.domain.commit import ModifiedFile

from config.config_loader import get
from SZZAnalysis.pr_data import has_complete_pr_data
from SZZAnalysis.pr_lines import blame_lines, code_lines, selected_lines
from SZZAnalysis.pr_links import PRLinks
from SZZAnalysis.results import utc_date
from SZZAnalysis.szz_pydriller_native_enhanced import PyDrillerNativeSZZEnhanced

logger = logging.getLogger(__name__)


class PRSZZ(PyDrillerNativeSZZEnhanced):
    def __init__(self, repo_path, project_key, prs, owner, repo_name, fetch_pr_heads=True):
        super().__init__(repo_path, project_key, persist=False)
        self.repo = Repo(self.repo_path)
        self.owner, self.repo_name = owner, repo_name
        self.fetch_pr_heads = fetch_pr_heads
        self.history = {commit.hexsha for commit in self.repo.iter_commits('HEAD')}
        self.prs = {pr['pr_number']: pr for pr in prs if pr.get('state') == 'MERGED'}
        if not self.prs:
            raise ValueError('PR-SZZ requires collected merged PRs')
        self.commit_prs = defaultdict(set)
        self.message_prs = defaultdict(set)
        for number, pr in self.prs.items():
            if not has_complete_pr_data(pr):
                raise ValueError(f'PR #{number} needs PR-SZZ enrichment; run SZZAnalysis/pr_data.py first')
            if not pr.get('commits') or not utc_date(pr.get('createdAt')):
                raise ValueError(f'PR #{number} is missing commits or its creation date')
            for sha in [pr.get('merge_commit_sha')] + [c['sha'] for c in pr['commits']]:
                if sha and pr.get('merge_commit_sha') in self.history:
                    self.commit_prs[sha].add(number)
            for inner in pr['commits']:
                if inner.get('message') and pr.get('merge_commit_sha') in self.history:
                    self.message_prs[inner['message'].strip()].add(number)
        self.diagnostics = {
            'issues_with_fixes': 0, 'f1_base_changed': 0, 'f2_files_removed': 0,
            'f3_files_removed': 0, 's1_candidates_removed': 0,
            's2_linked_selections': 0, 's3_inner_localizations': 0,
            'large_fixes_skipped': [], 'unsupported_files': [],
            'unmapped_issues': [],
            'outside_head_prs': sorted(n for n, p in self.prs.items() if p.get('merge_commit_sha') not in self.history),
            'errors': [],
        }
        self.max_files = int(get('pr_szz.max_changed_files', 50))
        self.max_lines = int(get('pr_szz.max_changed_lines', 1000))
        self.selection = get('pr_szz.selection', 'selected')
        if self.max_files <= 0 or self.max_lines <= 0 or self.selection not in ('all', 'selected'):
            raise ValueError('Invalid pr_szz thresholds or selection setting')

    @lru_cache(maxsize=4096)
    def commit(self, sha):
        return self.repo.commit(sha)

    def pr_for_commit(self, sha):
        numbers = self.commit_prs.get(sha, set())
        if not numbers:
            for number in self.message_prs.get(self.commit(sha).message.strip(), set()):
                self.reconstruct(number)
            numbers = self.commit_prs.get(sha, set())
        if not numbers:
            return None
        # A commit may subsequently be included by a backport or integration PR.
        return min(numbers, key=lambda n: (utc_date(self.prs[n].get('mergedAt')) or
                                          utc_date(self.prs[n]['createdAt']), n))

    @lru_cache(maxsize=None)
    def reconstruct(self, number):
        pr = self.prs[number]
        end_sha = pr.get('merge_commit_sha')
        if end_sha not in self.history:
            return None
        end = self.commit(end_sha)
        inner_shas = [item['sha'] for item in pr['commits']]
        missing = []
        for sha in inner_shas:
            try:
                self.commit(sha)
            except (ValueError, KeyError):
                missing.append(sha)
        if missing:
            if not self.fetch_pr_heads:
                raise RuntimeError(f'PR #{number} has unavailable inner commits; allow PR-head fetching or fetch them locally')
            logger.info('Fetching inner history for PR #%d', number)
            self.repo.git.fetch(f'https://github.com/{self.owner}/{self.repo_name}.git',
                                f'+refs/pull/{number}/head:refs/pr-szz/{number}/head')
        inner = [self.commit(sha) for sha in inner_shas]
        mapping = {sha: sha for sha in inner_shas if sha in self.history}
        if len(mapping) == len(inner_shas):
            strategy = 'merge' if len(end.parents) > 1 else 'fast-forward'
        elif len(end.parents) == 1:
            # Rebased commits preserve messages, but receive new object IDs.
            window = list(self.repo.iter_commits(end_sha, first_parent=True, max_count=len(inner) + 1))
            messages = defaultdict(list)
            for candidate in window:
                messages[candidate.message.strip()].append(candidate.hexsha)
            proposed = {}
            for original in inner:
                matches = messages[original.message.strip()]
                if len(matches) == 1:
                    proposed[original.hexsha] = matches[0]
            proposed_targets = set(proposed.values())
            if (not mapping and len(proposed) == len(inner) and
                    proposed_targets == {end_sha}):
                # GitHub squash commits commonly reuse the message of every
                # inner revision. Repeated message matches to the integration
                # commit are therefore positive squash evidence, not a
                # partially reconstructed rebase.
                mapping, strategy = {sha: end_sha for sha in inner_shas}, 'squash'
            elif len(proposed) == len(inner) and len(proposed_targets) == len(inner):
                mapping, strategy = proposed, 'rebase'
            elif not mapping and len(inner) > 1:
                # A squash maps all inner commits to one integration commit.
                # Partial rebase matches are ambiguous and must not be guessed.
                if proposed:
                    raise RuntimeError(f'PR #{number}: ambiguous squash/rebase reconstruction')
                mapping, strategy = {sha: end_sha for sha in inner_shas}, 'squash'
            elif len(inner) == 1:
                mapping, strategy = {inner_shas[0]: end_sha}, 'squash'
            else:
                raise RuntimeError(f'PR #{number}: incomplete inner-to-VCS mapping')
        else:
            raise RuntimeError(f'PR #{number}: inner commits are not in the merged history')
        for mapped in mapping.values():
            self.commit_prs[mapped].add(number)
        return {'inner': inner, 'mapping': mapping, 'strategy': strategy, 'end': end}

    def commit_score(self, commit, issue_key, issue):
        message = commit.message or ''
        score = int(bool(re.search(rf'\b{re.escape(issue_key)}\b', message, re.I)))
        score += int(bool(re.search(r'\b(?:fix(?:e[ds])?|resolv(?:e[ds]?|ing)|clos(?:e[ds]?|ing))\b', message, re.I)))
        summary = (issue.get('title') or '').strip().lower()
        score += int(bool(summary and summary in message.lower()))
        assignee = (issue.get('assignee') or '').strip().lower()
        score += int(bool(assignee and assignee in (commit.author.name or '').lower()))
        return score

    def select_fixing_pr(self, issue_key, issue, candidates):
        created, resolved = utc_date(issue.get('created')), utc_date(issue.get('resolutiondate'))
        def distance(number, field, target):
            date = utc_date(self.prs[number].get(field))
            return abs((date - target).total_seconds()) if date and target else float('inf')
        nearest_created = min(distance(n, 'createdAt', created) for n in candidates)
        nearest_closed = min(distance(n, 'mergedAt', resolved) for n in candidates)
        def rank(number):
            pr = self.prs[number]
            node = self.links.pr_node(number)
            score = int(issue_key in self.links.edges[node]) + int(node in self.links.edges[issue_key])
            assignee = (issue.get('assignee') or '').casefold()
            score += int(bool(assignee and assignee in {
                name.casefold() for name in pr['pr_szz'].get('assignees', [])}))
            opened, closed = distance(number, 'createdAt', created), distance(number, 'mergedAt', resolved)
            score += int(opened != float('inf') and opened == nearest_created)
            score += int(closed != float('inf') and closed == nearest_closed)
            return score, -closed, -opened, -number
        return max(candidates, key=rank)

    def find_fixes(self, issues):
        self.links = PRLinks(self.project_key, self.owner, self.repo_name, self.prs, issues)
        fallback = None
        fixes = {}
        for key, issue in sorted(issues.items()):
            candidates = self.links.linked_prs(key)
            candidates = {n for n in candidates if self.prs[n].get('merge_commit_sha') in self.history}
            number = self.select_fixing_pr(key, issue, candidates) if candidates else None
            data = self.reconstruct(number) if number is not None else None
            if data:
                commits = [self.commit(sha) for sha in sorted(set(data['mapping'].values()))]
                source = 'pr_link'
            else:
                if fallback is None:
                    fallback = self.find_bug_fixing_commits(set(issues))
                commits = [self.commit(row['hash']) for row in fallback.get(key, [])]
                source = 'commit_message'
            if not commits:
                self.diagnostics['unmapped_issues'].append(key)
                continue
            chosen = max(commits, key=lambda c: (self.commit_score(c, key, issue), c.committed_datetime, c.hexsha))
            if number is None:
                number = self.pr_for_commit(chosen.hexsha)
                if number is not None:
                    data = self.reconstruct(number)
            fixes[key] = {'commit': chosen, 'pr_number': number, 'pr_data': data, 'found_by': source}
        self.diagnostics['issues_with_fixes'] = len(fixes)
        self.fixing_links = {key: [{'hash': fix['commit'].hexsha, 'found_by': fix['found_by'],
                                  'pr_number': fix['pr_number']}] for key, fix in fixes.items()}
        return fixes

    def modifications(self, before, after):
        return [ModifiedFile(diff) for diff in before.diff(after, create_patch=True, unified=0)]

    @lru_cache(maxsize=4096)
    def changed_paths(self, commit):
        if not commit.parents:
            return {blob.path for blob in commit.tree.traverse() if blob.type == 'blob'}
        return {path for diff in commit.parents[0].diff(commit)
                for path in (diff.a_path, diff.b_path) if path}

    def trace_fix(self, key, issue, fix):
        commit, data = fix['commit'], fix['pr_data']
        if not commit.parents:
            return []
        reported = utc_date(issue.get('created'))
        if reported is None:
            raise ValueError(f'{key} needs a valid creation date for PR-SZZ temporal selection')
        base = commit.parents[0]
        members = set(data['mapping'].values()) if data else set()
        if data:
            members.add(data['end'].hexsha)
        while base.hexsha in members:
            if not base.parents:
                return []
            base = base.parents[0]
        if base != commit.parents[0]:
            self.diagnostics['f1_base_changed'] += 1
        modifications = self.modifications(base, commit)
        selected_inner = None
        if data:
            allowed = set().union(*(self.changed_paths(c) for c in data['inner']))
            retained = [m for m in modifications if {m.old_path, m.new_path} & allowed]
            self.diagnostics['f2_files_removed'] += len(modifications) - len(retained)
            modifications = retained
            ranked = [(self.commit_score(c, key, issue), c) for c in data['inner']]
            top_score = max(score for score, _ in ranked)
            best = [c for score, c in ranked if score == top_score]
            # Do not filter to an arbitrary inner commit when evidence ties.
            if top_score > 0 and len(best) == 1:
                selected_inner = best[0].hexsha
                allowed = self.changed_paths(best[0])
                retained = [m for m in modifications if {m.old_path, m.new_path} & allowed]
                self.diagnostics['f3_files_removed'] += len(modifications) - len(retained)
                modifications = retained
        changed_lines = sum(m.added_lines + m.deleted_lines for m in modifications)
        if len(modifications) > self.max_files or changed_lines > self.max_lines:
            self.diagnostics['large_fixes_skipped'].append({'issue_key': key, 'commit': commit.hexsha,
                                                         'files': len(modifications), 'lines': changed_lines})
            return []
        if fix['pr_number'] is not None:
            reported = min(reported, utc_date(self.prs[fix['pr_number']]['createdAt']))
        suspects = defaultdict(list)
        for modification in modifications:
            if not modification.old_path or modification.source_code_before is None:
                continue
            selected = selected_lines(modification)
            if selected is None:
                self.diagnostics['unsupported_files'].append({'issue_key': key, 'file': modification.old_path})
                continue
            lines, methods = selected
            for blame in blame_lines(self.repo, base.hexsha, modification.old_path, lines):
                sha = blame['commit']
                candidate = self.commit(sha)
                if sha in members or candidate.committed_datetime >= reported:
                    self.diagnostics['s1_candidates_removed'] += 1
                    continue
                suspects[sha].append({'file_path': modification.old_path, 'blame': blame,
                                      'methods': methods, 'base_commit': base.hexsha})
        if not suspects:
            return []
        linked = set()
        if fix['pr_number'] is not None:
            linked_prs = self.links.linked_prs(self.links.pr_node(fix['pr_number']))
            linked = {sha for sha in suspects if self.pr_for_commit(sha) in linked_prs}
        candidates = set(suspects)
        if self.selection == 'selected':
            candidates = {max(linked or candidates, key=lambda sha: (self.commit(sha).committed_datetime, sha))}
            if linked:
                self.diagnostics['s2_linked_selections'] += 1
        rows = []
        for sha in sorted(candidates):
            suspect = self.commit(sha)
            number = self.pr_for_commit(sha)
            by_file = defaultdict(list)
            for evidence in suspects[sha]:
                by_file[evidence['file_path']].append(evidence)
            for path, evidence in by_file.items():
                localized = self.localize_inner(sha, number, evidence)
                rows.append({
                    'bug_introducing_commit': sha, 'bug_fixing_commit': commit.hexsha,
                    'issue_key': key, 'file_path': path,
                    'bug_introducing_date': suspect.committed_datetime,
                    'bug_fixing_date': commit.committed_datetime,
                    'bug_introducing_author': suspect.author.name, 'bug_fixing_author': commit.author.name,
                    'bug_introducing_commit_message': suspect.message,
                    'bug_fixing_commit_message': commit.message,
                    'found_by': fix['found_by'], 'fixing_pr_number': fix['pr_number'],
                    'introducing_pr_number': number,
                    'selection_reason': 'linked_pr' if sha in linked else 'most_recent' if self.selection == 'selected' else 'all_suspects',
                    'evidence': [{'file_path': path, 'base_commit': base.hexsha,
                                  'fixing_inner_commit': selected_inner,
                                  'blamed_lines': [e['blame'] for e in evidence],
                                  'methods': sorted({m for e in evidence for m in e['methods']}),
                                  'introducing_inner_commits': localized}],
                })
        return rows

    def localize_inner(self, sha, number, evidence):
        if number is None:
            return []
        data = self.reconstruct(number)
        if not data:
            return []
        if data['strategy'] != 'squash':
            return sorted(inner for inner, vcs in data['mapping'].items() if vcs == sha)
        pr = self.prs[number]
        head = self.commit(pr['pr_szz']['head_sha'])
        by_path = defaultdict(set)
        for item in evidence:
            by_path[item['blame']['original_file']].add(item['blame']['original_line'])
        found = set()
        for path, lines in by_path.items():
            try:
                vcs_source = (self.commit(sha).tree / path).data_stream.read().decode('utf-8', errors='replace')
                inner_source = (head.tree / path).data_stream.read().decode('utf-8', errors='replace')
            except KeyError:
                # The integration may rename a file; no inner attribution is
                # made unless there is an exact line correspondence.
                continue
            vcs_lines, inner_lines = code_lines(vcs_source, path), code_lines(inner_source, path)
            if vcs_lines is None or inner_lines is None:
                continue
            mapped = set()
            for a, b, size in SequenceMatcher(None, vcs_lines, inner_lines, autojunk=False).get_matching_blocks():
                mapped.update(b + line - a for line in lines if a < line <= a + size)
            for blamed in blame_lines(self.repo, head.hexsha, path, mapped):
                if blamed['commit'] in data['mapping']:
                    found.add(blamed['commit'])
        if found:
            self.diagnostics['s3_inner_localizations'] += 1
        return sorted(found)

    def run_szz_analysis(self, issues_with_dates):
        results = []
        fixes = self.find_fixes(issues_with_dates)
        for index, (key, fix) in enumerate(fixes.items(), 1):
            results.extend(self.trace_fix(key, issues_with_dates[key], fix))
            if index % 100 == 0:
                logger.info('PR-SZZ processed %d/%d fixes, %d file-level results', index, len(fixes), len(results))
        return results
