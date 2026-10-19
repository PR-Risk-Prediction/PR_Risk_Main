"""Collect PR data and build compatible datasets with SZZ, PR-SZZ, or both."""

import argparse
import logging
import os
from pathlib import Path
import subprocess
import sys

from dotenv import load_dotenv
from pymongo import MongoClient
from config.config_loader import get_jira_base_url, get_mongo_connection_string
from SZZAnalysis.experiments import prepare_databases
from SZZAnalysis.compare_szz import compare_databases

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parent
load_dotenv()


def run_command(command, env=None):
    logger.info('Running: %s', ' '.join(command))
    process_env = os.environ.copy() if env is None else env.copy()
    # Existing stage scripts import config from the repository root.
    process_env['PYTHONPATH'] = str(ROOT) + os.pathsep + process_env.get('PYTHONPATH', '')
    subprocess.run(command, check=True, env=process_env, cwd=ROOT)


def clone_repo_if_not_exists(repo_owner, repo_name, repo_path):
    if (Path(repo_path) / '.git').exists():
        return
    if Path(repo_path).exists():
        raise ValueError(f'{repo_path} exists but is not a Git clone')
    run_command(['git', 'clone', f'https://github.com/{repo_owner}/{repo_name}.git', repo_path])


def run_stage(script, *args):
    run_command([sys.executable, str(ROOT / script), *map(str, args)])


def collect_inputs(args):
    jira_env = os.environ.copy()
    configured_jira = get_jira_base_url()
    if args.repo_owner.lower() == 'apache' and configured_jira and 'jenkins' in configured_jira:
        jira_env['JIRA_BASE_URL'] = 'https://issues.apache.org/jira'
    run_command([sys.executable, str(ROOT / 'DataCollection/IssueCollection/jira_issue_collector.py'),
                 args.project_key, args.db_name], env=jira_env)
    if any(value for key, value in os.environ.items() if key.startswith('GITHUB_TOKEN')):
        run_stage('DataCollection/PRCollection/github_pr_collector.py',
                  args.repo_owner, args.repo_name, args.db_name)
    else:
        logger.warning('No GitHub token: using previously collected PRs')


def run_dataset(args, method, database):
    szz_options = ['--method', method, '--repo-owner', args.repo_owner, '--repo-name', args.repo_name]
    if args.force:
        szz_options.append('--force')
    if args.no_fetch_pr_heads:
        szz_options.append('--no-fetch-pr-heads')
    run_stage('SZZAnalysis/szz_orchestrator.py', args.repo_path, args.project_key, database, *szz_options)
    mapping_options = ['--identify-non-buggy']
    if args.force:
        mapping_options.append('--force')
    # Keep the existing mapping policy identical for both methods. In particular,
    # the inherited end-to-end command does not enable commit-origin validation.
    run_stage('Mapping/pr_commit_mapper.py', args.repo_owner, args.repo_name, args.project_key,
              database, *mapping_options)
    if args.labels_only:
        return
    common = ['--repo-owner', args.repo_owner, '--repo-name', args.repo_name,
              '--project-key', args.project_key, '--db-name', database]
    feature_options = ['--workers', str(args.workers)]
    if args.force:
        feature_options.append('--force')
    run_stage('FeatureExtraction/comprehensive_feature_extractor.py', *common, *feature_options)
    run_stage('FeatureExtraction/ml_data_filter.py', *common, '--create-collection')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('repo_owner')
    parser.add_argument('repo_name')
    parser.add_argument('project_key')
    parser.add_argument('repo_path')
    parser.add_argument('db_name', help='Raw input database (also the output for the legacy SZZ command)')
    parser.add_argument('--szz-method', choices=('szz', 'pr-szz', 'both'), default='szz')
    parser.add_argument('--skip-collection', action='store_true', help='Reuse already collected issues and PRs')
    parser.add_argument('--skip-pr-enrichment', action='store_true', help='Reuse complete PR-SZZ metadata already collected')
    parser.add_argument('--no-fetch-pr-heads', action='store_true', help='Require all inner commit objects to exist locally')
    parser.add_argument('--labels-only', action='store_true', help='Stop after mapping; still compare both label datasets')
    parser.add_argument('--force', action='store_true', help='Rebuild derived output for the selected method(s)')
    parser.add_argument('--workers', type=int, default=4)
    parser.add_argument('--comparison-dir', help='Directory for comparison JSON and review CSVs')
    args = parser.parse_args()
    args.project_key = args.project_key.upper()
    args.repo_path = str(Path(args.repo_path).resolve())
    clone_repo_if_not_exists(args.repo_owner, args.repo_name, args.repo_path)
    if not args.skip_collection:
        collect_inputs(args)
    if args.szz_method in ('pr-szz', 'both') and not args.skip_pr_enrichment:
        run_stage('SZZAnalysis/pr_data.py', args.repo_owner, args.repo_name, args.db_name)
    with MongoClient(get_mongo_connection_string('mongodb://localhost:27017/')) as client:
        if args.szz_method == 'szz':
            databases = {'szz': args.db_name}
        else:
            methods = ('szz', 'pr-szz') if args.szz_method == 'both' else ('pr-szz',)
            databases = prepare_databases(client, args.db_name, args.repo_owner, args.repo_name,
                                          args.project_key, methods, args.force)
        for method, database in databases.items():
            run_dataset(args, method, database)
        if args.szz_method == 'both':
            destination = args.comparison_dir or str(ROOT / 'szz_results' / args.db_name / 'comparison')
            report = compare_databases(client[databases['szz']], client[databases['pr-szz']],
                                       args.repo_owner, args.repo_name, args.project_key, destination)
            logger.info('Comparison saved to %s (%d label disagreements)', destination, report['label_disagreements'])
    logger.info('Pipeline complete. Output databases: %s', databases)


if __name__ == '__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(message)s')
    main()
