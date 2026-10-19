"""Compare completed SZZ datasets without treating either method as ground truth."""

import argparse
from collections import Counter
import csv
import json
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from pymongo import MongoClient
from config.config_loader import format_collection, get_mongo_connection_string
from SZZAnalysis.experiments import corpus_snapshot


def label_map(db, owner, repo):
    labels = {}
    for template, label in [('buggy_prs', 'risky'), ('non_buggy_prs', 'non_risky')]:
        for row in db[format_collection(template, owner=owner, repo=repo)].find():
            number = row['pr_number']
            if number in labels:
                raise RuntimeError(f'{db.name}: PR #{number} has conflicting labels')
            labels[number] = label
    return labels


def compare_databases(left, right, owner, repo, project_key, output_dir):
    runs, labels, pairs = [], [], []
    for db, method in [(left, 'szz'), (right, 'pr-szz')]:
        run = db['SZZ_Runs'].find_one({'_id': project_key.upper()})
        if not run or run.get('status') != 'complete' or run.get('method') != method:
            raise RuntimeError(f'{db.name} has no completed {method} run for {project_key}')
        mapping = db['SZZ_Mapping'].find_one({'_id': project_key.upper()})
        if not mapping or mapping.get('signature') != run['signature'] or mapping.get('status') != 'complete':
            raise RuntimeError(f'{db.name} has no completed mapping for the current SZZ results')
        runs.append(run)
        labels.append(label_map(db, owner, repo))
        coll = db[format_collection('szz', PROJECT_KEY=project_key)]
        pairs.append({(r['issue_key'], r['bug_fixing_commit'], r['bug_introducing_commit']) for r in coll.find()})
    _, left_hash = corpus_snapshot(left, owner, repo, project_key)
    _, right_hash = corpus_snapshot(right, owner, repo, project_key)
    if left_hash != right_hash or runs[0]['repository_head'] != runs[1]['repository_head']:
        raise RuntimeError('The methods used different input corpora or repository revisions; rerun --szz-method both')
    mapping_left = left['SZZ_Mapping'].find_one({'_id': project_key.upper()})
    mapping_right = right['SZZ_Mapping'].find_one({'_id': project_key.upper()})
    for field in ('as_of', 'options'):
        if mapping_left.get(field) != mapping_right.get(field):
            raise RuntimeError('The mapping observation dates or options differ; rerun --szz-method both')
    prs = list(left[format_collection('prs', owner=owner, repo=repo)].find().sort('pr_number', 1))
    rows, matrix = [], Counter()
    for pr in prs:
        number = pr['pr_number']
        a, b = labels[0].get(number, 'unlabeled'), labels[1].get(number, 'unlabeled')
        matrix[f'{a} -> {b}'] += 1
        rows.append({'pr_number': number, 'url': pr.get('url', ''), 'title': pr.get('title', ''),
                     'szz_label': a, 'pr_szz_label': b, 'disagrees': a != b,
                     'reviewed_label': '', 'review_notes': ''})
    common_labeled = [row for row in rows if 'unlabeled' not in (row['szz_label'], row['pr_szz_label'])]
    agreement = sum(not row['disagrees'] for row in common_labeled)
    # Include fixes with zero inducing suspects in the matched-fix comparison.
    fixes = [{(key, link['hash']) for key, links in run.get('fixing_links', {}).items()
              for link in links} for run in runs]
    common_fixes = fixes[0] & fixes[1]
    comparable_pairs = [{p for p in values if p[:2] in common_fixes} for values in pairs]
    report = {
        'databases': {'szz': left.name, 'pr-szz': right.name},
        'corpus_fingerprint': left_hash, 'repository_head': runs[0]['repository_head'],
        'as_of': mapping_left['as_of'], 'pr_count': len(prs), 'label_transitions': dict(matrix),
        'jointly_labeled_prs': len(common_labeled),
        'agreement_on_jointly_labeled': agreement / len(common_labeled) if common_labeled else None,
        'label_disagreements': sum(row['disagrees'] for row in rows),
        'inducing_pairs': {'szz': len(pairs[0]), 'pr-szz': len(pairs[1]),
                           'intersection': len(pairs[0] & pairs[1]),
                           'szz_only': len(pairs[0] - pairs[1]), 'pr_szz_only': len(pairs[1] - pairs[0])},
        'common_fix_pairs': {'fixes': len(common_fixes),
                            'szz': len(comparable_pairs[0]), 'pr-szz': len(comparable_pairs[1]),
                            'intersection': len(comparable_pairs[0] & comparable_pairs[1])},
        'methods': {},
        'interpretation': 'Agreement and yield are not accuracy. Manually review positives, negatives and disagreements before choosing a method. Non-risky means no defect traced within the observation policy, not proven defect-free.',
    }
    for index, method in enumerate(('szz', 'pr-szz')):
        counts = Counter(labels[index].values())
        report['methods'][method] = {'risky': counts['risky'], 'non_risky': counts['non_risky'],
                                    'unlabeled': len(prs) - len(labels[index]),
                                    'elapsed_seconds': runs[index]['elapsed_seconds'],
                                    'issue_count': runs[index]['issue_count'],
                                    'fixing_commits': len({sha for _, sha in fixes[index]}),
                                    'issues_with_fixes': len({key for key, _ in fixes[index]}),
                                    'settings': {'szz': runs[index].get('szz_config'),
                                                 'pr_szz': runs[index].get('pr_szz_config')},
                                    'toolchain': runs[index].get('toolchain'),
                                    'diagnostics': runs[index]['diagnostics']}
    destination = Path(output_dir)
    destination.mkdir(parents=True, exist_ok=True)
    (destination / 'comparison.json').write_text(json.dumps(report, indent=2, default=str), encoding='utf-8')
    fields = ['pr_number', 'url', 'title', 'szz_label', 'pr_szz_label', 'disagrees', 'reviewed_label', 'review_notes']
    for name, subset in [('pr_labels.csv', rows), ('disagreements.csv', [r for r in rows if r['disagrees']])]:
        with (destination / name).open('w', newline='', encoding='utf-8') as stream:
            writer = csv.DictWriter(stream, fieldnames=fields)
            writer.writeheader()
            writer.writerows(subset)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo_owner')
    parser.add_argument('repo_name')
    parser.add_argument('project_key')
    parser.add_argument('szz_db')
    parser.add_argument('pr_szz_db')
    parser.add_argument('--output-dir', default='szz_results/comparison')
    args = parser.parse_args()
    with MongoClient(get_mongo_connection_string('mongodb://localhost:27017/')) as client:
        report = compare_databases(client[args.szz_db], client[args.pr_szz_db], args.repo_owner,
                                   args.repo_name, args.project_key, args.output_dir)
    print(json.dumps(report, indent=2, default=str))


if __name__ == '__main__':
    main()
