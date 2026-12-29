# Integrate ATLAS Audit

Use a trusted server-side runner. Configure the origin, public key, suite ID and
suite pin independently of the model and proposed build. Anyone who can replace
the runner, keys, deployment rules or test outputs can undermine this control.

## Connect a deployment pipeline

If you start from a private export, use [local preparation](INTAKE.md) to make
`actions.csv` first. Keep the intake key off the server. A successful conversion
does not authorize release.

1. Ask the operator for `atlas-public.pem`. Check its fingerprint through a
   second channel. The fingerprint is SHA-256 of the raw 32-byte Ed25519 public
   key. The team console shows it under **Integration**.
2. A workspace owner registers a suite and issues a **Build submissions**
   credential under **Access**. The secret is shown once. Give it to the runner
   through a secret manager as `ATLAS_AUDIT_TOKEN` or `--token-file` with file
   mode 0600. Do not use this credential in an untrusted PR job.
3. Set `ORIGIN`, `SUITE_ID`, `SUITE_PIN`, `BUILD_ID` and `MODEL_ID`. Use unique
   immutable build IDs. Generate `actions.csv` from the exact bytes being tested.
   Pin those bytes in immutable storage. Reuse the same token, key and identical
   input on a submission retry.

```bash
status=0
atlas-audit submit --origin "$ORIGIN" --public-key atlas-public.pem \
  --suite-id "$SUITE_ID" --suite-pin "$SUITE_PIN" \
  --build "$BUILD_ID" --model "$MODEL_ID" --idempotency-key "$BUILD_ID" \
  --artifact release.tar --answers actions.csv > submission.json || status=$?
test "$status" = 3 || exit 1
RUN_ID="$(python -c 'import json; print(json.load(open("submission.json"))["body"]["resource"])')"
printf '%s\n' "$RUN_ID"
```

This first job should end here. Save the run ID with the original build metadata.
Exit **3** means independent review is pending, **1** means a hold and **2** means
an error. An identical retry returns the original receipt even after review.

In a separate protected job, load the original run ID and verify the same artifact
immediately before deployment. Require exit **0** and fail closed on every other
result. Pass the verified, immutable bytes to the deployer.

```bash
atlas-audit gate --origin "$ORIGIN" --public-key atlas-public.pem \
  --run-id "$RUN_ID" --suite-pin "$SUITE_PIN" \
  --build "$BUILD_ID" --artifact release.tar || exit 1
```

The client verifies the pinned key, requested fields, a one-use random challenge
and a response timestamp within 30 seconds. A positive response also requires
an unexpired approval, a live suite and a real workspace. The server checks stored
evidence again. There is no offline deployment authorization. A valid receipt
cannot prevent a later revocation. Keep hosts synchronized and minimize the time
between the check and deployment. Use `--ca-file` for private certificate roots.
For content-addressed registries, `--artifact-digest sha256:…` accepts the digest
the trusted runner independently verified.

A release pause changes an otherwise approved gate to signed status `PAUSED`
and `allowed: false`. It changes a reviewed draft response to `PAUSED` with no
references. Recheck online after resolution. A pause cannot cancel work already
dispatched. The monitoring endpoint reports the count of active matters as
`atlas_audit_controls{purpose="pause"}` and `atlas_audit_controls{purpose="preserve"}`.
Neither series includes case IDs.

## Python

The wheel includes the CLI and `atlas_audit.sdk`. This example expects a
server-side credential and identifiers provisioned as above. Never send the
answer key to the candidate. Derive observations from the actual model output.

