"""Agent Skill structure checks against the agentskills.io specification."""
import os
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SKILL = ROOT / "skills" / "payment-settlement-reconciliation"


def frontmatter():
    text = (SKILL / "SKILL.md").read_text(encoding="utf-8")
    m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
    assert m, "SKILL.md must start with YAML frontmatter"
    fields = {}
    for line in m.group(1).splitlines():
        if line and not line.startswith(" ") and ":" in line:
            k, v = line.split(":", 1)
            fields[k.strip()] = v.strip()
    return fields, text


def test_frontmatter_rules():
    f, text = frontmatter()
    assert f["name"] == SKILL.name
    assert re.fullmatch(r"[a-z0-9]+(-[a-z0-9]+)*", f["name"]) and len(f["name"]) <= 64
    assert 0 < len(f["description"]) <= 1024
    assert len(f.get("compatibility", "")) <= 500
    assert set(f) <= {"name", "description", "license", "compatibility", "metadata", "allowed-tools"}
    assert len(text.splitlines()) < 500


def test_referenced_files_exist():
    _, text = frontmatter()
    for ref in re.findall(r"\]\(((?:references|assets|scripts)/[^)]+)\)", text):
        assert (SKILL / ref).is_file(), ref
    for ref in re.findall(r"`((?:assets|scripts)/[\w.\-]+)`", text):
        assert (SKILL / ref).is_file(), ref


def test_official_validator_if_available():
    pytest.importorskip("skills_ref")
    from skills_ref.validator import validate
    assert validate(SKILL) == []


def test_wrapper_runs_engine_from_checkout(tmp_path):
    r = subprocess.run([sys.executable, str(SKILL / "scripts" / "settletrail_run.py"), "--version"],
                       capture_output=True, text=True, env={k: v for k, v in os.environ.items() if k != "PYTHONPATH"})
    assert r.returncode == 0 and "0.1.0" in r.stdout


def test_bundled_config_template_is_valid():
    from settletrail.config import load_config
    cfg = load_config(SKILL / "assets" / "settletrail.toml")
    assert cfg.settlement_lag_days == 3


def test_skill_contains_no_financial_logic():
    """The engine is the single source of financial logic; the skill only locates and calls it."""
    code = (SKILL / "scripts" / "settletrail_run.py").read_text(encoding="utf-8")
    for word in ("Decimal", "minor", "match", "bridge"):
        assert word not in code
