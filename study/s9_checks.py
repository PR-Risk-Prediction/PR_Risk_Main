"""
S9 checks on real data (docs/studies/S9_BUILD_PLAN.md, section 5).

    python study/s9_checks.py s4-diff
        After `python study/s4_reproduce.py --limit 300`: compares the sample's rows in
        study/outputs/s4_dry/kafka_reproduce.csv with the same PRs' rows in the committed
        study/data/kafka_reproduce.csv. Moving the real-change code into the main pipeline must not
        change a single value.

    python study/s9_checks.py legacy --n 50
        Builds 50 PRs with the inherited builder and compares them with the Stage 1 pickles in
        study/graphs/kafka_A. Every graph must be identical.

    python study/s9_checks.py rebuild --n 50
        After the full build: builds a fixed sample (the 5 largest PRs, 5 PRs without Java, the rest
        spread over the corpus) again in a fresh process. Every graph must be identical.

    python study/s9_checks.py inherited
        Compares the inherited node types of the version 6 graphs with Stage 1 for PRs with one stored
        commit, up to file order. A PR whose record lost a commit (KNOWN_ISSUES.md issue 31) has more
        commits in the clone, and is counted apart.

    python study/s9_checks.py unseen
        Every Java file without a method node must have changed only comments, whitespace or a stray
        semicolon. Any other such file is a change the graph does not show.

    python study/s9_checks.py methods
        Compares the methods of every changed Java file before and after, token by token and without the
        differ. Every method whose code changed must have a method node. Methods that did not change and
        have one are counted.

    python study/s9_checks.py d6
        After training D and D_mean on 3 seeds: applies the rule of decision D6 to the validation AUC.

    python study/s9_checks.py summary
        Writes study/data/S9_build_check.md from the build summary and the checks above.

Each check also saves its result to study/outputs/s9/checks.json, which the summary reads.
"""

from __future__ import annotations

import argparse
import csv
import hashlib
import json
import pickle
import shutil
import subprocess
import sys
import tempfile
from collections import Counter
from datetime import date
from pathlib import Path

import numpy as np

from common import DATA, GRAPHS, KAFKA_DB, MONGO_URI, OUTPUTS, REPO, read_predictions, safe_auc

PACKAGE = REPO / "HeterogeneousGraphBuilding"
BUILDER = PACKAGE / "graph_building"
for folder in (PACKAGE, BUILDER):
    if str(folder) not in sys.path:
        sys.path.append(str(folder))
from graph_schema import graph_digest  # noqa: E402

# The scores are recomputed by the trained runs, so their last digit can move between machines and
# between CPU and GPU. Their agreement is checked through score_reproduced instead.
SCORE_COLUMNS = {"score_max_diff"}

S9_GRAPHS = GRAPHS / "kafka_S9"
STAGE1_GRAPHS = GRAPHS / "kafka_A"
CLONE = REPO / "repos" / "kafka_repo"
RESULTS = OUTPUTS / "s9" / "checks.json"
REPORT = DATA / "S9_build_check.md"
# Decision D6: mean replaces max only if it is ahead by this much validation AUC.
D6_MARGIN = 0.02


def save_result(name: str, result: dict) -> None:
    RESULTS.parent.mkdir(parents=True, exist_ok=True)
    results = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.is_file() else {}
    results[name] = {"date": date.today().isoformat(), **result}
    RESULTS.write_text(json.dumps(results, indent=1) + "\n", encoding="utf-8")


def read_rows(path: Path):
    with open(path, encoding="utf-8", newline="") as handle:
        return {row["pr_number"]: row for row in csv.DictReader(handle)}


def load_graph(folder: Path, pr: int) -> dict:
    with open(folder / f"PR_{pr}.pkl", "rb") as handle:
        return pickle.load(handle)


def pr_numbers(folder: Path) -> list:
    return sorted(int(p.stem.split("_")[1]) for p in folder.glob("PR_*.pkl"))


def spread(items: list, n: int) -> list:
    """n items spread evenly over the list, first and last included."""
    if len(items) <= n:
        return list(items)
    return [items[i] for i in sorted({round(k * (len(items) - 1) / (n - 1)) for k in range(n)})]


# --------------------------------------------------------------------------- s4-diff

