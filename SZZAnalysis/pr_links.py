"""Directed, repository-scoped references between Jira issues and GitHub PRs."""

from collections import defaultdict
import re


def text_values(value):
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for child in value.values():
            yield from text_values(child)
    elif isinstance(value, list):
        for child in value:
            yield from text_values(child)


class PRLinks:
    def __init__(self, project_key, owner, repo, prs, issues):
        self.edges = defaultdict(set)
        self.reverse = defaultdict(set)
        self.prs = prs
        self.project_key = project_key
        self.issue_re = re.compile(rf'\b{re.escape(project_key)}-\d+\b', re.I)
        self.url_re = re.compile(
            rf'https?://github\.com/{re.escape(owner)}/{re.escape(repo)}/(?:pull|issues)/(\d+)\b', re.I)
        for number, pr in prs.items():
            content = [pr.get('title'), pr.get('body'), pr.get('pr_szz', {}).get('comments'),
                       pr.get('pr_szz', {}).get('linked_items'),
                       [c.get('message') for c in pr.get('commits', [])]]
            self.add(self.pr_node(number), content, github=True)
        for key, issue in issues.items():
            self.add(key, [issue.get('title'), issue.get('description'), issue.get('raw_data'),
                           issue.get('comments'), issue.get('linked_prs')], github=False)

    @staticmethod
    def pr_node(number):
        # GitHub issues and PRs share a number space, unlike Jira identifiers.
        return f'github:{number}'

    def add(self, source, content, github):
        for text in text_values(content):
            targets = set(m.upper() for m in self.issue_re.findall(text))
            targets.update(self.pr_node(int(n)) for n in self.url_re.findall(text))
            if github:
                # Do not reinterpret owner/other#123 as a reference to this repository.
                targets.update(self.pr_node(int(n)) for n in re.findall(r'(?<![\w/])#(\d+)\b', text))
            for target in targets - {source}:
                self.edges[source].add(target)
                self.reverse[target].add(source)

    def reachable(self, source, reverse=False):
        graph = self.reverse if reverse else self.edges
        seen, pending = {source}, [source]
        while pending:
            for target in graph[pending.pop()]:
                if target not in seen:
                    seen.add(target)
                    pending.append(target)
        return seen - {source}

    def linked_prs(self, source):
        nodes = self.reachable(source) | self.reachable(source, reverse=True)
        return {number for number in self.prs if self.pr_node(number) in nodes}
