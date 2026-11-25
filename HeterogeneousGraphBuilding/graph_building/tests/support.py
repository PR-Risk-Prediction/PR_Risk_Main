"""
Shared helpers for the graph_building tests: import paths, an in-memory stand-in for MongoDB, and
golden values recorded from the unmodified Stage 1 code.

Run the suite through HeterogeneousGraphBuilding/run_tests.py, which gives it its own interpreter.
"""

from __future__ import annotations

import json
import logging
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
GRAPH_BUILDING = HERE.parent
PACKAGE_ROOT = GRAPH_BUILDING.parent          # HeterogeneousGraphBuilding
REPO = PACKAGE_ROOT.parent
GOLDENS = HERE / "goldens"

for path in (PACKAGE_ROOT, GRAPH_BUILDING):
    if str(path) not in sys.path:
        sys.path.insert(0, str(path))

# The builder and the encoders log every graph at INFO level.
logging.disable(logging.INFO)
os.environ.pop("PRISM_WORK_DB", None)


# --------------------------------------------------------------------------- MongoDB stand-in

def _values(doc, path):
    """All values at a dotted path, flattening lists on the way, as MongoDB matches them."""
    current = [doc]
    for part in path.split("."):
        nxt = []
        for item in current:
            if isinstance(item, dict) and part in item:
                value = item[part]
                if isinstance(value, list):
                    nxt.extend(value)
                    nxt.append(value)
                else:
                    nxt.append(value)
            elif isinstance(item, list):
                for element in item:
                    if isinstance(element, dict) and part in element:
                        nxt.append(element[part])
        current = nxt
    return current


def _compare(op, have, want):
    try:
        if op == "$lt":
            return have < want
        if op == "$lte":
            return have <= want
        if op == "$gt":
            return have > want
        if op == "$gte":
            return have >= want
    except TypeError:
        return False
    raise NotImplementedError(op)


def _field_matches(doc, path, cond) -> bool:
    values = _values(doc, path)
    if isinstance(cond, dict) and any(k.startswith("$") for k in cond):
        for op, want in cond.items():
            if op == "$in":
                if not any(v in want for v in values if not isinstance(v, list)):
                    return False
            elif op == "$nin":
                if any(v in want for v in values if not isinstance(v, list)):
                    return False
            elif op == "$ne":
                if any(v == want for v in values):
                    return False
            elif op == "$exists":
                if bool(values) != bool(want):
                    return False
            elif op in ("$lt", "$lte", "$gt", "$gte"):
                if not any(_compare(op, v, want) for v in values if not isinstance(v, list)):
                    return False
            else:
                raise NotImplementedError(f"FakeCollection does not support {op}")
        return True
    return any(v == cond for v in values)


def matches(doc, query) -> bool:
    for key, cond in (query or {}).items():
        if key == "$or":
            if not any(matches(doc, sub) for sub in cond):
                return False
        elif key == "$and":
            if not all(matches(doc, sub) for sub in cond):
                return False
        elif not _field_matches(doc, key, cond):
            return False
    return True


class FakeCursor:
    def __init__(self, docs):
        self._docs = list(docs)

    def sort(self, key, direction=1):
        present = [d for d in self._docs if key in d]
        missing = [d for d in self._docs if key not in d]
        present.sort(key=lambda d: d[key], reverse=direction < 0)
        self._docs = present + missing
        return self

    def limit(self, n):
        if n:
            self._docs = self._docs[:n]
        return self

    def __iter__(self):
        return iter([dict(d) for d in self._docs])


class FakeCollection:
    def __init__(self, docs=None):
        self.docs = [dict(d) for d in (docs or [])]

    def find(self, query=None, projection=None):
        return FakeCursor(d for d in self.docs if matches(d, query))

    def find_one(self, query=None, projection=None):
        for d in self.docs:
            if matches(d, query):
                return dict(d)
        return None

    def count_documents(self, query=None):
        return sum(1 for d in self.docs if matches(d, query))

    def estimated_document_count(self):
        return len(self.docs)

    def insert_one(self, doc):
        self.docs.append(dict(doc))

    def replace_one(self, query, doc, upsert=False):
        for i, d in enumerate(self.docs):
            if matches(d, query):
                self.docs[i] = dict(doc)
                return
        if upsert:
            self.docs.append(dict(doc))

    def delete_many(self, query=None):
        self.docs = [d for d in self.docs if not matches(d, query)]


class FakeClient:
    def __init__(self):
        self._dbs = {}

    def __getitem__(self, name):
        if name not in self._dbs:
            self._dbs[name] = FakeDB(client=self, name=name)
        return self._dbs[name]

    def close(self):
        pass


class FakeDB:
    def __init__(self, collections=None, client=None, name="fake"):
        self.name = name
        self.client = client or FakeClient()
        self.client._dbs.setdefault(name, self)
        self._collections = {k: FakeCollection(v) for k, v in (collections or {}).items()}

    def __getitem__(self, name):
        if name not in self._collections:
            self._collections[name] = FakeCollection()
        return self._collections[name]

    def __getattr__(self, name):
        if name.startswith("_"):
            raise AttributeError(name)
        return self[name]

    def list_collection_names(self):
        return [k for k, c in self._collections.items() if c.docs]


# --------------------------------------------------------------------------- goldens

def recording() -> bool:
    return os.environ.get("RECORD_GOLDENS") == "1"


def golden(name, value):
    """Record `value` (with RECORD_GOLDENS=1) or return the recorded one for comparison."""
    path = GOLDENS / f"{name}.json"
    if recording():
        GOLDENS.mkdir(exist_ok=True)
        path.write_text(json.dumps(value, indent=1, sort_keys=True) + "\n", encoding="utf-8")
        return value
    if not path.exists():
        raise AssertionError(f"No golden recorded for {name}. Record it from unmodified code first.")
    return json.loads(path.read_text(encoding="utf-8"))
