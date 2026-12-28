# Operate a team installation

This recipe runs one customer's ATLAS Audit service and PostgreSQL 17 on a
single Docker host. Use Bash 4 or later, Docker Engine with BuildKit, Docker Compose v2
with `up --wait` and a host with an accurate clock. Protect the Docker socket
and use dedicated encrypted host storage. A single host is a single failure
domain. Set recovery objectives, test your restore and evaluate load before
accepting production traffic.

## Install

**Offline Docker package.** Verify the ZIP's SHA-256 using a digest supplied
through a trusted channel. Extract it, enter the package directory, and run
`bash atlas load`. This checks the internal manifest, loads both local images
and checks their image IDs. The supplied images are Linux amd64. Use
`bash atlas` wherever `./atlas` appears if extraction lost executable permissions.

**Source checkout.** From the repository root, run `cd audit/deploy` and
`./atlas build`. Install uv and Python 3.11+ first. Building needs network
access to the pinned base images and locked wheels. Set `ATLAS_BUILD_CA` to
an absolute PEM file if a trusted corporate package mirror requires it. The
image build itself installs from a hash-checked wheelhouse with networking
disabled. Audit dependencies with `uv export --locked --no-dev --group backup
--no-emit-project --no-header` in `audit/`.

To reproduce both download packages from a reviewed checkout on a Linux
amd64 build host, use a new output directory. Start at the repository root.

```bash
cd audit
out="$(mktemp -d)"
ATLAS_WHEELHOUSE_OUT="$out/wheels" ./deploy/atlas build
.venv/bin/python -I deploy/package.py --wheelhouse "$out/wheels" --out "$out/downloads"
(cd "$out/downloads" && sha256sum -c SHA256SUMS)
printf '%s\n' "$out/downloads"
```

Give the recipient a verified copy of `SHA256SUMS` through a separate trusted
channel. Only distribute the two ZIPs and digests. Keep installation keys,
credentials, databases, backups and customer evidence off the build host.

For either installation, use a private terminal on the host. Use a new stack
name for a separate customer, together with a distinct loopback port. Persist
nonsecret environment settings in your service manager and apply the same
values to all operator commands. The wrapper deliberately ignores implicit
Compose env files.

```bash
export ATLAS_STACK=atlas-audit
export ATLAS_HTTP_PORT=8765
./atlas install --username jordan --example
./atlas account add --username olivia
./atlas doctor
./atlas public-key > atlas-public.pem
./atlas status
```

