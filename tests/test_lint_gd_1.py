"""Acceptance tests for LINT-GD-1: the registered gdlint row, the root
godot.toml convention that gates it by default, the policy-determined lint
scope, fail-closed unavailability and the explicitly revised posture that
gdtoolkit stays absent from the locked harness environment."""
import os
import subprocess
import sys
from pathlib import Path

import harness as h

REPO = Path(__file__).resolve().parents[1]
ADAPTER = REPO / "scripts" / "godot_check.py"


def test_lint_gd_row():
    """LINT-GD-ROW: a named gdlint row exists, mirroring godot_boundaries."""
    commands = h.check_commands(Path("report.xml"))
    assert commands["gdlint"] == [sys.executable,
                                  str(h.INSTALL / "scripts" / "godot_check.py"), "lint", ".",
                                  "--policy", "godot.toml"]


def _game(root):
    root.mkdir(parents=True, exist_ok=True)
    (root / "src").mkdir(exist_ok=True)
    (root / "src" / "hero.gd").write_text("class_name GHero\nextends Node\n",
                                         encoding="utf-8")
    (root / "unmanaged.gd").write_text("class_name GStray\nextends Node\n",
                                       encoding="utf-8")
    (root / "godot.toml").write_text('[[modules]]\npath = "src"\ndepends_on = []\n',
                                     encoding="utf-8")


def test_lint_gd_default(tmp_path, monkeypatch):
    """LINT-GD-DEFAULT: only the root godot.toml convention adds the gate."""
    assert "gdlint" not in h.DEFAULT_CHECKS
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
    ticket = h.Ticket(version=1, id="LINTGD-100", intent="scratch", components=["tool"],
                      actions=["extend_behavior"], requirements={"REQ-X": "scratch"},
                      unknowns=[], checks=[])
    assert "gdlint" not in h.compile_ticket(ticket)["task"]["checks"]
    Path("godot.toml").write_text('[[modules]]\npath = "src"\ndepends_on = []\n')
    h.git("add", "-A")
    h.git("-c", "user.name=Test", "-c", "user.email=test@localhost", "commit", "-qm", "convention")
    with_convention = h.compile_ticket(
        ticket.model_copy(update={"id": "LINTGD-101"}))
    assert "gdlint" in with_convention["task"]["checks"]
    assert with_convention["task"]["checks"].count("gdlint") == 1


def test_lint_gd_convention(tmp_path):
    """LINT-GD-CONVENTION: the policy decides which .gd files lint, and the
    tool's exit code propagates through the adapter."""
    project = tmp_path / "game"
    _game(project)
    (project / "src" / "foe.gd").write_text("class_name GFoe\nextends Node\n",
                                           encoding="utf-8")
    stub = tmp_path / "bin"
    stub.mkdir()
    log = tmp_path / "gdlint.log"
    (stub / "gdlint.cmd").write_text(
        '@echo off\r\necho %* >> "' + str(log) + '"\r\nexit /b 3\r\n', encoding="ascii")
    env = {**os.environ, "PATH": str(stub)}
    result = subprocess.run([sys.executable, str(ADAPTER), "lint", str(project)],
                            capture_output=True, encoding="utf-8", timeout=60, env=env)
    assert result.returncode == 3
    seen = log.read_text(encoding="utf-8")
    assert "src/hero.gd" in seen and "src/foe.gd" in seen
    assert "unmanaged.gd" not in seen


def test_lint_gd_fail_closed(tmp_path):
    """LINT-GD-FAIL-CLOSED: with gdlint unavailable the check fails loudly,
    and a missing convention file is never a silent pass either."""
    project = tmp_path / "game"
    _game(project)
    empty = tmp_path / "empty"
    empty.mkdir()
    env = {**os.environ, "PATH": str(empty)}
    result = subprocess.run([sys.executable, str(ADAPTER), "lint", str(project)],
                            capture_output=True, encoding="utf-8", timeout=60, env=env)
    assert result.returncode == 1
    output = result.stdout + result.stderr
    assert "gdlint" in output and "unavailable" in output
    bare = tmp_path / "bare"
    bare.mkdir()
    result = subprocess.run([sys.executable, str(ADAPTER), "lint", str(bare)],
                            capture_output=True, encoding="utf-8", timeout=60, env=env)
    assert result.returncode == 1
    assert "godot.toml" in result.stdout + result.stderr


def test_lint_gd_env_posture():
    """LINT-GD-ENV-POSTURE: the posture revision is explicit, never silent."""
    text = " ".join((REPO / "docs" / "usage" / "godot.md")
                    .read_text(encoding="utf-8").split())
    assert "gdlint" in text
    assert "fails closed" in text
    assert "absent from the locked harness environment" in text
