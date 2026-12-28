"""Use inert sibling trees. No models, checkout imports or network needed."""

from __future__ import annotations

import hashlib
import runpy
import subprocess
import sys
from pathlib import Path

import pytest
from conftest import REPO

PACK = REPO / "scripts/pack_producers.py"


def _inputs(root: Path) -> dict:
    builder = runpy.run_path(str(PACK))
    for folder, names in builder["SOURCES"].items():
        for name in names:
            path = root / folder / name
            path.parent.mkdir(exist_ok=True, parents=True)
            path.write_bytes(f"# fixture {name}\n".encode())
        (root / folder / "private.csv").write_text("unrelated", encoding="utf-8")
    return builder


def test_pack_copies_only_named_files_and_records_a_repeatable_hash(tmp_path):
    repo = tmp_path / "signed off"
    package = _inputs(repo)["package"]
    out = tmp_path / "new tools"
    head = package(repo, out)
    assert package(repo, tmp_path / "copy") == head
    manifest = (out / "FILES.sha256").read_bytes()
    assert head == "sha256:" + hashlib.sha256(manifest).hexdigest()
    files = {}
    for line in manifest.decode().splitlines():
        digest, name = line.split("  ", 1)
        assert digest == hashlib.sha256((out / name).read_bytes()).hexdigest()
        files[name] = digest
    assert set(files) | {"FILES.sha256"} == {
        p.relative_to(out).as_posix() for p in out.rglob("*") if p.is_file()
    }
    assert not list(out.rglob("private.csv"))
    assert "lop-nur-twin/NOTICE" in files
    assert len(list(out.rglob("LICENSE"))) == 3
    with pytest.raises(FileExistsError):
        package(repo, out)


def test_no_partial_package_for_missing_or_linked_sources(tmp_path):
    repo = tmp_path / "repos"
    package = _inputs(repo)["package"]
    entry = repo / "circle/tools/check_clock.py"
    entry.rename(repo / "original")
    out = tmp_path / "package"
    with pytest.raises(FileNotFoundError):
        package(repo, out)
    assert not out.exists()
    try:
        entry.symlink_to(repo / "original")
    except OSError:
        pytest.skip("no link permission")
    with pytest.raises(ValueError, match="regular checkout file"):
        package(repo, out)
    assert not out.exists()


def test_timing_launcher_uses_packaged_modules_even_outside_the_new_folder(tmp_path):
    root = tmp_path / "repos"
    out = tmp_path / "new folder"
    package = _inputs(root)["package"]
    entries = {
        "clock": "circle/tools/check_clock.py",
        "delay": "dynamic-resonance-rooting/src/drr_framework/delay_review.py",
    }
    for name, entry in entries.items():
        (root / entry).write_text(
            f"def main(args):\n    print({name!r}, *args)\n    return 1\n", encoding="utf-8"
        )
    package(root, out)
    for mode in ("clock", "delay", "invalid"):
        result = subprocess.run(
            [sys.executable, "-IB", str(out / "timing.py"), mode, "--subject", "a"],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            timeout=10,
        )
        assert result.returncode == (1 if mode in entries else 2)
        if mode in entries:
            assert result.stdout.strip() == f"{mode} --subject a"
