"""Shared scaffolding for the Archforge test suite.

This file is shared test infrastructure rather than an ordinary test file:
it changes how every test in the repository is collected and run, so the
actual-diff router (harness.profile) reviews conftest edits at the FULL
profile while routine new test files stay on the lightweight path. See
docs/usage/test-suite.md for the suite's maintenance policy.
"""
import shutil
from pathlib import Path

import pytest

import harness

REPO = Path(__file__).resolve().parents[1]


@pytest.fixture
def commit():
    """Commit helper for synthetic repositories, distinct per worktree root."""
    def commit(root, message):
        harness.git("add", "-A", cwd=root)
        harness.git("-c", "user.name=Fixture", "-c", "user.email=fixture@localhost",
                    "commit", "-qm", message, cwd=root)
    return commit


@pytest.fixture
def project(tmp_path, monkeypatch):
    """A clean synthetic repository: one owned module, doc-gate wiring and an
    empty tests directory. The working directory stays inside it."""
    root = tmp_path / "project"
    root.mkdir()
    monkeypatch.chdir(root)
    monkeypatch.delenv("PYTEST_ADDOPTS", raising=False)
    harness.git("init", "-q")
    Path(".gitignore").write_text(".harness/\ngraft/\n__pycache__/\n.pytest_cache/\n.ruff_cache/\n")
    Path("tests").mkdir()
    Path("scripts").mkdir()
    Path("items.py").write_text("def count(items): return len(items)\n")
    Path("tach.toml").write_text(
        'source_roots=["."]\n[[modules]]\npath="items"\ndepends_on=[]\n'
        '[[modules]]\npath="scripts.doc_catalog"\ndepends_on=[]\n'
    )
    shutil.copyfile(REPO / "scripts/doc_catalog.py", "scripts/doc_catalog.py")
    shutil.copyfile(REPO / "ruff.toml", "ruff.toml")
    return root
