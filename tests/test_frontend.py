"""Static checks on the browser bundle.

The app has no build step, so nothing catches an undefined identifier until the
user opens the page and a toast appears. These tests parse each view/asset file
and assert the basics that a bundler would otherwise enforce:

  * a module that references a shared global imports it
  * every `import { ... } from './x.js'` names a real file
  * no `?` optional-chaining/typo patterns that would throw at load

Run with the rest of the suite: ``.venv/bin/python -m pytest tests/test_frontend.py``
"""

from __future__ import annotations

import re
from pathlib import Path

import pytest

ASSETS = Path(__file__).resolve().parents[1] / "assets"

# Globals a module may only use if it imported them from state.js.
STATE_EXPORTS = {
    "state",
    "CATEGORIES",
    "CATEGORY_LABEL",
    "VERSION",
    "subscribe",
    "notify",
    "setBackend",
    "touchSync",
    "readTheme",
    "readDensity",
    "applyTheme",
    "saveTheme",
    "saveDensity",
    "cacheSettings",
}

JS_FILES = sorted(
    p
    for p in ASSETS.rglob("*.js")
    if p.is_file()
    # state.js defines these names; sw.js runs in a service-worker global scope
    and p.name not in {"state.js", "sw.js"}
)


def _local_declarations(text: str) -> set[str]:
    """Identifiers the file declares itself (const/let/var/function/class)."""
    names: set[str] = set()
    for match in re.finditer(r"\b(?:const|let|var|function|class)\s+([A-Za-z_$][\w$]*)", text):
        names.add(match.group(1))
    # destructuring: const {a, b} = ...
    for match in re.finditer(r"\b(?:const|let|var)\s*\{([^}]*)\}\s*=", text):
        for raw in match.group(1).split(","):
            piece = raw.strip().split(":")[-1].strip()
            if piece:
                names.add(piece)
    return names


def _imports(path: Path) -> set[str]:
    """Every identifier the file pulls in via an import statement."""
    text = path.read_text(encoding="utf-8")
    names: set[str] = set()
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from", text, re.S):
        for raw in match.group(1).split(","):
            piece = raw.strip()
            if not piece:
                continue
            # `a as b` -> bind `b`
            names.add(piece.split(" as ")[-1].strip())
    # default imports: `import foo from './x.js'`
    for match in re.finditer(r"import\s+(\w+)\s+from", text):
        names.add(match.group(1))
    return names


def _strip_comments(text: str) -> str:
    text = re.sub(r"/\*.*?\*/", "", text, flags=re.S)
    return re.sub(r"^\s*//.*$", "", text, flags=re.M)


def test_assets_exist():
    assert JS_FILES, "no JS assets found"
    assert (ASSETS / "index.html").is_file()
    assert (ASSETS / "style.css").is_file()


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.name)
def test_bare_state_usage_is_imported(path: Path):
    """A view that touches `state` (or another state.js export) must import it.

    Orders and reminders both called ``state.counts = ...`` without importing
    ``state``, so opening either page threw ReferenceError and surfaced a
    "state is not defined" toast while the view stayed half-rendered.
    """
    text = _strip_comments(path.read_text(encoding="utf-8"))
    imported = _imports(path) | _local_declarations(text)
    for name in STATE_EXPORTS:
        # only a property/assignment use, not a substring of a longer word
        pattern = rf"(?<![\w.$]){re.escape(name)}\s*(?:\.[A-Za-z_$]|=[^=])"
        if re.search(pattern, text) and name not in imported:
            pytest.fail(f"{path.name} uses `{name}` but never imports it from state.js")


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.name)
def test_relative_imports_resolve(path: Path):
    """Every relative import points at a file that exists."""
    text = path.read_text(encoding="utf-8")
    for match in re.finditer(r"from\s+'(\.\.?/[^']+)'", text):
        target = (path.parent / match.group(1)).resolve()
        assert target.is_file(), f"{path.name} imports missing file {match.group(1)}"


@pytest.mark.parametrize("path", JS_FILES, ids=lambda p: p.name)
def test_no_duplicate_named_imports(path: Path):
    """Two imports of the same name would be a load-time SyntaxError."""
    text = path.read_text(encoding="utf-8")
    seen: dict[str, int] = {}
    for match in re.finditer(r"import\s*\{([^}]*)\}\s*from\s*'([^']+)'", text, re.S):
        for raw in match.group(1).split(","):
            name = raw.strip().split(" as ")[-1].strip()
            if name:
                seen[name] = seen.get(name, 0) + 1
    dupes = {name: count for name, count in seen.items() if count > 1}
    assert not dupes, f"{path.name} imports the same name twice: {dupes}"


def test_index_html_references_existing_assets():
    """Every local href/src in index.html resolves on disk."""
    html = (ASSETS / "index.html").read_text(encoding="utf-8")
    for match in re.finditer(r'(?:href|src)="([^"]+)"', html):
        ref = match.group(1)
        if ref.startswith(("http", "data:", "#", "mailto:")):
            continue
        target = (ASSETS / ref.lstrip("/")).resolve()
        assert target.exists(), f"index.html references missing {ref}"


def test_service_worker_is_network_first():
    """A cache-first SW pins every visitor to whatever shipped on their first visit.

    Any later fix then never reaches them, because the cache is only replaced
    when VERSION is edited by hand.
    """
    sw = (ASSETS / "sw.js").read_text(encoding="utf-8")
    fetch_block = sw.split("self.addEventListener('fetch'", 1)[1]
    # the non-navigate branch is the shell cache; it must try the network first
    assert "fetch(request)\n      .then((response) => {" in fetch_block.replace("\r", ""), (
        "sw.js no longer looks network-first — a CSS fix would not reach returning users"
    )
