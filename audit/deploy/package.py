"""Build the two customer downloads from a reviewed checkout and a matching local container build.

Requires Python 3.11+, uv and Docker. Never include an installation, key, database or customer export.
"""

import argparse
import gzip
import hashlib
import json
import os
import re
import shutil
import stat
import subprocess
import sys
import tomllib
import zipfile
from pathlib import Path
from tempfile import TemporaryDirectory

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text())["project"]["version"]
APP = f"vers3dynamics/atlas-audit:{VERSION}"
START = """# ATLAS Audit {version}

{first}

## Python client and local evaluation

The wheels directory contains the CLI, Python SDK and Linux amd64 dependencies.
Use CPython 3.12 with glibc 2.34 or later for an offline install. From the extracted directory run

```bash
python3.12 -m venv .venv
source .venv/bin/activate
(cd wheels && python -m pip install --no-index --find-links=. --require-hashes -r locked.txt)
python -m pip check
atlas-audit --version
```

On a connected machine with Python 3.11–3.13 and compatible wheels, replace
the install line with `(cd wheels && python -m pip install --only-binary=:all: --require-hashes -r locked.txt)`.
On Windows use `.venv\\Scripts\\activate`, change into `wheels` before running
the pip command and return to the package directory afterwards.

A runner or seller workstation does not need a local service. To try the console
without Docker, start with `atlas-audit init --username jordan --example` and
`atlas-audit serve`. Open http://127.0.0.1:8765. Keep the SQLite data under
your private home directory separate from any team installation.

## Contents

- [First review and evidence](README.md)
- [Prepare CSV or JSONL exports locally and try six fictional cases](INTAKE.md)
- [Offline packet verifier](ATLAS-Verify.html)
- [Team installation, HTTPS, OIDC and recovery](deploy/README.md)
- [Check the installed site from the client network](deploy/README.md#check-the-site-from-a-client)
- [Python, Node, CLI and event archiving](API.md)
- [OpenAPI 3.1 machine interface](openapi.json)
- [Offline seller order form](ATLAS-Orders.html)
- [Service orders, invoicing and Stripe](BILLING.md)
- [Python dependency inventory](python.cdx.json) and [release record](release.json)

The package includes no customer credentials, operator passwords, service
agreement, payment key, or fixed price. Use only with authorization. Verify the
ZIP and package checksums against a trusted source before installation.
"""
DOCKER = """## Start the team server

Use a Linux amd64 Docker host with Bash and Docker Compose v2. From the
extracted folder run

```bash
bash atlas load
bash atlas install --username jordan --example
bash atlas doctor
```

Open http://127.0.0.1:8765 on the same machine. Choose your own operator
name and password. Omit `--example` for a blank installation. Add a second
account with `bash atlas account add --username olivia` and grant it the
reviewer role in Access. Read the operator guide before opening access to
others. To stop while preserving state, use `bash atlas stop`. To resume use
`bash atlas start`. The two Docker images are included and pinned locally."""
CLIENT = """This is the Python and Node integration kit. It can run a local
evaluation on SQLite. Use the separate Docker package for the team server."""


def capture(*command):
    return subprocess.check_output(command, cwd=ROOT, text=True).strip()


def digest(file):
    with file.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_text(path, content):
    path.write_text(content.rstrip() + "\n", encoding="utf-8", newline="\n")


def copy(source, dest):
    if source.is_symlink() or not source.is_file():
        raise ValueError(f"Expected a regular file at {source}")
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(source, dest)


def image(reference):
    (value,) = json.loads(capture("docker", "image", "inspect", reference))
    if (value["Os"], value["Architecture"]) != ("linux", "amd64"):
        raise ValueError("This distribution targets Linux amd64")
    return value


def images(stage, wheel_hash):
    compose = (DEPLOY / "compose.yaml").read_text()
    database = re.search(r"postgres:17-alpine@sha256:[0-9a-f]{64}", compose)[0]
    web = image(APP)
    if web["Config"]["Labels"]["com.vers3dynamics.atlas.wheel"] != "sha256:" + wheel_hash:
        raise ValueError("Docker image and wheel are from different builds.")
    # A fresh build host has only the application image. Fetch the exact database
    # manifest from Compose if it is not already present in the local cache.
    if subprocess.run(["docker", "image", "inspect", database], capture_output=True).returncode:
        subprocess.run(["docker", "image", "pull", database], check=True)
    postgres = image(database)
    labels = []
    records = {}
    for prefix, source, spec in (
        (APP, APP, web),
        ("vers3dynamics/atlas-postgres:17", database, postgres),
    ):
        identity = spec["Id"]
        label = f"{prefix}-{identity[7:23]}"
        previous = capture("docker", "image", "ls", "-q", "--no-trunc", label)
        if previous and previous != identity:
            raise ValueError("Refusing to replace an existing different image tag.")
        if not previous:
            subprocess.run(["docker", "image", "tag", source, label], check=True)
        labels.append(label)
        records[label] = identity
    lock = "".join(f"{label} {records[label]}\n" for label in labels)
    write_text(stage / "deploy/images.lock", lock)
    # Retain OS package inventories as well as the Python lock. All license files in the images remain intact.
    for name, label, tool, args in (
        ("application", labels[0], "dpkg-query", ["-W", "-f=${Package}\\t${Version}\\n"]),
        ("database", labels[1], "apk", ["--no-network", "info", "-v"]),
    ):
        inventory = capture(
            "docker",
            "run",
            "--rm",
            "--pull",
            "never",
            "--network",
            "none",
            "--read-only",
            "--cap-drop",
            "ALL",
            "--entrypoint",
            tool,
            label,
            *args,
        )
        write_text(stage / f"{name}-packages.txt", inventory)
    archive = stage / "deploy/images.tar.gz"
    with subprocess.Popen(["docker", "image", "save", *labels], stdout=subprocess.PIPE) as proc:
        with gzip.GzipFile(str(archive), mode="wb", compresslevel=2, mtime=0) as compressed:
            shutil.copyfileobj(proc.stdout, compressed, length=1024 * 1024)
        if proc.wait():
            raise ValueError("Docker image export failed.")
    return records


