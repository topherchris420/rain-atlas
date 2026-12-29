# ATLAS Audit

**Self-hosted release reviews for AI agents** · Vers3Dynamics · 0.2.0rc2

Find out which support tickets an agent mishandled, who reviewed the build and
whether those exact bytes can ship right now. The scorer runs locally. It needs
case IDs, proposed actions and evidence IDs. Prompts, model credentials,
customer conversations and release artifacts can stay on your systems.

[Install for a team](deploy/README.md) · [Connect a pipeline](API.md) ·
[Meter a service contract](BILLING.md)

## Run locally

For an evaluation, use Python 3.11 or newer and uv. From the root of this repository
run the following commands in a terminal. Choose a different password of at least
14 characters for each person.

```bash
cd audit
uv sync --locked --no-editable --reinstall-package atlas-audit
source .venv/bin/activate
atlas-audit init --username jordan --example
atlas-audit account add --username olivia
atlas-audit public-key > atlas-public.pem
atlas-audit doctor
atlas-audit serve
```

Open [http://127.0.0.1:8765](http://127.0.0.1:8765) and sign in as `jordan`.
If you installed a release wheel, start at `atlas-audit init` in its environment.
The application stores its keys and SQLite database in `~/.atlas-audit`.
Set `ATLAS_AUDIT_HOME` to a dedicated private directory before initialization
to choose another location. Use the same setting for every command. Stop with
Ctrl+C and restart with `atlas-audit serve`. Initialize only once.

### Try a review

1. Open **Northstar Support** and select `support-2.0.1` under **Build reviews**.
   Filter for new errors. The corrected answers in `support-2.0.2` are ready for review.
2. In **Access**, add `olivia` as a reviewer. Sign in as Olivia in a separate browser
   profile. Open the corrected build, inspect the case results and record a decision
   with an opaque change ticket ID.
3. Download **Review packet**. Check it with the operator's independently supplied
   verification key before reading or sharing the report.

```bash
atlas-audit verify review.zip --public-key atlas-public.pem --report review.html
```

Pass the actual download filename. The report destination must be new. For an
offline browser check, open `ATLAS-Verify.html` from the trusted installer on a
current browser. Select the independently pinned public PEM and either the
original packet or a signed summary JSON. The verifier checks signatures and
file digests locally. It never runs the packet's HTML. You can also generate
it with `atlas-audit verifier --out ATLAS-Verify.html` or download it from the
build's evidence record.

A packet
contains a printable HTML report, a signed summary and a signed manifest. The
optional **Full evidence** download also contains the private reference and
answers. The verifier can rerun the scorer on that JSON file. Restrict those
copies just as you restrict the original records.

The practice workspace uses fictional data. It never opens a deployment gate,
returns approved draft references or adds billable units. You can omit
`--example` for a clean installation.

## Review a real build

For existing ticket exports, [prepare CSV or JSONL files locally](INTAKE.md).
The client can replace case and source IDs with stable private aliases, discard
unmapped columns and preview a candidate against the full reference offline.
It includes a six-case example that needs no running server.

Create a separate workspace for each team with its own access boundary. An
installation operator can create workspaces. Owners grant already provisioned
accounts one role per workspace.

| Role | Work it can do |
| --- | --- |
| Owner | Manage membership and credentials, register reference data, submit builds, inspect evidence, revoke approvals and verify invoices |
| Engineer | Submit builds or proposals and see aggregate findings |
| Reviewer | Inspect case details, decide on someone else's submissions and revoke approvals |
| Auditor | Check signed summaries, event history and usage without access to case rows |

### Stop releases or preserve evidence

Every member can see **Controls**. An owner or reviewer can pause releases
for an incident. This immediately denies new deployment checks and withholds
reviewed support drafts for the workspace. Testing and review can continue.
Stop work already in flight separately. Revoke unsafe approvals before lifting
the last pause, since otherwise unexpired approvals can become usable again.

An owner or auditor can place an evidence hold. While any hold remains,
`prune --apply` refuses to delete evidence. A hold leaves releases unchanged
and covers only the workspace's retained private inputs. Protect exports,
backups and external archives separately.

Use an opaque incident or case ID for each matter. Controls never time out.
To lift one, an owner requests removal with a change ticket. A different
reviewer checks the request and confirms. The owner must still have the role
and an active account. An owner can cancel an outstanding request. Each
change has a signed event, and all other matters remain in effect.

### Register reference data

An owner registers a versioned test suite with a trusted reference CSV and an
optional baseline. Use the same three columns for each file. For example,

```csv
case_id,action,evidence_id
case-001,send_update,bulletin-4
case-002,escalate,
case-003,open_ticket,procedure-7
```

Use unique opaque IDs. Each token starts with an ASCII letter or digit and has
up to 64 characters, using letters, digits, periods, underscores and hyphens.
The reference must cite evidence for every action except `escalate`, which has
an empty citation. A file may contain up to 4,096 cases and 2 MiB of UTF-8.
Identifiers can still be sensitive. Keep names, email addresses and raw customer
data out of every input, including build labels and change ticket IDs.

A missing answer stays in the denominator. Missing answers, missed escalations,
wrong actions and wrong citations put the build on hold. The owner can set a
limit on unnecessary escalations and new errors relative to the baseline. Both
limits start at zero. A held run cannot be approved. Corrections need a new build
ID. Policy or reference changes require a new suite and pin.

After an independent review, the [gate client](API.md) verifies the artifact,
build ID, suite pin, signed decision, expiry and a fresh server response. Make it
a required step in the protected deployment path. A reviewer can revoke approval
and an owner can retire a suite. A saved report only describes the decision at
export time. The customer controls the pipeline and deployment permissions.

In **Support checks**, compare proposed tool calls with a dated catalog of
tickets and approved templates. A separate person selects
eligible proposals. The [Python client](API.md#support-preflight) checks fresh
references against the host's current recipients and exact template bytes. No
agent tool is invoked and no message is sent.

## Review a month of activity

An owner or auditor can open **Event log**, select a UTC month and choose
**Download report**. The printable HTML summarizes build results, human decisions,
release checks, support activity and access changes. Each decision or check counts
in the month it occurred, even if the build was submitted earlier. The detail
tables show the latest 12 decisions and checks. Totals include all verified
records in the interval. ATLAS cannot tell whether an allowed build was deployed.

Keep the report with the full JSONL export taken **after** the report. Record
the later export’s exact head separately. Copy the report ID from the signed
**Report exported** row. Obtain the public key and workspace UUID independently.
The command below verifies the full log, rebuilds the HTML from the original
snapshot, and compares its digest with the signed export record before saving.

```bash
atlas-audit verify-history events.jsonl --public-key atlas-public.pem \
  --workspace "$WORKSPACE_ID" --head "$EXPORT_HEAD" \
  --report-id "$REPORT_ID" --report verified.html
```

Review the reconstructed file. The snapshot head printed in the report predates
its export record. It cannot substitute for the later export head. Treat report
and log identifiers as sensitive, including reviewer IDs and change tickets.

## What the evidence establishes

ATLAS checks the recorded proposals against a human-supplied key. It cannot
determine whether the reference is true, infer a model's reasoning or prove which
model produced an answer. The runner must establish the origin of the results.
Use representative held-out cases and keep the answer key away from the agent.

The installation signs events with Ed25519 and encrypts private payloads with
AES-256-GCM. Metadata, counts and opaque identifiers remain in the signed log.
Anyone controlling the signing host or its backups can access its keys. Retain
independent [checkpoints](API.md#archive-events) and restrict access to the host.
This release candidate is for evaluation and controlled rollout. It carries no
regulatory certification or guarantee of model safety.

## Check a source build

The wheel bundles a small subset of the repository's action scorer and support
policy. Rebuild it after editing those shared files. Use the installed wheel so
tests cannot import an incomplete source tree.

```bash
uv sync --locked --no-editable --reinstall-package atlas-audit
source .venv/bin/activate
python -I tests/run.py
python -I tests/concurrency.py
uv build --python "$PWD/.venv/bin/python" --no-build-isolation
```

The audit workflow also exercises PostgreSQL, Chromium, Firefox, WebKit,
accessibility checks, a clean wheel install and Docker recovery. This component
uses the repository's MIT license. It has its own dependencies and storage and
does not require the scientific workbench.