def s4_diff(args) -> int:
    sample = read_rows(args.sample)
    full = read_rows(args.full)
    if not sample:
        raise SystemExit(f"No rows in {args.sample}. Run python study/s4_reproduce.py --limit 300 first.")
    missing = [pr for pr in sample if pr not in full]
    columns = [c for c in next(iter(sample.values())) if c not in SCORE_COLUMNS]
    differences = []
    for pr, row in sample.items():
        if pr not in full:
            continue
        for column in columns:
            if row.get(column, "") != full[pr].get(column, ""):
                differences.append((pr, column, full[pr].get(column, ""), row.get(column, "")))
    print(f"compared {len(sample) - len(missing)} PRs and {len(columns)} columns "
          f"({', '.join(sorted(SCORE_COLUMNS))} left out)")
    if missing:
        print(f"{len(missing)} sample PRs are not in the committed file: {', '.join(missing[:10])}")
    for pr, column, was, now in differences[:40]:
        print(f"  PR {pr} {column}: committed {was!r}, now {now!r}")
    save_result("s4-diff", {"prs": len(sample) - len(missing), "columns": len(columns),
                            "differences": len(differences)})
    if differences:
        print(f"{len(differences)} differences")
        return 1
    print("identical")
    return 0


# --------------------------------------------------------------------------- legacy

def legacy(args) -> int:
    from real_pr import GraphBuilder, KAFKA_COLLECTIONS, mongo_db
    from pr_documents import iter_pr_documents

    prs = spread(pr_numbers(args.stage1), args.n)
    if not prs:
        raise SystemExit(f"No PR_*.pkl in {args.stage1}")
    db = mongo_db()
    builder = GraphBuilder(db)
    same, different, missing = 0, [], []
    for n, docs, reason in iter_pr_documents(db, prs, KAFKA_COLLECTIONS, patches=True):
        if docs is None:
            missing.append((n, reason))
            continue
        graph = builder.build(docs)
        if graph is not None and graph_digest(graph) == graph_digest(load_graph(args.stage1, n)):
            same += 1
        else:
            different.append(n)
    print(f"{same} of {len(prs)} graphs identical to {args.stage1.name}")
    for n, reason in missing:
        print(f"  PR {n}: {reason}")
    if different:
        print(f"  different: {different}")
    save_result("legacy", {"prs": len(prs), "identical": same, "different": different, "missing": missing})
    return 0 if same == len(prs) else 1


# --------------------------------------------------------------------------- rebuild

def latest_rows(folder: Path) -> dict:
    from build_code_graphs import read_summary
    rows = read_summary(folder)
    if not rows:
        raise SystemExit(f"No build_summary.jsonl in {folder}. Run the full build first.")
    return {n: r for n, r in rows.items() if r["status"] == "built"}


def rebuild_sample(rows: dict, n: int) -> list:
    """The 5 largest PRs, 5 without a Java change, and the rest spread evenly over the corpus."""
    by_size = sorted(rows, key=lambda k: (-sum(rows[k]["nodes"].values()), k))
    no_java = sorted(k for k in rows if rows[k]["java_files"] == 0)
    chosen = list(dict.fromkeys(by_size[:5] + spread(no_java, 5)))
    rest = [k for k in sorted(rows) if k not in chosen]
    return sorted(chosen + spread(rest, max(0, n - len(chosen))))


def without_code_identity(graph: dict) -> dict:
    """The graph without the git commit it was built from, which a later commit of this repo changes."""
    build = {k: v for k, v in graph["build"].items() if k not in ("code_commit", "code_dirty")}
    return {**graph, "build": build}


