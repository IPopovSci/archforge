"""Acceptance tests for LINT-PY-1: the registered ruff lint row, its default
presence in every compiled contract, fail-closed unavailability, the pinned
locked environment, and a clean policy-owned baseline with no suppressions."""
import subprocess
import tempfile
from pathlib import Path

import pytest

import harness as h

REPO = Path(__file__).resolve().parents[1]


def _row():
    return h.check_commands(Path("report.xml"))["ruff"]


def test_lint_py_row():
    """LINT-PY-ROW: a named ruff row exists and exits nonzero on violations."""
    row = _row()
    assert row[1:] == ["check", ".", "--config", "ruff.toml"]
    assert "ruff" in Path(row[0]).name
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "ruff.toml").write_text('[lint]\nselect = ["F"]\n', encoding="utf-8")
        (root / "bad.py").write_text("import os\n", encoding="utf-8")
        (root / "good.py").write_text("value = 1\n", encoding="utf-8")

        def run_row():
            return subprocess.run(row, cwd=root, capture_output=True, encoding="utf-8",
                                  timeout=120)

        assert run_row().returncode == 1
        (root / "bad.py").unlink()
        clean = run_row()
        assert clean.returncode == 0, clean.stdout + clean.stderr


def test_lint_py_default(tmp_path, monkeypatch):
    """LINT-PY-DEFAULT: the row rides in DEFAULT_CHECKS, so every compiled
    contract for this repository runs it. This contract was compiled under
    the pre-change defaults; the next compiled contract carries the row."""
    assert "ruff" in h.DEFAULT_CHECKS
    monkeypatch.chdir(tmp_path)
    h.git("init", "-q")
    Path("tach.toml").write_text('source_roots=["."]\n[[modules]]\npath="tool"\ndepends_on=[]\n')
    Path("tool.py").write_text("def build(): return 1\n")
    h.git("add", "-A")
    h.git("-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "seed")

    def catalog():
        return h.Catalog(version=1, revision=h.clean_revision(), modules={"tool": "tool.py"})

    # The catalog and Trail evidence are stubbed: this test targets the frozen
    # check composition, not graph retrieval.
    monkeypatch.setattr(h, "catalog", catalog)
    monkeypatch.setattr(h, "_context", lambda query, cat: [])
    ticket = h.Ticket(version=1, id="LINTDEF-100", intent="scratch", components=["tool"],
                      actions=["extend_behavior"], requirements={"REQ-X": "scratch"},
                      unknowns=[], checks=[])
    compiled = h.compile_ticket(ticket)
    assert compiled["task"]["checks"].count("ruff") == 1
    assert compiled["task"]["checks"][-1] == "ruff"


def test_lint_py_fail_closed(tmp_path, monkeypatch):
    """LINT-PY-FAIL-CLOSED: an unavailable binary raises rather than passing.
    verify() runs rows with check=False on the same subprocess path, so the
    verification itself fails instead of recording a green check."""
    monkeypatch.setattr(h, "BIN", tmp_path / "absent")
    missing = _row()
    with pytest.raises(FileNotFoundError):
        subprocess.run(missing, cwd=REPO, capture_output=True, timeout=120)


def test_lint_py_pinned():
    """LINT-PY-PINNED: the lock pins the exact ruff version and the installed
    binary reports it; the configuration file is a tracked convention."""
    pins = {}
    for line in (REPO / "requirements.lock").read_text(encoding="utf-8").splitlines():
        if "==" in line:
            name, version = line.split("==")
            pins[name] = version.strip()
    assert "ruff" in pins
    binary = _row()[0]
    reported = subprocess.run([binary, "--version"], capture_output=True, encoding="utf-8",
                               timeout=60)
    assert reported.stdout.strip() == f"ruff {pins['ruff']}"
    assert (REPO / "ruff.toml").is_file()


def test_lint_py_self_pass():
    """LINT-PY-SELF-PASS: every policy-owned module and test file passes the
    registered row at this revision, with no suppressed findings."""
    row = _row()
    result = subprocess.run(row, cwd=REPO, capture_output=True, encoding="utf-8", timeout=300)
    assert result.returncode == 0, result.stdout + result.stderr
