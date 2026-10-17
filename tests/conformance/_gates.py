"""Structural gates for the R10 conformance suite.

Test infrastructure, not shipped code: an AST import walker that maps each
module's relative path to the set of top-level names it imports, so the
gates in ``test_gates.py`` can assert layer purity without grepping source
text (comment strings and identifiers must not false-positive).
"""

from __future__ import annotations

import ast
from pathlib import Path


def _top_level_names(node: ast.Import | ast.ImportFrom) -> set[str]:
    if isinstance(node, ast.Import):
        return {alias.name.split(".")[0] for alias in node.names}
    if node.level:  # relative import; cannot leave its own package tree
        return set()
    if node.module is None:
        return set()
    return {node.module.split(".")[0]}


def _imports_of_file(path: Path) -> set[str]:
    tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
    names: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Import, ast.ImportFrom)):
            names |= _top_level_names(node)
    return names


def imports_of(tree_paths: list[str]) -> dict[str, set[str]]:
    """Map module relpath -> set of top-level imported names.

    Each entry in ``tree_paths`` may be a directory (walked recursively for
    ``*.py`` files) or a single module file. Paths inside a directory are
    reported relative to it; a bare file is reported by its file name.
    ``if TYPE_CHECKING`` imports count: they are still imports.
    """
    imports: dict[str, set[str]] = {}
    for tree_path in tree_paths:
        root = Path(tree_path)
        files = (
            sorted(root.rglob("*.py"))
            if root.is_dir()
            else [root]
        )
        for path in files:
            imports[path.relative_to(root).as_posix()] = _imports_of_file(path)
    return imports