def rebuild(args) -> int:
    rows = latest_rows(args.graphs)
    prs = rebuild_sample(rows, args.n)
    tmp = Path(tempfile.mkdtemp(prefix="s9_rebuild_", dir=args.tmp))
    try:
        with open(tmp / "prs.csv", "w", newline="", encoding="utf-8") as handle:
            writer = csv.writer(handle)
            writer.writerow(["pr_number"])
            writer.writerows([n] for n in prs)
        cmd = [sys.executable, str(BUILDER / "build_all_graphs.py"), "--db-name", KAFKA_DB, "--mongo-uri", MONGO_URI,
               "--repo-owner", "apache", "--repo-name", "kafka", "--output-dir", str(tmp / "graphs"),
               "--no-save-to-mongo", "--work-db-name", "prrisk_study", "--pr-list", str(tmp / "prs.csv"),
               "--code-nodes", "--repo-path", str(args.repo_path)]
        if args.allow_version_mismatch:
            cmd.append("--allow-version-mismatch")
        print(f"building {len(prs)} PRs again in a fresh process ...", flush=True)
        done = subprocess.run(cmd, cwd=str(BUILDER), capture_output=True, text=True)
        if done.returncode != 0:
            print(done.stdout[-2000:], done.stderr[-2000:], sep="\n")
            raise SystemExit(f"the rebuild exited with {done.returncode}")
        same, bytes_same, different = 0, 0, []
        for n in prs:
            first, second = args.graphs / f"PR_{n}.pkl", tmp / "graphs" / f"PR_{n}.pkl"
            if not second.is_file():
                different.append(n)
                continue
            if first.read_bytes() == second.read_bytes():
                bytes_same += 1
            a, b = load_graph(args.graphs, n), load_graph(tmp / "graphs", n)
            if graph_digest(without_code_identity(a)) == graph_digest(without_code_identity(b)):
                same += 1
            else:
                different.append(n)
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    largest = max(sum(rows[n]["nodes"].values()) for n in prs)
    print(f"{same} of {len(prs)} graphs identical on rebuild, the largest with {largest:,} nodes. "
          f"Pickle bytes identical: {bytes_same}.")
    if different:
        print(f"  different: {different}")
    save_result("rebuild", {"prs": len(prs), "identical": same, "pickle_bytes_identical": bytes_same,
                            "different": different, "largest_nodes": largest})
    return 0 if same == len(prs) else 1


# --------------------------------------------------------------------------- inherited

def file_features(graph: dict) -> dict:
    x = np.asarray(graph["file"]["x"], dtype=np.float32).reshape(len(graph["file"]["filenames"]), -1)
    return dict(zip(graph["file"]["filenames"], x))


def inherited_differences(new: dict, old: dict) -> list:
    """What differs between the inherited parts of a version 6 and a Stage 1 graph, up to file order."""
    out = []
    for node_type in ("pr", "author", "commit"):
        a = np.asarray(new[node_type]["x"], dtype=np.float32)
        b = np.asarray(old[node_type]["x"], dtype=np.float32)
        if a.size != b.size or (a.size and not np.array_equal(a.reshape(len(a), -1), b.reshape(len(b), -1))):
            out.append(f"{node_type} features")
    if list(new["author"]["identifiers"]) != list(old["author"]["identifiers"]):
        out.append("authors")
    fa, fb = file_features(new), file_features(old)
    if set(fa) != set(fb):
        out.append("file set")
    elif any(not np.array_equal(fa[p], fb[p]) for p in fa):
        out.append("file features")
    else:
        key = ("file", "modified_by", "commit")

        def linked(g):
            return {(g["file"]["filenames"][f], c) for f, c in zip(*g[key]["edge_index"].tolist())}

        if linked(new) != linked(old):
            out.append("file to commit edges")
    return out


def commits_in_change(graph: dict, repo: Path) -> int:
    """Commits in the PR's own history in the clone, which may exceed the stored ones (issue 31)."""
    build = graph["build"]
    out = subprocess.run(["git", "-C", str(repo), "rev-list", "--count", f"{build['base']}..{build['head']}"],
                         capture_output=True, text=True)
    return int(out.stdout.strip()) if out.returncode == 0 else -1


def inherited(args) -> int:
    prs = [n for n in pr_numbers(args.graphs) if (args.stage1 / f"PR_{n}.pkl").is_file()]
    if not prs:
        raise SystemExit(f"No PRs shared by {args.graphs} and {args.stage1}")
    single = equal = 0
    lost, reasons, examples = [], {}, {}
    for n in prs:
        new = load_graph(args.graphs, n)
        old = load_graph(args.stage1, n)
        if new["commit"]["num_nodes"] != 1 or old["commit"]["num_nodes"] != 1:
            continue
        single += 1
        what = inherited_differences(new, old)
        if not what:
            equal += 1
        elif commits_in_change(new, args.repo_path) > 1:
            lost.append(n)
        else:
            for w in what:
                reasons[w] = reasons.get(w, 0) + 1
                examples.setdefault(w, []).append(n)
    unexplained = single - equal - len(lost)
    print(f"{single} PRs with one stored commit: {equal} equal to Stage 1 up to file order, {len(lost)} lost a "
          f"commit when they were collected, {unexplained} other")
    for w, count in sorted(reasons.items(), key=lambda kv: -kv[1]):
        print(f"  {w}: {count} PRs, for example {examples[w][:6]}")
    save_result("inherited", {"single_commit_prs": single, "equal": equal, "lost_commit": lost,
                              "differences": reasons, "examples": {w: e[:6] for w, e in examples.items()}})
    return 1 if unexplained else 0


