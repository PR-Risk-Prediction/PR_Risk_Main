"""
The package versions that shape code nodes, checked against the project's pins.

lizard computes the method measurements and tree-sitter the syntax trees. A different version of
either can change node features without any error, so graph builds compare the installed versions
with `requirements-graph.txt` and record them in every graph's build record.
"""

from __future__ import annotations

import re
from importlib import metadata
from pathlib import Path
from typing import Dict, Iterable, Optional

REQUIREMENTS = Path(__file__).resolve().parents[2] / "requirements-graph.txt"
CODE_NODE_PACKAGES = ("lizard", "tree-sitter", "tree-sitter-java")


class VersionMismatch(RuntimeError):
    """An installed package that shapes code nodes differs from its pin."""


def _canonical(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def pinned_versions(path: Path = REQUIREMENTS) -> Dict[str, str]:
    """`name==version` pins from a requirements file, by canonical name."""
    pins: Dict[str, str] = {}
    if not path.is_file():
        return pins
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.split("#", 1)[0].strip()
        match = re.match(r"^([A-Za-z0-9_.\-]+)\s*==\s*([^\s;]+)", line)
        if match:
            pins[_canonical(match.group(1))] = match.group(2)
    return pins


def installed_version(name: str) -> Optional[str]:
    try:
        return metadata.version(name)
    except metadata.PackageNotFoundError:
        return None


def check_pinned_versions(packages: Iterable[str] = CODE_NODE_PACKAGES, strict: bool = True,
                          pins: Optional[Dict[str, str]] = None) -> Dict[str, Optional[str]]:
    """
    Installed versions of `packages`. With `strict`, raise VersionMismatch when one is missing
    or differs from its pin. The returned dict goes into the build record either way.
    """
    pins = pinned_versions() if pins is None else pins
    found: Dict[str, Optional[str]] = {}
    problems = []
    for name in packages:
        have = installed_version(name)
        found[_canonical(name)] = have
        want = pins.get(_canonical(name))
        if have is None:
            problems.append(f"{name} is not installed (pinned {want})")
        elif want is not None and have != want:
            problems.append(f"{name} {have} is installed, {want} is pinned")
    if problems and strict:
        raise VersionMismatch(
            "; ".join(problems) + f". Install the pins from {REQUIREMENTS.name}, for example "
            "`python -m pip install lizard==" + pins.get("lizard", "?") + "`, or pass "
            "--allow-version-mismatch to build anyway (the versions are recorded in each graph).")
    return found
