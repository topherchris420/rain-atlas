#!/usr/bin/env bash
# Build from the checked-out source, without sending the checkout or secrets to the Docker daemon.
set -euo pipefail
umask 077
cd "$(dirname "$0")/.."
root="$PWD"
base=python:3.12-slim-bookworm@sha256:632b142d1919e68b62ff253ce73cec78dc0ea7ae7809f096f50e36311ac3d0b2
tag=vers3dynamics/atlas-audit:0.2.0rc1
context="$(mktemp -d)"
trap 'rm -rf -- "$context"' EXIT
mkdir "$context/wheelhouse"
uv sync --locked --no-editable --reinstall-package atlas-audit
uv build --python "$root/.venv/bin/python" --no-build-isolation --wheel --out-dir "$context/wheelhouse"
uv export --locked --no-dev --group backup --no-emit-project --no-header --format requirements-txt \
    >"$context/wheelhouse/locked.txt"
cp "$root"/deploy/{Dockerfile,bootstrap.py,recovery.py} "$context/"
cert=()
if [[ -n "${ATLAS_BUILD_CA:-}" ]]; then
    cert=(--mount "type=bind,source=$ATLAS_BUILD_CA,destination=/tmp/ca.pem,readonly" -e PIP_CERT=/tmp/ca.pem)
fi
# Resolve wheels inside the exact runtime image, including on macOS workstations.
# Pipe a tar stream to the host instead of mounting the user's working directory.
docker run --rm -i "${cert[@]}" "$base" sh -ec '
    mkdir /tmp/deps
    python -m pip download --disable-pip-version-check --require-hashes --only-binary=:all: \
       -r /dev/stdin --dest /tmp/deps >&2
    tar -C /tmp/deps -cf - .
' <"$context/wheelhouse/locked.txt" | tar -C "$context/wheelhouse" -xf -
(
    cd "$context/wheelhouse"
    "$root/.venv/bin/python" - <<'PY' >>locked.txt
from hashlib import sha256
from pathlib import Path

wheel, = Path.cwd().glob("atlas_audit-*.whl")
print(f"/wheels/{wheel.name} --hash=sha256:{sha256(wheel.read_bytes()).hexdigest()}")
PY
)
digest="$(tail -1 "$context/wheelhouse/locked.txt" | cut -d : -f 2)"
docker build --network=none --tag "$tag" \
    --label "org.opencontainers.image.source=https://github.com/topherchris420/rain-atlas" \
    --label "org.opencontainers.image.version=${tag##*:}" \
    --label "com.vers3dynamics.atlas.wheel=sha256:$digest" "$context"
docker run --rm --network none "$tag" --version
if [[ -n "${ATLAS_WHEELHOUSE_OUT:-}" ]]; then
    # Refuse to mix releases or overwrite dependencies from an earlier build.
    mkdir -m 0700 -- "$ATLAS_WHEELHOUSE_OUT"
    cp "$context"/wheelhouse/*.whl "$ATLAS_WHEELHOUSE_OUT/"
    sed 's|^/wheels/|./|' "$context/wheelhouse/locked.txt" >"$ATLAS_WHEELHOUSE_OUT/locked.txt"
fi