# --------------------------------------------------------------------------- unseen

METHOD_KINDS = ("method_declaration", "constructor_declaration", "compact_constructor_declaration")


def code_tokens(source: bytes, root, skip_methods: bool = False) -> list:
    """The tokens under a syntax node in order, without comments, and without the methods inside it if asked."""
    out, stack = [], [root]
    while stack:
        node = stack.pop()
        if node.type in ("line_comment", "block_comment"):
            continue
        if skip_methods and node.type in METHOD_KINDS and node.id != root.id:
            continue
        if node.child_count == 0:
            if node.end_byte > node.start_byte:
                out.append((node.type, source[node.start_byte:node.end_byte]))
        else:
            stack.extend(reversed(node.children))
    return out


def stray_semicolons_only(a: list, b: list) -> bool:
    """Whether two token lists differ in nothing but the number of semicolons."""
    ca, cb = Counter(a), Counter(b)
    return set((ca - cb) | (cb - ca)) == {(";", b";")}


SEEN_AS = ("same bytes", "comments or whitespace", "stray semicolon", "code changed")


def classify_unseen(before: bytes, after: bytes, language) -> str:
    """Why a changed Java file has no method node, as one of SEEN_AS."""
    import tree_sitter
    if before == after:
        return "same bytes"
    parser = tree_sitter.Parser(language)
    a, b = (code_tokens(source, parser.parse(source).root_node) for source in (before, after))
    if a == b:
        return "comments or whitespace"
    return "stray semicolon" if stray_semicolons_only(a, b) else "code changed"


def java_sides(graph: dict, clone):
    """The (file index, path, base bytes, head bytes) of a graph's Java files, as the build compared them."""
    for i, (path, old, status) in enumerate(zip(graph["file"]["filenames"], graph["file"]["old_paths"],
                                                graph["file"]["status"])):
        if not path.endswith(".java"):
            continue
        if old and not old.endswith(".java") and status != "removed":
            status = "added"                                        # ported from another language
        yield (i, path, clone.file_at(graph["build"]["base"], old or path) if status != "added" else None,
               clone.file_at(graph["build"]["head"], path) if status != "removed" else None)


def unseen(args) -> int:
    from ast_pipeline.parse import JavaParser
    from ast_pipeline.source_provider import PRClone

    language = JavaParser(strict=True).language
    java, found, changed = 0, Counter(), []
    with PRClone(args.repo_path) as clone:
        for n in pr_numbers(args.graphs):
            g = load_graph(args.graphs, n)
            with_nodes = set(g["method"]["file_index"].tolist())
            for i, path, before, after in java_sides(g, clone):
                java += 1
                if i in with_nodes:
                    continue
                kind = classify_unseen(before or b"", after or b"", language)
                found[kind] += 1
                if kind == "code changed":
                    changed.append((n, path))
    total = sum(found.values())
    print(f"{java} Java files, {total} without a method node: " +
          ", ".join(f"{found[k]} {k}" for k in SEEN_AS if found[k]))
    for n, path in changed[:20]:
        print(f"  code changed and not shown: PR {n} {path}")
    save_result("unseen", {"java_files": java, "without_method_node": total, "kinds": dict(found),
                           "not_shown": changed[:50]})
    return 1 if changed else 0


# --------------------------------------------------------------------------- methods

TYPE_KINDS = ("class_declaration", "interface_declaration", "enum_declaration", "record_declaration",
              "annotation_type_declaration")
FILE_SCOPE = "<file-scope>"


def method_key(source: bytes, node) -> tuple:
    """
    A method's place and signature: the types and methods around it without the top-level type, so a
    renamed class does not rename its methods, then its kind, name and parameter types.
    """
    def text(n):
        return source[n.start_byte:n.end_byte] if n is not None else b"?"

    place, around = [], node.parent
    while around is not None:
        if around.type in TYPE_KINDS + METHOD_KINDS + ("enum_constant",):
            place.append(text(around.child_by_field_name("name")))
        elif around.type == "object_creation_expression":
            place.append(b"new " + text(around.child_by_field_name("type")))
        elif around.type == "lambda_expression":
            place.append(b"lambda")
        around = around.parent
    parameters = node.child_by_field_name("parameters")
    types = []
    for p in parameters.named_children if parameters is not None else ():
        kind = p.child_by_field_name("type")
        if kind is not None:
            types.append(b"".join(text(kind).split()))
        elif p.type == "spread_parameter":
            types.append(b"".join(text(p).split()[:-1]))
    return tuple(place[:-1]), node.type, text(node.child_by_field_name("name")), tuple(types)


