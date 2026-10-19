"""Token-aware line selection and method localization for PR-SZZ.

Pygments and PyDriller/Lizard replace the paper's ANTLR-based extractor.
Git blame retains the original line numbers across renames and prior edits.
"""

from difflib import SequenceMatcher
import re

from pygments import lex
from pygments.lexers import get_lexer_for_filename
from pygments.token import Comment, Text
from pygments.util import ClassNotFound


def code_lines(source, filename):
    try:
        lexer = get_lexer_for_filename(filename, stripnl=False, ensurenl=False)
    except ClassNotFound:
        return None
    lines = ['']
    for kind, value in lex(source or '', lexer):
        chunks = value.split('\n')
        for index, chunk in enumerate(chunks):
            if index:
                lines.append('')
            if kind in Comment:
                continue
            if kind in Text:
                chunk = re.sub(r'\s+', '', chunk)
            lines[-1] += chunk
    # Import statements do not provide useful blame evidence. A continuation
    # belongs to the import until the parentheses or trailing backslash end.
    importing, depth = False, 0
    for index, raw in enumerate((source or '').splitlines()):
        if re.match(r'^\s*(?:import\b|from\s+\S+\s+import\b|#\s*include\b|using\s+\S+\s*=)', raw):
            importing = True
        if importing:
            lines[index] = ''
            depth += raw.count('(') - raw.count(')')
            importing = depth > 0 or raw.rstrip().endswith('\\')
    return lines


def selected_lines(modification):
    """Return pre-fix lines, including old method bodies for pure additions."""
    filename = modification.new_path or modification.old_path
    before = code_lines(modification.source_code_before, filename)
    after = code_lines(modification.source_code, filename)
    if before is None or after is None:
        return None
    deleted, added = set(), set()
    for tag, start_old, end_old, start_new, end_new in SequenceMatcher(
            None, before, after, autojunk=False).get_opcodes():
        if tag in ('delete', 'replace'):
            deleted.update(i + 1 for i in range(start_old, end_old) if before[i])
        if tag in ('insert', 'replace'):
            added.update(i + 1 for i in range(start_new, end_new) if after[i])
    methods = []
    for method in modification.methods_before:
        if any(method.start_line <= line <= method.end_line for line in deleted):
            methods.append(method.long_name)
    if added:
        # Only expand an added-only method. Existing replacements retain exact
        # removed-line blame, preventing unrelated lines from widening a fix.
        for method in modification.methods:
            if not any(method.start_line <= line <= method.end_line for line in added):
                continue
            old_methods = [old for old in modification.methods_before if old.long_name == method.long_name]
            if len(old_methods) != 1:
                continue
            old = old_methods[0]
            if not any(old.start_line <= line <= old.end_line for line in deleted):
                deleted.update(line for line in range(old.start_line, old.end_line + 1)
                               if line <= len(before) and before[line - 1])
                methods.append(old.long_name)
    return deleted, sorted(set(methods))


def blame_lines(repo, revision, path, lines):
    result = []
    if not lines:
        return result
    for entry in repo.blame_incremental(revision, path, w=True):
        for line in sorted(lines.intersection(entry.linenos)):
            result.append({'line': line, 'commit': entry.commit.hexsha,
                           'original_line': entry.orig_linenos.start + line - entry.linenos.start,
                           'original_file': entry.orig_path})
    return result
