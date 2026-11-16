"""Isolate derived datasets while keeping the downstream collection names."""

import hashlib
import json
from datetime import datetime, timezone

from config.config_loader import format_collection, get


def corpus_snapshot(db, owner, repo, project_key):
    names = [format_collection('issues', PROJECT_KEY=project_key),
             format_collection('prs', owner=owner, repo=repo)]
    keys = ('issue_key', 'pr_number')
    documents = {}
    digest = hashlib.sha256()
    for name, key in zip(names, keys):
        documents[name] = list(db[name].find({}, {'_id': 0}).sort(key, 1))
        if not documents[name]:
            raise RuntimeError(f'Missing source corpus: {db.name}.{name}')
        digest.update(name.encode())
        for doc in documents[name]:
            digest.update(json.dumps(doc, sort_keys=True, default=str).encode())
            digest.update(b'\n')
    return documents, digest.hexdigest()


def prepare_databases(client, source_name, owner, repo, project_key, methods, force=False):
    """Snapshot raw data into method-owned databases; never modify the source."""
    documents, fingerprint = corpus_snapshot(client[source_name], owner, repo, project_key)
    outputs = {}
    as_of = datetime.now(timezone.utc).isoformat()
    manifests = {}
    # Check every target before mutating any of them.
    for method in methods:
        name = source_name + '__' + method.replace('-', '_')
        if len(name.encode()) > 63:
            raise ValueError('Source database name is too long for method-specific output databases')
        db = client[name]
        previous = db['SZZ_Experiment'].find_one({'_id': 'dataset'})
        identity = {'source_database': source_name, 'repo_owner': owner, 'repo_name': repo,
                    'project_key': project_key.upper(), 'method': method}
        if previous and any(previous.get(k) != v for k, v in identity.items()):
            raise RuntimeError(f'{name} belongs to a different experiment; choose a new source database')
        if not previous and db.list_collection_names():
            raise RuntimeError(f'{name} already contains unowned data; choose a new source database name')
        if previous and (previous.get('corpus_fingerprint') != fingerprint or
                         previous.get('mapping_config') != get('mapping')) and not force:
            raise RuntimeError(f'{name} has a different corpus/configuration; use --force or a new database')
        if previous and previous.get('status') != 'ready' and not force:
            raise RuntimeError(f'{name} has an incomplete snapshot; use --force to rebuild it')
        manifests[method] = (name, previous, identity)
    if not force:
        dates = {p['as_of'] for _, p, _ in manifests.values() if p}
        if len(dates) > 1:
            raise RuntimeError('Observation dates differ; use --force to align both experiment snapshots')
        if dates:
            as_of = dates.pop()
    for method, (name, previous, identity) in manifests.items():
        db = client[name]
        if force or not previous:
            manifest = dict(identity, _id='dataset', corpus_fingerprint=fingerprint,
                            as_of=as_of, mapping_config=get('mapping'), status='copying')
            db['SZZ_Experiment'].replace_one({'_id': 'dataset'}, manifest, upsert=True)
            for collection, rows in documents.items():
                db[collection].delete_many({})
                for start in range(0, len(rows), 500):
                    db[collection].insert_many([dict(row) for row in rows[start:start + 500]])
            for template in ('szz', 'szz_enhanced', 'buggy_prs', 'non_buggy_prs', 'features'):
                collection = format_collection(template, PROJECT_KEY=project_key, owner=owner, repo=repo)
                db[collection].delete_many({})
            db[f'ML_Features_{owner}_{repo}'].delete_many({})
            db['SZZ_Runs'].delete_many({})
            db['SZZ_Mapping'].delete_many({})
            db['SZZ_Experiment'].update_one({'_id': 'dataset'}, {'$set': {'status': 'ready'}})
        outputs[method] = name
    return outputs
