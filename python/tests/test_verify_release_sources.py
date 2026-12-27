"""Offline regression tests for the corresponding-source release gate."""
from io import BytesIO
import hashlib
import json
from pathlib import Path
import sys
import tarfile
from unittest.mock import patch
import zipfile

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from verify_release_sources import verify  # noqa: E402
from collect_release_sources import google_legacy_notice, router_source  # noqa: E402


def tarball(files):
    buffer = BytesIO()
    with tarfile.open(fileobj=buffer, mode="w:gz") as tar:
        for name, data in files.items():
            info = tarfile.TarInfo(name)
            info.size = len(data)
            tar.addfile(info, BytesIO(data))
    return buffer.getvalue()


@pytest.fixture()
def release(tmp_path):
    (tmp_path / "python").mkdir()
    directory = tmp_path / "dist" / "release"
    directory.mkdir(parents=True)
    (tmp_path / "python" / "dependency-lock.json").write_text(
        json.dumps({"commit": "a" * 40})
    )
    provider = tarball({
        "python/tplink_py/__init__.py": b"",
        "python/LICENSE": b"GPL",
        "python/NOTICE.md": b"notices",
    })
    library = tarball({"tplinkrouterc6u/client/sg.py": b"SG"})
    pyvider = b"pyvider-source"
    rows = [
        {"name": "terraform-provider-tplink-python", "source": "sources/provider-repository.tar.gz",
         "license": "GPL-3.0-or-later", "license_files": []},
        {"name": "tplinkrouterc6u", "source": "sources/tplinkrouterc6u-pinned.tar.gz",
         "license": "GPL-3.0-or-later", "license_files": []},
        {"name": "pyvider", "source": "sources/pyvider.tar.gz",
         "source_sha256": hashlib.sha256(pyvider).hexdigest(),
         "license": "", "license_files": ["licenses/pyvider/LICENSE"]},
    ]
    entries = {
        "LICENSE": b"GPL",
        "NOTICE.md": b"notices",
        "sources/provider-repository.tar.gz": provider,
        "sources/tplinkrouterc6u-pinned.tar.gz": library,
        "sources/pyvider.tar.gz": pyvider,
        "licenses/pyvider/LICENSE": b"Apache-2.0",
    }
    path = directory / "tplink-provider-sources_0.1.0_linux_amd64.zip"

    def write(*, rows_override=None, entries_override=None):
        current = entries | (entries_override or {})
        current["DEPENDENCIES.json"] = json.dumps({
            "version": "0.1.0", "platform": "linux_amd64",
            "router_library_commit": "a" * 40,
            "distributions": rows if rows_override is None else rows_override,
        }).encode()
        with zipfile.ZipFile(path, "w") as archive:
            for name, data in current.items():
                archive.writestr(name, data)
    write()
    return tmp_path, rows, write


@pytest.mark.parametrize("ref", ["refs/heads/fix/provider-mesh-probes", "refs/tags/v5.48.0"])
def test_router_source_uses_exact_ref_and_checks_commit(tmp_path, ref):
    lock = {"repository": "example/router", "ref": ref, "commit": "a" * 40}
    with patch("collect_release_sources.command",
               side_effect=[b"", b"", b"a" * 40, b"archive"]) as git:
        assert router_source(lock, tmp_path) == b"archive"
        fetch, archive = git.call_args_list[1], git.call_args_list[-1]
        assert "fetch" in fetch.args and ref in fetch.args
        assert "archive" in archive.args and lock["commit"] in archive.args

    with patch("collect_release_sources.command", side_effect=[b"", b"", b"b" * 40]):
        with pytest.raises(RuntimeError, match="differs from reviewed commit"):
            router_source(lock, tmp_path)


def test_valid_corresponding_sources(release):
    root, _, _ = release
    verify("0.1.0", "linux_amd64", root)


def test_reject_changed_dependency_source(release):
    root, _, write = release
    write(entries_override={"sources/pyvider.tar.gz": b"tampered"})
    with pytest.raises(RuntimeError, match="checksum mismatch"):
        verify("0.1.0", "linux_amd64", root)


def test_reject_missing_license_evidence(release):
    root, rows, write = release
    modified = [dict(row) for row in rows]
    modified[-1]["license_files"] = []
    write(rows_override=modified)
    with pytest.raises(RuntimeError, match="license evidence"):
        verify("0.1.0", "linux_amd64", root)


def test_reject_wrong_platform_or_commit(release):
    root, _, _ = release
    with pytest.raises(FileNotFoundError):
        verify("0.1.0", "windows_amd64", root)
    lock = root / "python" / "dependency-lock.json"
    lock.write_text(json.dumps({"commit": "b" * 40}))
    with pytest.raises(RuntimeError, match="metadata mismatch"):
        verify("0.1.0", "linux_amd64", root)


def test_legacy_google_notice_rejects_unknown_license_changes():
    source = tarball({
        "google-3.0.0/setup.py": b"""#!/usr/bin/env python
# Copyright (c) 2009-2020, Mario Vilas
# Redistribution and use in source and binary forms
# Neither the name of the copyright holder
# THIS SOFTWARE IS PROVIDED BY THE COPYRIGHT HOLDERS

from os import chdir
""",
    })
    assert b"Copyright" in google_legacy_notice("3.0.0", source)
    with pytest.raises(RuntimeError, match="changed google dependency"):
        google_legacy_notice("3.0.1", source)

    changed = tarball({"google-3.0.0/setup.py": b"license removed"})
    with pytest.raises(RuntimeError, match="BSD license text changed"):
        google_legacy_notice("3.0.0", changed)