class JavaSide:
    """One version of a Java file: its tree and its methods by place and signature."""

    def __init__(self, source: bytes, language):
        import tree_sitter
        self.source = source
        self.root = tree_sitter.Parser(language).parse(source).root_node
        query = tree_sitter.Query(language, " ".join(f"({kind}) @method" for kind in METHOD_KINDS))
        self.methods = tree_sitter.QueryCursor(query).captures(self.root).get("method", [])
        self.by_key: dict = {}
        for node in self.methods:
            self.by_key.setdefault(method_key(source, node), []).append(node)

    def own(self, node) -> list:
        return code_tokens(self.source, node, skip_methods=True)

    def text(self, node) -> bytes:
        return self.source[node.start_byte:node.end_byte]


def span_of(node) -> tuple:
    return node.start_byte, node.end_byte


def pair_equal(b: JavaSide, bs: list, h: JavaSide, hs: list) -> tuple:
    """The methods of one place and signature that are equal on both sides, and the rest of each side."""
    if len(bs) == 1 and len(hs) == 1 and b.text(bs[0]) == h.text(hs[0]):
        return [(bs[0], hs[0])], [], []
    free: dict = {}
    for node in bs:
        free.setdefault(tuple(b.own(node)), []).append(node)
    equal, rest = [], []
    for node in hs:
        twins = free.get(tuple(h.own(node)))
        if twins:
            equal.append((twins.pop(0), node))
        else:
            rest.append(node)
    return equal, [node for nodes in free.values() for node in nodes], rest


def compare_methods(base, head, shown_base: set, shown_head: set, scope_shown: bool, language) -> tuple:
    """
    (counts, misses) for one Java file. `base` and `head` are its bytes or None, `shown_*` the byte spans of
    its method nodes on each side, `scope_shown` whether it has a file-scope node. A miss is (what, base span,
    head span).
    """
    count, misses = Counter(), []
    sides = [JavaSide(s, language) if s is not None else None for s in (base, head)]
    if base is None or head is None:
        (side, shown, what) = (sides[1], shown_head, "added") if base is None else (sides[0], shown_base, "deleted")
        for node in side.methods:
            count["added or deleted"] += 1
            if span_of(node) not in shown:
                misses.append((what, None, span_of(node)) if base is None else (what, span_of(node), None))
        return count, misses

    b, h = sides
    one_sided = []
    for key in sorted(set(b.by_key) | set(h.by_key)):
        equal, bs, hs = pair_equal(b, b.by_key.get(key, []), h, h.by_key.get(key, []))
        for x, y in equal:
            count["unchanged"] += 1
            count["unchanged with a node"] += span_of(x) in shown_base or span_of(y) in shown_head
        if len(bs) == 1 and len(hs) == 1:
            if stray_semicolons_only(b.own(bs[0]), h.own(hs[0])):
                count["stray semicolons"] += 1
                continue
            count["changed"] += 1
            if span_of(bs[0]) not in shown_base and span_of(hs[0]) not in shown_head:
                misses.append(("changed", span_of(bs[0]), span_of(hs[0])))
        else:
            one_sided += [("deleted", b, node, h, shown_base) for node in bs]
            one_sided += [("added", h, node, b, shown_head) for node in hs]
    for what, side, node, other, shown in one_sided:
        if span_of(node) in shown:
            count["added or deleted"] += 1
            continue
        tokens = side.own(node)
        if any(other.own(o) == tokens for o in other.methods):
            # the differ paired it with an equal method of the other version: a place that was renamed, or a copy
            count["same method in another place"] += 1
            continue
        count["added or deleted"] += 1
        misses.append((what, None, span_of(node)) if what == "added" else (what, span_of(node), None))

    before, after = b.own(b.root), h.own(h.root)
    if before == after:
        count["file code unchanged"] += 1
        count["file code unchanged with a node"] += scope_shown
    elif not stray_semicolons_only(before, after):
        count["file code changed"] += 1
        if not scope_shown:
            misses.append(("file code", None, None))
    return count, misses