The prompts request separate passwords of 14–512 characters. For noninteractive
provisioning, pipe one protected password into `--password-file -`. Never place
it in a command argument or image layer. The optional practice workspace is
permanently excluded from deployment and billing. Omit `--example` to start
empty. Open exactly `http://127.0.0.1:8765` on the host, or use a secured tunnel
to the same local port. The operator creates a workspace and assigns Olivia the
reviewer role in **Access**. See the [first review](../README.md#try-a-review)
and [machine integration](../API.md).

The web container runs as UID 10001 with a read-only root and key volume, no
Linux capabilities and a temporary filesystem. Only a loopback HTTP port is
published. PostgreSQL uses a separate internal network with no published port.
The owner role runs setup and migrations. The runtime role cannot change or
truncate existing event rows, administer database roles or create schema
objects. The supplied internal database connection uses SCRAM authentication
without TLS. Keep the network dedicated to this stack. For a managed database,
use the Python application with `ATLAS_AUDIT_PGHOST`, `PGPORT`, `PGUSER`,
`PGDATABASE`, `PGPASSWORD_FILE`, `PGSSLMODE=verify-full` and `PGROOTCERT`
(all with the `ATLAS_AUDIT_` prefix). Arrange equivalent grants and backups
with the database operator. The wrapper targets the bundled PostgreSQL only.

## Serve the console over HTTPS

Before shared use, put a trusted TLS reverse proxy on the host. Keep the
upstream inaccessible to other clients. Configure one canonical origin with
no trailing slash, and the **exact IP** from which the container receives the
proxy connection. A bridge gateway can differ from the host's loopback IP.
Use your network configuration and confirm it with an HTTPS sign-in test.
Never use a wildcard. Remove client-supplied forwarding headers and set only
the verified source and scheme. Restrict host access because a local process
appearing to come from the same gateway could spoof forwarded client IPs.

```bash
export ATLAS_AUDIT_ORIGIN=https://audit.example.org
export ATLAS_AUDIT_TRUSTED_PROXY=172.20.0.1
./atlas start
./atlas doctor
```

Use actual values. This example location assumes a TLS-only Nginx virtual host
with an exact `server_name`, a trusted certificate, an upstream timeout and
network access controls. Reject unknown hosts. Use metadata-only proxy logs
that omit query strings, headers, cookies and bodies. The example disables
access logs for this location. Protect proxy error logs and request buffers
as sensitive data.

```nginx
location / {
    access_log off;
    client_max_body_size 9m;
    proxy_pass http://127.0.0.1:8765;
    proxy_http_version 1.1;
    proxy_set_header Host $http_host;
    proxy_set_header X-Forwarded-Proto https;
    proxy_set_header X-Forwarded-For $remote_addr;
    proxy_set_header X-Forwarded-Host "";
    proxy_set_header Forwarded "";
    proxy_set_header X-Real-IP "";
    proxy_read_timeout 90s;
}
```

Check `/health/ready`, sign-in, secure cookies, CSRF-protected forms and the
canonical host through HTTPS. A redirect loop usually means the upstream IP or
scheme is wrong. Requests to the IP directly with the wrong Host will fail.
The service sends a one-year HSTS header on HTTPS responses. It does not opt
subdomains into HSTS or browser preloading.

## Identity and access

The default is local sign-in. Require organizational MFA through an identity
provider before wider use. The service supports an OIDC confidential client
with authorization code, S256 PKCE, HTTP Basic client authentication, RS256
ID tokens and an exact issuer and subject binding. Register
`https://audit.example.org/sso/callback/`. Obtain subjects from the provider
through a trusted administrative channel. Email matching and automatic
provisioning are disabled.

```bash
./atlas oidc-secret < /protected/oidc-client-secret
export ATLAS_AUDIT_OIDC_ISSUER=https://login.example.org/tenant
export ATLAS_AUDIT_OIDC_CLIENT_ID=atlas-audit
export ATLAS_AUDIT_LOGIN=both
./atlas account bind --username jordan --subject VERIFIED_SUBJECT
./atlas account add --username morgan --sso-only
./atlas account bind --username morgan --subject SECOND_VERIFIED_SUBJECT
./atlas start
```

If discovery has endpoints on different hosts, explicitly specify trusted
space-separated HTTPS origins in `ATLAS_AUDIT_OIDC_ENDPOINT_ORIGINS`. Set
`ATLAS_AUDIT_OIDC_ACR` to the exact required authentication context if the
provider supports it. This value, the issuer, client ID, redirect origin and
endpoint authorities are bound to the session. A policy change forces a fresh login.
For private PKI, use `./atlas oidc-ca < /protected/identity-roots.pem` before
starting the service, or `ATLAS_AUDIT_OIDC_CA_FILE` for a Python installation.
The bundle replaces the default roots for OIDC connections only. Include every
required issuing CA and no private keys. Restart after rotating the bundle.
Allow outbound HTTPS only to required endpoints.
Use `both` briefly while testing the operator and reviewer in fresh sessions,
then set `ATLAS_AUDIT_LOGIN=oidc` and run `./atlas start`. After replacing the
client secret, stop and start the web service to reload it. Provider logout or
disablement may not end an existing application session. Disable the local
account promptly during offboarding.

Use `./atlas account password --username NAME` to reset local credentials.
`./atlas account disable --username NAME` disables access and revokes sponsored
keys. Transfer ownership and provision another installation operator first
when necessary. New installation operators require `account add --operator`.
A machine credential has one workspace, one owner sponsor, one scope and a
1–90 day lifetime. Rotate credentials before they expire. A change of owner
role revokes that owner's credentials. Store independent operator, runner and
reviewer secrets.

## Lock production settings

Do this before accepting real submissions. Configure HTTPS, OIDC-only login
and `ATLAS_AUDIT_OIDC_ACR` with a value your provider enforces for MFA. Test
sign-in through the actual proxy. Provision at least one bound active operator
and an active owner and separate reviewer for every non-practice workspace.
Bind all active owners and reviewers to this issuer. Have a second operator
and a recovery procedure for provider outages. During a maintenance window,
isolate client traffic, then run the following with the approved environment.

```bash
./atlas production-check > checks.json
atlas-audit verify checks.json --public-key atlas-public.pem
./atlas lock-production --ticket CHG-55 < checks.json > policy.json
./atlas start
./atlas production-check > applied.json
./atlas doctor
```

Use the client kit for offline signature verification. Read the signed report
before locking. The check replays evidence and tests the proposed runtime
configuration, database permissions, identity bindings and role coverage.
A failed check exits nonzero. A signature authenticates the report even when
`eligible` or `settings_match` is false. Verify both fields and compare the
applied `current_policy` with the saved policy's `sha256`. The command cannot
test the external proxy, identity provider, MFA semantics, network isolation,
backups or capacity. Test these independently and repeat checks after staffing
changes. Monitor readiness through the actual customer endpoint.

Locking requires an eligible report at most ten minutes old. It ends browser
sessions and records a signed event in each workspace. Startup and requests
then reject changes to the approved origin, proxy, login and issuer settings,
private issuer trust, approval and session lifetimes, retention and API limit.
The runtime role must remain restricted. Liveness stays available for diagnosis.
Keep the report, signed policy and change ticket outside the installation.

There is no switch back to password login. For an approved settings change,
drain traffic, set the new environment, and run
`./atlas production-check > proposed.json` again. Expect a nonzero exit if `settings_match` is false. Verify the new report,
require `eligible: true`, and compare its `current_policy` to the previous
independently held policy digest. Use a new ticket and the exact prior digest.

```bash
./atlas lock-production --ticket CHG-56 --replace "$PRIOR_DIGEST" < proposed.json > next-policy.json
./atlas start
./atlas production-check > applied.json
```

## Check the site from a client

After locking, run an acceptance check through the customer-facing HTTPS
origin. Choose a non-practice workspace that existed when the policy was
locked. Supply a short-lived **Event archive** credential through the
`ATLAS_AUDIT_TOKEN` environment variable using your secret manager. Use a
trusted client host and encrypted temporary storage. The check downloads
signed history into a private temporary directory and removes it on exit.
Get the public key, approved policy digest and expected OIDC configuration
from independent records. Use the installed client kit and a fresh
`./atlas production-check > applied.json` from the operator.

```bash
python -I deploy/check_site.py --origin "$ORIGIN" --workspace "$WORKSPACE_ID" \
  --report applied.json --policy "$APPROVED_POLICY_SHA256" --public-key atlas-public.pem \
  --authorization-endpoint "$AUTHORIZATION_ENDPOINT" --client-id "$CLIENT_ID" \
  --acr "$REQUIRED_ACR" > site-result.json
```

Use the exact trusted HTTPS origin and authorization endpoint. Add
`--ca-file roots.pem` for a private site CA. The tool verifies a passing report
no more than ten minutes old, readiness, HTTPS headers, the host-only session
cookie and the initial OIDC redirect, including PKCE. It verifies a fresh
signed workspace history and checks that its latest policy event matches
the approved digest. It never follows the redirect. The archive credential
goes only to the site's history endpoint. Remove or revoke it afterward.

Require exit code zero and retain the JSON summary as a local observation.
The summary itself is unsigned. This check does not sign in, prove MFA was
performed, authorize deployment, or replace independent history checkpoints.
Test actual sign-in and offboarding with the organization's identity provider.

## Configure and monitor

| Variable | Default | Effect |
| --- | --- | --- |
| `ATLAS_AUDIT_APPROVAL_HOURS` | 24 | Expiry set on newly approved runs, 1–8760 hours |
| `ATLAS_AUDIT_RETENTION_DAYS` | 365 | Private evidence age for explicitly requested pruning, 1–3650 days |
| `ATLAS_AUDIT_SESSION_SECONDS` | 28800 | Browser session lifetime, 300–86400 seconds |
| `ATLAS_AUDIT_REQUESTS_PER_MINUTE` | 120 | API budget per credential, 1–6000 |
| `ATLAS_AUDIT_THREADS` | 6 | Waitress worker threads, 1–64 |

Use `./atlas start` after changing environment values. It applies the Compose
configuration. `./atlas status` and `./atlas logs` show the latest status and
web diagnostics. Route name, status, timing and request ID are logged. Keep
proxy, database and host logs protected and apply a retention policy.

* Probe `/health/live` and `/health/ready`. Readiness checks migrations, an active
  installation operator and an initial signed workspace binding. Use
  `./atlas doctor --quick` for all workspace heads and `./atlas doctor` for
  full history and private replay. The full check can hold a workspace lock.
* Scrape `/api/v1/metrics` with a dedicated **Monitoring** bearer credential.
  Alert on failed probes, sustained 429/5xx responses, clock skew, disk capacity,
  recovery failures and unexpected drops in event sequence numbers.
* [Archive signed events](../API.md#archive-events) to independent storage.
  A valid signature alone cannot establish that a history is the latest one.
* Run `./atlas cleanup` to remove expired sessions and throttling windows.
  Preview private expiry with `./atlas prune --workspace SLUG`. Only after
  checking retention obligations and holds, add `--apply`. Expired private
  inputs are then removed and the action is signed. Purged builds cannot be
  released. Active references and records still needed by retained runs are
  preserved. Metadata and independently retained copies remain. Expire
  backups and downloaded exports under the applicable policy as well.

## Back up and restore

Generate a dedicated X25519 age identity on a secure recovery machine using
`age-keygen` or `./atlas recovery-key /protected/atlas.identity`. Keep the
private file off the production server and separate from backups. Supply
**only** its public `age1…` recipient to production. Keep the installation's
verification PEM and signed event checkpoints separately. Losing the age
identity makes the encrypted backup unusable.

```bash
./atlas backup /vault/snapshot-001 "$AGE_RECIPIENT" /independent/snapshot-001.json
./atlas verify-backup /vault/snapshot-001 /protected/atlas-public.pem
```

Use a new directory and checkpoint filename each time. The signed checkpoint
and database dump share the same PostgreSQL snapshot. Keep the checkpoint
independently in protected storage. If the filename was omitted, move
`restore-point.json` out of the backup immediately. This checkpoint is required
to bring a restored database online. Do not substitute a later checkpoint.
Keep the private recovery identity in a regular file with mode 0400 or 0600.

A successful backup includes encrypted
`atlas.dump.age`, `private.json.age`, `before.json.age` and `after.json.age`,
plus checksums and the installation-signed manifest. Encryption uses the age
format. Database and private key contents stay confidential in transit to
storage. Verification checks the manifest and ciphertext integrity. It cannot
substitute for a restore drill. An interrupted backup without a complete,
verified manifest is unusable. The encrypted database and key files together
restore the signing identity. Restrict access as carefully as to the server.

On an isolated recovery host with the **same release**, ensure no application
traffic reaches the target. Choose a new stack name with no existing volumes.
Use local sign-in configuration for initial offline verification.

```bash
export ATLAS_STACK=atlas-recovery
export ATLAS_HTTP_PORT=8766
export ATLAS_AUDIT_ORIGIN=http://127.0.0.1:8766
unset ATLAS_AUDIT_TRUSTED_PROXY
export ATLAS_AUDIT_LOGIN=local
./atlas restore /vault/snapshot-001 /protected/atlas.identity /protected/atlas-public.pem
```

The restore checks the signed manifest before touching the database, rotates
the database passwords and session key, clears browser sessions, runs a full
check and leaves the web service stopped under quarantine. Check the heads
against independent archives and record any data loss since the backup.
Fence the previous primary before proceeding. If the checkpoint is missing or
does not match, keep the stack offline and investigate.

```bash
./atlas recovery-check
./atlas accept-restore --ticket DR-101 < /independent/snapshot-001.json
./atlas recovery-check
```

Acceptance verifies the signed checkpoint against the workspace histories,
account and identity state and policy. It replays evidence, revokes existing
machine credentials, ends sessions and pauses releases in every real workspace.
Verify `recovery_pending` is now false. Before allowing access, reapply account
and identity changes since the backup. Keep the service isolated while
reconciling later approvals, revocations, holds and deletions. Issue fresh
credentials only after checking sponsors. Clear the recovery pause in
**Controls** with a separate owner request and reviewer confirmation.

Re-provision the OIDC secret, private CA trust bundle and trusted seller key separately if used.
Restore the intended HTTPS, proxy and OIDC settings. A production lock survives
recovery. Restore its exact settings or use the approved replacement procedure. Run `./atlas start` behind
access controls, verify `./atlas public-key` against the retained PEM and run
`./atlas doctor` before reconnecting clients. Never allow two restored copies
of the same signing identity to accept production writes.

## Upgrade

Stop new submissions, take a verified backup and retain the old images.
Load the next trusted package or build the reviewed source, preserving the
same stack name, volume names and environment. Run `./atlas migrate` during a
maintenance window, then `./atlas doctor` and a controlled submission. A failed
upgrade requires investigation before reopening traffic. To roll back an
incompatible schema, restore the pre-upgrade backup to a clean stack using the
old version. `./atlas stop` preserves volumes. Never remove production volumes
as an upgrade step.
