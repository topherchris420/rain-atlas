# Security

## Private support queues

Keep the entire queue, including its HTML page, in a private directory.
Verify against an independently saved batch pin before opening a queue.
The agent supplies request identifiers only. Keep the context, clock,
choices file, pins and draft consumer under operator control.
Basic `guard finalize` and `resolve` trust the supplied choices. For signed
approvals, provision an operator-owned [register](docs/SUPPORT_QUEUE.md#require-a-reviewer-signature)
and consume only pinned `guard receipt` exports. This path runs the system
`ssh-keygen -Y verify` against the register's public reviewer list. Use a
trusted executable search path and private local storage. Protect the
register and its backups from replacement. The register rejects a second
admission of the same batch or draft within that database. It cannot prevent
export reuse or duplicates in other stores. Verify current facts, reviewer
identity and downstream permissions at the application boundary.
See [Support queue](docs/SUPPORT_QUEUE.md) for the workflow and limits.

## Offline release reviews

Use a trusted checkout or a separately verified reviewer package. Keep the
reference key, policy, build identity, original captures and pins under the
reviewer's control. Accept only answer data and proposals from an agent.
Use a private working directory with no concurrent writers. Check OS access
controls, especially on shared machines and Windows. The tool does not
encrypt files, sign records or enforce retention.

The browser desk keeps case IDs in memory and can download private exceptions
and change lists. Use a trusted browser profile and clear the files after use.
Keep the full paired directory restricted. Only its top-level `review/` omits
the private rows. A saved browser summary carries no ledger or authentication.
The recorded review omits raw cases, yet identifiers, metrics and hashes
can still be sensitive. Inspect exports before sharing. Digests are not a
substitute for authentication or anonymization.

`atlas review` runs no plugins or producer commands and takes no release
action. Its ledger verifies consistency with stored receipts. Keep the
head independently to detect wholesale replacement. The separate developer
script `scripts/review_pilot.py` executes three installed sibling projects
and must only be run on trusted checkouts. See the
[review guide](docs/RELEASE_REVIEW.md) for the verification boundary.

## What the executor does and does not protect against

ATLAS runs each skill in a separate Python process with:

- a wall-clock timeout and cancellation that kill the whole process tree;
- a memory cap (Windows job object; `RLIMIT_AS` on POSIX);
- on Windows, an active-process limit of 1 unless the skill was granted
  subprocesses, enforced by the operating system (it also stops process
  creation through `ctypes`, which is tested);
- a Python audit-hook guard that denies network access, subprocess creation,
  writes outside the run's output and temp directories, and reads outside the
  skill directory, the run's inputs, the interpreter's directories and the
  `rain_atlas` package (plus system fonts when a skill declares it). The same
  rules apply to SQLite databases, which SQLite opens natively. In-memory
  databases are allowed anywhere. Files are allowed only in the output or temp
  directories, or in the read roots for read-only URIs. Native SQLite
  extensions are refused. Extended-attribute changes count as writes and
  extended-attribute reads count as reads;
- a minimal environment with no inherited secrets.

The guard can only act on operations that raise a Python audit event.
`os.mkfifo` and `os.mknod` raise none, so they are not restricted.

**The audit-hook guard is policy enforcement, not a sandbox.** Native code
(C extensions, `ctypes`) can bypass audit hooks. On POSIX there is no process
limit in v0.1, so native code could start processes. Network isolation for
native code is not provided on any platform. Do not run skills you would not
run as your own user. Untrusted installs must be approved with a hash-pinned
`atlas skills approve` after reading their code; a container backend for
untrusted skills is planned (see `docs/STATUS.md`).

## Data and credentials

- Ledgers, run directories and bundles can contain local paths (for example
  the Python executable path in each run's environment record). Review a
  bundle before sharing it.
- ATLAS never reads credentials and does not need any. Skills receive no
  environment variables beyond the allowlist in `exec/runner.py`.
- Scientific experiment approvals record `attestation: local-operator` and
  `identity_verified: false`. Hashes prove integrity of the history, not who
  wrote it.

## Web interface

There is no web interface in v0.1. The planned public site is a static,
read-only export with no execution endpoints; a local composer would bind to
`127.0.0.1` with a per-session token.

## Reporting a vulnerability

Please report security problems privately to the maintainers through the
repository's private vulnerability reporting (GitHub Security Advisories)
rather than in a public issue. Include the ATLAS version, platform, and a
minimal reproduction. We will acknowledge reports and credit reporters who
wish to be named.
# Workbench boundary update (2026-11-04)

The default executor refuses `trust=untrusted` even after hash approval. Such
code needs a hardened executor, which is not implemented. Local and built-in
code still runs under policy enforcement, **not secure isolation**. POSIX CPU,
address-space, core and file-size limits and process-group cleanup do not stop
native syscalls or processes that escape their group. Windows Job Objects
remain the platform mechanism. Do not relabel unknown code as local merely to
bypass this boundary.

Research bundles exclude sealed vault files. Original ledger bundles may
contain local paths and sensitive research; offline observatory projections
omit raw inputs/logs/operators and must still be reviewed before sharing.
