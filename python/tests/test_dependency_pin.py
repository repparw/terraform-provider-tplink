"""Offline lock contract; the CI pre-install check verifies the actual remote."""
import json
import sys
from pathlib import Path
import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from check_dependency_pin import check  # noqa: E402


def test_expected_sha_matches_python_dependency():
    lock = check(Path(__file__).resolve().parents[2], remote=False)
    assert lock == {
        "repository": "AlexandrErohin/TP-Link-Archer-C6U",
        "ref": "refs/tags/v5.48.0",
        "commit": "2524f5819dc5ac6763257ca967674f0ad5821177",
    }


def test_dependency_ref_mismatch_fails(tmp_path):
    python = tmp_path / "python"
    python.mkdir()
    root = Path(__file__).resolve().parents[2]
    lock = check(root, remote=False)
    (python / "dependency-lock.json").write_text(json.dumps(dict(lock, commit="0" * 40)))
    (python / "pyproject.toml").write_bytes((root / "python" / "pyproject.toml").read_bytes())
    with pytest.raises(ValueError, match="differs"):
        check(tmp_path, remote=False)