def zip_release(stage, out, first, record):
    write_text(stage / "START-HERE.md", START.format(version=VERSION, first=first))
    write_text(stage / "release.json", json.dumps(record, sort_keys=True, indent=2))
    manifest = stage / "SHA256SUMS"
    files = [p for p in sorted(stage.rglob("*")) if p.is_file() and p != manifest]
    write_text(manifest, "".join(f"{digest(p)}  {p.relative_to(stage).as_posix()}\n" for p in files))
    with zipfile.ZipFile(out, mode="x") as zf:
        for file in [*files, manifest]:
            relative = file.relative_to(stage).as_posix()
            mode = 0o755 if relative in ("atlas", "deploy/atlas") else 0o644
            info = zipfile.ZipInfo(out.stem + "/" + relative, (2026, 1, 1, 0, 0, 0))
            info.create_system = 3
            info.external_attr = (stat.S_IFREG | mode) << 16
            info.compress_type = (
                zipfile.ZIP_STORED if file.suffix in (".whl", ".gz") else zipfile.ZIP_DEFLATED
            )
            info.file_size = file.stat().st_size
            with file.open("rb") as src, zf.open(info, mode="w") as target:
                shutil.copyfileobj(src, target, length=1024 * 1024)
    return f"{digest(out)}  {out.name}\n"


def portable_files(stage, project):
    # Load the two generators and their assets directly from the wheel shipped to customers.
    sys.path.insert(0, str(project.resolve()))
    try:
        from atlas_audit import openapi, portable

        if any(Path(m.__file__).parents[1] != project.resolve() for m in (openapi, portable)):
            raise ValueError("Could not load the portable tools from the release wheel.")
        (stage / "ATLAS-Verify.html").write_bytes(portable.verifier())
        (stage / "openapi.json").write_bytes(openapi.export())
    finally:
        sys.path.pop(0)


def release(stage, wheels, target):
    for name in (
        "README.md",
        "API.md",
        "INTAKE.md",
        "BILLING.md",
        "ATLAS-Orders.html",
        "deploy/README.md",
        "deploy/check_site.py",
        "integrations/intake/profile.json",
        "integrations/intake/reference.csv",
        "integrations/intake/candidate.jsonl",
        "integrations/intake/corrected.jsonl",
        "integrations/node/index.js",
        "integrations/node/index.d.ts",
        "integrations/node/package.json",
        "integrations/node/LICENSE",
    ):
        copy(ROOT / name, stage / name)
    copy(ROOT.parent / "LICENSE", stage / "LICENSE")
    locked = wheels / "locked.txt"
    expected = capture(
        "uv",
        "export",
        "--locked",
        "--no-dev",
        "--group",
        "backup",
        "--no-header",
        "--no-emit-project",
        "--format",
        "requirements-txt",
    )
    (project,) = wheels.glob(f"atlas_audit-{VERSION}-*.whl")
    wheel_hash = digest(project)
    if locked.read_text().strip() != f"{expected}\n./{project.name} --hash=sha256:{wheel_hash}":
        raise ValueError("The wheelhouse does not match the current lock and application.")
    portable_files(stage, project)
    copy(locked, stage / "wheels/locked.txt")
    for wheel in sorted(wheels.glob("*.whl")):
        if "--hash=sha256:" + digest(wheel) not in locked.read_text():
            raise ValueError(f"Unexpected wheel {wheel.name}")
        copy(wheel, stage / "wheels" / wheel.name)
    inventory = json.loads(
        capture(
            "uv",
            "export",
            "--locked",
            "--no-dev",
            "--group",
            "backup",
            "--no-header",
            "--format",
            "cyclonedx1.5",
        )
    )
    inventory.pop("serialNumber", None)
    inventory["metadata"].pop("timestamp", None)
    write_text(stage / "python.cdx.json", json.dumps(inventory, indent=2))
    record = dict(
        product="ATLAS Audit",
        version=VERSION,
        wheel=project.name,
        wheel_sha256=wheel_hash,
        lock_sha256=digest(ROOT / "uv.lock"),
        offline="CPython 3.12, Linux amd64, glibc 2.34+",
    )
    summary = zip_release(stage, target / f"ATLAS-Audit-{VERSION}-client.zip", CLIENT, record)

    for name in ("atlas", "compose.yaml"):
        copy(DEPLOY / name, stage / "deploy" / name)
    write_text(
        stage / "atlas",
        '#!/usr/bin/env bash\nset -euo pipefail\nexec bash "$(dirname "$0")/deploy/atlas" "$@"',
    )
    record["images"] = images(stage, wheel_hash)
    summary += zip_release(stage, target / f"ATLAS-Audit-{VERSION}-docker-linux-amd64.zip", DOCKER, record)
    write_text(target / "SHA256SUMS", summary)
    print(summary, end="")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    arguments = parser.parse_args()
    os.umask(0o077)
    arguments.out.mkdir(mode=0o700)
    with TemporaryDirectory() as work:
        release(Path(work), arguments.wheelhouse, arguments.out)