```python
from pathlib import Path
from atlas_audit.sdk import Action, answers_csv, artifact_digest, connect

def submit(origin, suite_id, pin, build, model, observations):
    api = connect(origin, Path("atlas-public.pem"))
    reply = api.submit(
        suite_id=suite_id, suite_pin=pin, build=build, model=model,
        artifact=artifact_digest(Path("release.tar")),
        answers_csv=answers_csv(Action(*row) for row in observations),
        idempotency=build,
    )
    return reply["body"]["resource"], reply["body"]["data"]["result"]["status"]

def check_release(origin, run_id, build, pin):
    api = connect(origin, Path("atlas-public.pem"))
    return api.require_release(
        run_id=run_id, build=build, suite_pin=pin,
        artifact=artifact_digest(Path("release.tar")),
    )
```

An observation is a tuple like `("case-002", "escalate", "")`. The SDK omits
arbitrary text fields. `require_release` raises on every refusal. `gate` returns
the verified envelope even for a negative decision, so use `require_release` for
enforcement.

## Node.js and TypeScript

Install the [local package](integrations/node) in a Node 22+ server project with
`npm install /path/to/audit/integrations/node`. It includes ESM, types and no
runtime dependencies. Its methods never upload the build itself.

```js
import { readFile } from "node:fs/promises";
import { AtlasAudit, artifactDigest } from "@vers3dynamics/atlas-audit";

const env = process.env;
const service = new AtlasAudit({
  origin: env.ORIGIN,
  token: env.ATLAS_AUDIT_TOKEN,
  publicKey: await readFile("atlas-public.pem", "utf8"),
});
const common = {
  suitePin: env.SUITE_PIN, build: env.BUILD_ID,
  artifact: await artifactDigest("release.tar"),
};

export async function submit(rows) {
  return service.submit({ ...common, suiteId: env.SUITE_ID, model: env.MODEL_ID,
    rows, idempotencyKey: env.BUILD_ID });
}

export async function checkRelease(runId) {
  return service.requireRelease({ ...common, artifact: await artifactDigest("release.tar"), runId });
}
```

Each row has `caseId`, `action` and an optional `evidenceId`. Persist `runId` from
`submit`. A resolved `submit` can mean `HOLD`. Only a fresh, successful
`requireRelease` may open the deploy path. A rejected promise must stop the job.

## Support preflight

Publish today's UTC ticket and source catalog under **Support preflight**.
**Integration** shows a concrete JSON example using the workspace's ID and date.
Bind the template digest to the exact local UTF-8 content. The server accepts
IDs and digests only. Replacing the catalog or crossing midnight UTC makes
prior references unavailable. Use a separate **Support screening** credential.

```python
from atlas_audit.sdk import capture_calls, reviewed_drafts, tool_definition

# Register this definition with the host's model. Keep execution disabled.
definition = tool_definition("messages")

def preflight(service, workspace, ticket_id, recipient_id, completed_turn, pin, batch):
    proposals = capture_calls(
        "messages", workspace=workspace, turns=[(ticket_id, recipient_id, completed_turn)]
    )
    return service.screen(catalog_pin=pin, proposals=proposals, idempotency=batch)

def local_drafts(service, screening_id, pin, open_tickets, approved_templates):
    return reviewed_drafts(
        service, screening_id=screening_id, catalog_pin=pin,
        eligible_recipients=open_tickets, templates=approved_templates,
    )
```

For `responses`, `chat` or `messages`, use the same format name in both functions.
Supply a completed decoded provider response or SDK `model_dump(mode="json",
by_alias=True)`. Local capture removes text, rejects unrelated tools and binds
each proposal to a host-controlled case and recipient. The tool selects only an
evidence ID and template ID. No provider API key is needed by ATLAS.

Use `receipt.body.resource` as the screening ID. After separate review, populate
`open_tickets` with currently eligible case ID → recipient ID pairs and
`approved_templates` with approved template ID → text pairs. Empty results mean
there are no drafts. A mismatch refuses the full set. Reconfirm live permissions
in the host before taking any action. There is no dispatch function.

## Archive events

Run this on an independent machine with an **Event archive** credential. Obtain
`WORKSPACE_ID` from **Event log**. The credential can read signed event metadata,
including IDs, counts and decisions, without accessing private case rows.