def methods(args) -> int:
    from ast_pipeline.parse import JavaParser
    from ast_pipeline.source_provider import PRClone

    language = JavaParser(strict=True).language
    count, missed = Counter(), []
    with PRClone(args.repo_path) as clone:
        for n in pr_numbers(args.graphs):
            g = load_graph(args.graphs, n)
            m = g["method"]
            for i, path, base, head in java_sides(g, clone):
                if base == head:
                    continue
                rows = np.flatnonzero(m["file_index"] == i)
                scope = [r for r in rows if m["names"][r] == FILE_SCOPE]
                real = [r for r in rows if m["names"][r] != FILE_SCOPE]
                shown_base = {tuple(int(v) for v in m["before_span"][r][2:4]) for r in real}
                shown_head = {tuple(int(v) for v in m["span"][r][2:4]) for r in real}
                c, misses = compare_methods(base, head, shown_base, shown_head, bool(scope), language)
                count.update(c)
                missed += [[n, path, *miss] for miss in misses]
    print(f"{count['changed']:,} changed methods, {count['added or deleted']:,} added or deleted, "
          f"{count['file code changed']:,} files with a change outside methods: {len(missed)} without a node")
    print(f"{count['unchanged']:,} unchanged methods, {count['unchanged with a node']:,} of them with a node")
    for n, path, what, before, after in missed[:20]:
        print(f"  no node: PR {n} {path} {what} base {before} head {after}")
    save_result("methods", {"counts": dict(count), "missed": len(missed),
                            "missed_by_kind": dict(Counter(m[2] for m in missed)), "examples": missed[:50]})
    return 1 if missed else 0


# --------------------------------------------------------------------------- d6

def d6(args) -> int:
    runs = {}
    for setting in ("D", "D_mean"):
        aucs = {}
        for seed in args.seeds:
            path = args.gnn / "S9" / setting / f"seed{seed}" / "predictions.csv"
            if not path.is_file():
                raise SystemExit(f"Missing {path}. Train D and D_mean on seeds {args.seeds} first.")
            val = read_predictions(path)["val"]
            aucs[seed] = safe_auc(val["label"], val["prob"])
        runs[setting] = aucs
    mean = {s: float(np.mean(list(a.values()))) for s, a in runs.items()}
    margin = mean["D_mean"] - mean["D"]
    decision = "mean" if margin >= D6_MARGIN else "max"
    for setting, aucs in runs.items():
        print(f"{setting:7s} validation AUC {mean[setting]:.4f}  ({', '.join(f'{s}: {v:.4f}' for s, v in aucs.items())})")
    print(f"mean minus max {margin:+.4f}, the rule needs +{D6_MARGIN:.2f} to replace max: in_method uses {decision}")
    save_result("d6", {"seeds": list(args.seeds), "validation_auc": runs, "mean_minus_max": margin,
                       "margin_needed": D6_MARGIN, "decision": decision})
    return 0


# --------------------------------------------------------------------------- summary

def summary(args) -> int:
    build_file = args.graphs / "build_summary.json"
    if not build_file.is_file():
        raise SystemExit(f"No {build_file}. Run build_all_graphs.py --summarise --output-dir {args.graphs} first.")
    b = json.loads(build_file.read_text(encoding="utf-8"))
    checks = json.loads(RESULTS.read_text(encoding="utf-8")) if RESULTS.is_file() else {}
    config = json.loads((args.graphs / "build_config.json").read_text(encoding="utf-8"))
    commit = commit_of_pipeline(config["pipeline_digest"])
    args.out.write_text(report_text(b, checks, config, args.graphs, commit), encoding="utf-8")
    print(f"wrote {args.out}")
    if commit is None:
        print("No commit holds the code these graphs were built with. Commit it, then run this again.")
    return 0


