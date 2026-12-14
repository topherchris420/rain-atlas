"""Read files from repositories at pinned commits through ``git``.

Nothing is checked out and nothing is executed: every read is
``git show <commit>:<path>``, which returns the stored blob bytes, so the
result is the same on every operating system and line-ending setting.
"""

from __future__ import annotations

import re
import subprocess
from pathlib import Path

_SHA = re.compile(r"[0-9a-f]{40}")
_TIMEOUT = 300


class SourceError(RuntimeError):
    """A repository or commit could not be reached."""


def _git(*args: str, cwd: Path | None = None, check: bool = True) -> subprocess.CompletedProcess[bytes]:
    try:
        proc = subprocess.run(["git", *args], cwd=cwd, capture_output=True, timeout=_TIMEOUT, check=False)
    except FileNotFoundError:
        raise SourceError("git is not installed") from None
    except subprocess.TimeoutExpired:
        raise SourceError(f"git {args[0]} timed out") from None
    if check and proc.returncode != 0:
        message = proc.stderr.decode("utf-8", "replace").strip().splitlines()
        raise SourceError(f"git {args[0]} failed: {message[-1] if message else proc.returncode}")
    return proc


class PinnedRepo:
    """One repository read at one commit."""

    def __init__(self, git_dir: Path, commit: str) -> None:
        if not _SHA.fullmatch(commit):
            raise SourceError(f"pins must be full 40-character commit hashes, got {commit!r}")
        self.git_dir = Path(git_dir)
        self.commit = commit
        self._cache: dict[str, bytes | None] = {}

    def available(self) -> bool:
        if not (self.git_dir / ".git").exists() and not (self.git_dir / "HEAD").exists():
            return False
        proc = _git("cat-file", "-e", f"{self.commit}^{{commit}}", cwd=self.git_dir, check=False)
        return proc.returncode == 0

    def read(self, path: str) -> bytes | None:
        """The blob at ``path`` in the pinned commit, or ``None`` if it does not exist there."""

        if path not in self._cache:
            if path.startswith("/") or ".." in path.split("/"):
                raise SourceError(f"refusing path outside the repository: {path!r}")
            proc = _git("show", f"{self.commit}:{path}", cwd=self.git_dir, check=False)
            self._cache[path] = proc.stdout if proc.returncode == 0 else None
        return self._cache[path]


def remote_head(url: str) -> str:
    """The commit a remote's default branch points to now."""

    out = _git("ls-remote", url, "HEAD").stdout.decode("ascii", "replace").split()
    if not out or not _SHA.fullmatch(out[0]):
        raise SourceError(f"could not resolve HEAD of {url}")
    return out[0]


def fetch_pinned(url: str, commit: str, cache: Path) -> Path:
    """A shallow local copy of ``url`` that holds ``commit``; reused when it already does."""

    cache.mkdir(parents=True, exist_ok=True)
    if not (cache / ".git").exists():
        _git("init", "-q", str(cache))
    repo = PinnedRepo(cache, commit)
    if not repo.available():
        _git("fetch", "-q", "--depth", "1", "--no-tags", url, commit, cwd=cache)
    return cache