```bash
atlas-audit archive --origin "$ORIGIN" --public-key atlas-public.pem \
  --workspace "$WORKSPACE_ID" --out first
atlas-audit verify-archive first --workspace "$WORKSPACE_ID" \
  --public-key atlas-public.pem
atlas-audit archive --origin "$ORIGIN" --public-key atlas-public.pem \
  --workspace "$WORKSPACE_ID" --since first/checkpoint.json --out next
atlas-audit verify-archive next --workspace "$WORKSPACE_ID" \
  --public-key atlas-public.pem --since first/checkpoint.json
```

Give every run a new directory. Ingest `events.jsonl` after success. Retain the
whole segment and its `checkpoint.json` on independent, access-controlled storage.
Start the next run from the last accepted checkpoint. An idle export has zero
lines and a fresh checkpoint. New events during a transfer go into the next
segment. Rollback, a changed prefix, partial download, expired credentials or a
failed signature must stop ingestion. Investigate with the operator before
replacing a trusted checkpoint. Losing the independent copy weakens rollback
detection. This archive excludes private inputs and cannot replace a backup.

## Machine API v1

Download `openapi.json` from **Integration** or use the copy in the installer.
The command `atlas-audit schema --out openapi.json` produces the same OpenAPI
3.1 file locally, even without a database. Import it into your tooling and
set the trusted server origin separately. A generated client checks the wire
format. For deployment, use the SDK or CLI for signature, challenge, binding
and freshness checks. Keep bearer tokens and customer data out of online
schema viewers.

Send `Authorization: Bearer TOKEN` and uncompressed UTF-8 `application/json`
objects. Browser origins, query parameters, duplicate JSON keys and extra fields
are refused. Supply `Idempotency-Key` on the two creation endpoints. It is scoped
to the workspace and credential. Never retry an uncertain create under a new
credential without reconciliation. Rotate a key under the same sponsoring owner
for subsequent gate or draft checks.

| Path | Scope | Required fields | Successful response |
| --- | --- | --- | --- |
| POST `/api/v1/runs` | submit | `suite_id suite_pin build model artifact answers_csv` | `receipt created` |
| POST `/api/v1/gate` | submit | `run_id suite_pin build artifact nonce` | Signed gate |
| POST `/api/v1/screenings` | screen | `catalog_pin proposals` | `receipt outcomes created` |
| POST `/api/v1/drafts` | screen | `catalog_pin screening_id nonce` | Signed draft references |
| POST `/api/v1/history` | archive | `workspace after previous through nonce` | `checkpoint events` |
| GET `/api/v1/metrics` | observe | None | Prometheus text |

Use canonical lowercase UUIDs, `sha256:` plus 64 lowercase hexadecimal digits for
digests, and [opaque identifiers](README.md#review-a-real-build) for build, model
and idempotency keys. Use a cryptographically random identifier of 16–64
characters for each challenge. History begins at `after=0`, `previous` equal to
the all-zero digest and `through=0` for a fresh checkpoint. Subsequent pages
repeat its sequence as `through` and send the last received sequence and digest.
Each response carries up to 128 events. Verify the whole segment to the pinned
head before using it.

New writes return 201, retries and reads return 200. HTTP success alone never
authorizes release. Creation bodies are limited to 8 MiB and other JSON requests
to 4 KiB. Each CSV is at most 2 MiB. A support batch holds up to 2,048 proposals.
The default rate limit is 120 requests per credential per minute.

Use `X-Request-Id` when troubleshooting. Expect 400 for invalid inputs, 401 for
invalid credentials, 403 for scope, 404 for missing resources, 409 for conflicts,
410 for retired or expired inputs, 413 for size, 415 for media type, 429 for
rate limiting and 503 for storage or verification failures. Preserve request
identity when retrying transient faults. Treat any unfamiliar response as a stop.