def pipeline_digest_at(commit: str, repo: Path) -> str:
    """pr_graph.pipeline_digest() of a commit's files instead of the working tree's."""
    from pr_graph import PIPELINE_FILES
    h = hashlib.sha256()
    for rel in PIPELINE_FILES:
        shown = subprocess.run(["git", "-C", str(repo), "show", f"{commit}:{rel}"], capture_output=True)
        if shown.returncode != 0:
            return ""
        h.update(rel.encode() + b"\0" + shown.stdout.replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()[:16]


def commit_of_pipeline(digest: str, repo: Path = REPO, newest: int = 20):
    """
    The commit whose graph-shaping files have this digest, or None. The commit a graph records is the one
    checked out when it was built, which may have had local edits on top. The digest is of the code itself.
    """
    from pr_graph import PIPELINE_FILES
    log = subprocess.run(["git", "-C", str(repo), "log", f"-{newest}", "--format=%H", "--", *PIPELINE_FILES],
                         capture_output=True, text=True)
    return next((c for c in log.stdout.split() if pipeline_digest_at(c, repo) == digest), None)


def report_text(b: dict, checks: dict, config: dict, folder: Path, commit) -> str:
    def n(x):
        return f"{x:,.0f}"

    code = f"the code of commit {commit[:8]}" if commit else "code that is not committed yet"

    out = ["# S9 build check\n\n",
           "This page reports the version 6 graphs of the Kafka corpus (method and AST nodes from each PR's "
           "real change) and the checks on them. It is written by `study/s9_checks.py summary`. "
           "The plan is `docs/studies/S9_BUILD_PLAN.md`.\n\n",
           "## What was built\n\n",
           f"Graphs `{folder.name}`, graph version {config['graph_version']}, pipeline {config['pipeline_digest']} "
           f"({code}), lizard {config['versions'].get('lizard')}, "
           f"tree-sitter {config['versions'].get('tree-sitter')}, "
           f"tree-sitter-java {config['versions'].get('tree-sitter-java')}, {config.get('git_version')}.\n\n",
           "| Outcome | PRs |\n|---|---:|\n"]
    out += [f"| {status} | {n(count)} |\n" for status, count in sorted(b["statuses"].items())]
    if b["skip_and_error_reasons"]:
        out.append("\n| Why a PR was not built | PRs |\n|---|---:|\n")
        out += [f"| {reason} | {n(count)} |\n" for reason, count in b["skip_and_error_reasons"].items()]
    share = 100 * b["without_java"] / max(b["graphs"], 1)
    out.append(f"\n{n(b['graphs'])} graphs. {n(b['with_java'])} PRs change Java and {n(b['without_java'])} "
               f"({share:.1f}%) do not, so their method and ast types are empty (decision D7). "
               f"{n(b['graphs_over_100k_nodes'])} graphs have more than 100,000 nodes.\n\n")
    out.append("| Nodes per graph | median | p90 | p99 | max |\n|---|---:|---:|---:|---:|\n")
    rows = [("all types", b["nodes_per_graph"])] + list(b["nodes_per_type"].items())
    out += [f"| {name} | {n(p['p50'])} | {n(p['p90'])} | {n(p['p99'])} | {n(p['max'])} |\n"
            for name, p in rows if p.get("n")]
    out.append("\n| Sub-tokens per node | nodes | 99th percentile | nodes over it | tokens cut | max |\n"
               "|---|---:|---:|---:|---:|---:|\n")
    out += [f"| {t} | {n(p['nodes'])} | {p['p99_tokens_per_node']} | {p['share_nodes_truncated']:.2%} | "
            f"{p['share_tokens_cut']:.2%} | {p['max_tokens_per_node']} |\n"
            for t, p in b["tokens"].items() if p.get("nodes")]
    t = b["totals"]
    out.append(f"\nFiles {n(t.get('files', 0))}, of them Java {n(t.get('java_files', 0))}. Java files with a missing "
               f"side {n(t.get('missing_sides', 0))}, over the parse error budget {n(t.get('parse_failed_files', 0))}, "
               f"diffed without the bottom-up phase {n(t.get('degraded_files', 0))}. Merge-commit rows outside the "
               f"real change {n(t.get('cleaning_merge_rows_dropped', 0))}, kept "
               f"{n(t.get('cleaning_merge_rows_kept', 0))}. Files without a commit edge "
               f"{n(t.get('cleaning_files_without_commit', 0))}. Pickles {t.get('pickle_bytes', 0) / 1e6:,.0f} MB, "
               f"{b['seconds_per_pr']} s per PR.\n\n")
    out.append("## Checks\n\n| Check | Result | Date |\n|---|---|---|\n")
    out += [f"| {name} | {text} | {date_} |\n" for name, text, date_ in check_lines(checks)]
    inherited_ = checks.get("inherited")
    if inherited_ and inherited_["differences"]:
        out.append("\nPRs with one stored commit that differ from Stage 1 and lost no commit:\n\n"
                   "| Difference | PRs | Examples |\n|---|---:|---|\n")
        for what, count in sorted(inherited_["differences"].items(), key=lambda kv: -kv[1]):
            out.append(f"| {what} | {n(count)} | {', '.join(map(str, inherited_['examples'][what][:4]))} |\n")
    return "".join(out)


def check_lines(checks: dict):
    def line(key, text):
        c = checks.get(key)
        return (key, text(c) if c else "not run", c["date"] if c else "")

    def verdict(ok):
        return "pass" if ok else "**differs**"

    yield line("s4-diff", lambda c: f"{verdict(not c['differences'])}: {c['prs']} PRs, {c['columns']} columns, "
                                    f"{c['differences']} differences")
    yield line("legacy", lambda c: f"{verdict(c['identical'] == c['prs'])}: {c['identical']} of {c['prs']} "
                                   "Stage 1 graphs identical")
    yield line("rebuild", lambda c: f"{verdict(c['identical'] == c['prs'])}: {c['identical']} of {c['prs']} graphs "
                                    f"identical when built again, largest {c['largest_nodes']:,} nodes, "
                                    f"{c['pickle_bytes_identical']} with identical bytes")
    yield line("inherited", lambda c: f"{verdict(not sum(c['differences'].values()))}: {c['equal']:,} of "
                                      f"{c['single_commit_prs']:,} PRs with one stored commit equal "
                                      f"Stage 1 up to file order, {len(c['lost_commit'])} lost a commit when they "
                                      f"were collected, {sum(c['differences'].values())} other differences")
    yield line("unseen", lambda c: f"{verdict(not c['not_shown'])}: {c['without_method_node']:,} of "
                                   f"{c['java_files']:,} Java files have no method node, "
                                   f"{c['kinds'].get('code changed', 0)} of them with a code change")
    yield line("methods", lambda c: f"{verdict(not c['missed'])}: {c['counts'].get('changed', 0):,} changed methods, "
                                    f"{c['counts'].get('added or deleted', 0):,} added or deleted and "
                                    f"{c['counts'].get('file code changed', 0):,} files changed outside methods, "
                                    f"{c['missed']} of them without a node. "
                                    f"{c['counts'].get('unchanged with a node', 0):,} of "
                                    f"{c['counts'].get('unchanged', 0):,} unchanged methods have one")
    yield line("d6",lambda c: f"in_method uses {c['decision']}: mean minus max {c['mean_minus_max']:+.4f}, "
                               f"the rule needs {c['margin_needed']:+.2f}")


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest="command", required=True)

    p = sub.add_parser("s4-diff", help="compare an S4 sample run with the committed S4 results")
    p.add_argument("--sample", type=Path, default=OUTPUTS / "s4_dry" / "kafka_reproduce.csv")
    p.add_argument("--full", type=Path, default=DATA / "kafka_reproduce.csv")
    p.set_defaults(func=s4_diff)

    p = sub.add_parser("legacy", help="build Stage 1 graphs again and compare them with the stored ones")
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--stage1", type=Path, default=STAGE1_GRAPHS)
    p.set_defaults(func=legacy)

    p = sub.add_parser("rebuild", help="build a sample of version 6 graphs again and compare")
    p.add_argument("--n", type=int, default=50)
    p.add_argument("--graphs", type=Path, default=S9_GRAPHS)
    p.add_argument("--repo-path", type=Path, default=CLONE)
    p.add_argument("--tmp", type=Path, default=None, help="folder for the temporary rebuild")
    p.add_argument("--allow-version-mismatch", action="store_true")
    p.set_defaults(func=rebuild)

    p = sub.add_parser("inherited", help="compare the inherited node types with Stage 1 for single-commit PRs")
    p.add_argument("--graphs", type=Path, default=S9_GRAPHS)
    p.add_argument("--stage1", type=Path, default=STAGE1_GRAPHS)
    p.add_argument("--repo-path", type=Path, default=CLONE)
    p.set_defaults(func=inherited)

    p = sub.add_parser("unseen", help="Java files without a method node must not have changed code")
    p.add_argument("--graphs", type=Path, default=S9_GRAPHS)
    p.add_argument("--repo-path", type=Path, default=CLONE)
    p.set_defaults(func=unseen)

    p = sub.add_parser("methods", help="every changed method must have a method node")
    p.add_argument("--graphs", type=Path, default=S9_GRAPHS)
    p.add_argument("--repo-path", type=Path, default=CLONE)
    p.set_defaults(func=methods)

    p = sub.add_parser("d6", help="apply the D6 rule to the validation AUC of D and D_mean")
    p.add_argument("--gnn", type=Path, default=OUTPUTS / "gnn")
    p.add_argument("--seeds", type=lambda s: [int(x) for x in s.split(",")], default=[42, 43, 44])
    p.set_defaults(func=d6)

    p = sub.add_parser("summary", help="write study/data/S9_build_check.md")
    p.add_argument("--graphs", type=Path, default=S9_GRAPHS)
    p.add_argument("--out", type=Path, default=REPORT)
    p.set_defaults(func=summary)

    args = parser.parse_args()
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
