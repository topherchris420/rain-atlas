# Review proposed support updates before dispatch

Run the operator side on a trusted computer. ATLAS accepts identifiers from
an agent. The operator controls the ticket records, templates, dates and
approvals. Only open tickets matching an approved source, topic and recipient
can reach a reviewer. The output consists of local drafts. No message is sent.
For accountable review, use the [signed register](#require-a-reviewer-signature)
instead of the basic `finalize` command.

## Find gaps from two CSV exports

Use this first if you have only ticket and bulletin metadata. Build the
portable tool with Python 3.11+ and open `atlas-data/bulletins.html` locally.

```sh
python scripts/build_review.py --out atlas-data/catalog.pyz
python -I atlas-data/catalog.pyz guard catalog --out atlas-data/bulletins.html
```

Select **8 lost** to inspect tickets that have one matching source today in
the example and none or several a week later. The count with one match drops
from 12 to 11. Eight lose a match, seven gain one and three switch bulletins.
Ticket states, topics and approval statuses stay fixed throughout the week.

Select **4 interrupted**. These tickets have one match on both dates but
lose that coverage in between. Three service tickets have no bulletin on
January 20. One renewal ticket has competing sources on January 17 and 18.
Open a ticket to see its first interruption. Select any date to inspect
the sources on that day without changing the overall report. The three
service tickets also change sources, so these counts overlap.

Choose **Use my files** for two downloadable examples. The fictional start
date is 2026-01-15. For your own records, select a date and use opaque IDs.
Keep each file to one workspace. Leave out recipients and messages.

| File | Required header in order | Allowed values |
| --- | --- | --- |
| `tickets.csv` | `case_id,topic,state` | Unique ticket ID, exact topic ID, then `open`, `escalate` or `closed` |
| `bulletins.csv` | `evidence_id,topic,status,valid_from,valid_through` | Unique source ID, exact topic ID, `approved` or `revoked` and two inclusive YYYY-MM-DD dates |

Use 1 to 2,048 records plus the header in each UTF-8 file, up to 2 MiB each.
IDs are case sensitive. Use 1 to 64 ASCII letters, digits, dots, underscores
or hyphens beginning with a letter or digit. A field may have a pair of
double quotes around it. No extra columns, comments or empty rows. Preserve
leading zeroes and date strings when exporting from a spreadsheet.

**Export results** covers every ticket even under a filter. The counts file
omits identifiers and includes totals for each day. Keep all CSV files private.
`cases.csv` and `routes.csv` use the starting date. In `changes.csv`,
the rows identify gains, losses and replacements of a single eligible source.
If neither date has a single match, the case stays out of the changes file.
Use `routes.csv` as an answer export in [Agent audit](RELEASE_REVIEW.md).
Set a separate human answer key first. **Clear files** returns to the example.
Downloads remain on disk.

`daily.csv` includes one row per ticket and date, ordered by date then ID.
Filter `interrupted` to `yes` and `coverage` to `multiple` or `no_current`
to find the specific days a match is interrupted. The flag applies to the
whole ticket. The `eligible` column counts active sources on the topic,
even when the ticket is closed or marked for escalation.

Reproduce all five downloads with the same files and first date. Use a fresh
output directory. The command also prints the input and output digests.

```sh
python -I atlas-data/catalog.pyz guard project --tickets tickets.csv \
  --bulletins bulletins.csv --as-of 2026-01-15 --out atlas-data/projection
```

These projections can use historical or future dates and omit recipient and
template checks. They never create requests, approvals or drafts. Use the
full trusted snapshot below to check proposals against today's UTC date.

## Try the eight-ticket example

```sh
python scripts/build_review.py --out atlas-data/atlas.pyz
python -I atlas-data/atlas.pyz guard demo --out atlas-data/inbox
```

Save the printed `batch_pin` independently. Open **inbox/queue.html** locally.
Choose **Blocked** to inspect five refusals. Under **Review**, accept one draft,
reject a second and leave the third deferred. Choose **Save choices** and put
the downloaded `operator-choices.json` in the current folder. You can restore
that file to continue on this queue. The HTML file itself never saves your edits.

Replace `BATCH_PIN` and then `RESULT_PIN` with the two printed SHA-256 values.
Use a new directory for each output.

```sh
python -I atlas-data/atlas.pyz guard finalize atlas-data/inbox --pin BATCH_PIN \
  --choices operator-choices.json --context atlas-data/inbox/context.json --out atlas-data/result
python -I atlas-data/atlas.pyz guard verify atlas-data/inbox --pin BATCH_PIN \
  --result atlas-data/result --result-pin RESULT_PIN
```

Inspect **result/drafts.json**. Only the accepted ticket has a draft. The
example uses a fixed fictional day. All its outputs are labelled synthetic.

## Connect your own exports

Start with the demo's `context.json` and `requests.json` for examples of the
two v1 schemas. Keep the trusted context and the reviewer choices out of
the agent's write path. Supply current facts from the system of record.

```sh
python -I atlas-data/atlas.pyz guard screen --context current.json \
  --requests proposed.json --out private/inbox
python -I atlas-data/atlas.pyz guard verify private/inbox --pin BATCH_PIN
```

Open the verified queue and save choices as above. Fetch a **fresh** trusted
snapshot first, then recheck. The CLI rejects reuse of the archived snapshot
file for a real batch. The operator is responsible for the refresh itself.

```sh
python -I atlas-data/atlas.pyz guard finalize private/inbox --pin BATCH_PIN \
  --choices operator-choices.json --context refreshed.json --out private/result
```

- **Trusted context** carries an opaque workspace and revision, today's UTC
  date in `as_of`, cases and sources. Use `open`, `escalate` or `closed` for
  a ticket. Source status is `approved` or `revoked`. Validity dates include
  both endpoints. Use one fixed message per template ID and no personal data.
- **Agent requests** contain `request_id`, `workspace`, `case_id`, `action`,
  `recipient_id`, `template_id` and `evidence_id`. Only `send_update` is eligible.
  No free-form text, tool address or command is accepted. Competing requests
  for the same scoped case block one another. Duplicate record IDs are invalid.
- Each JSON file is a UTF-8 object up to 2 MiB. Each input array takes 1 to 2,048
  entries. IDs use 1 to 64 ASCII letters, digits, dots, underscores or hyphens,
  starting with a letter or digit. A trusted message is at most 480 printable
  characters. The HTML queue contains private data, including message text.
- **Finalization** repeats the entire screen using current records. Changed
  content, a different UTC day, a mismatched batch pin, a missing choice or
  a choice on a blocked request prevents export. Refresh and review again.
  Every eligible request has one decision, initially `defer`. Only `accept`
  produces a draft. The destination and message come from trusted records.
- **Exit codes** are 0 on completion, 1 for a recorded `screen` with at least
  one block, and 2 on invalid input, integrity or IO failure. Exit 1 retains
  eligible rows for manual review. `verify` replays historical data and does
  not check current eligibility. Never dispatch based on an exit code.

## Check catalog coverage before choosing a model

Use an operator-approved snapshot to see where a rule can already identify a
single current bulletin. This command needs no model, proposed calls or answer key.

```sh
atlas guard coverage --demo --out atlas-data/coverage-example
atlas guard coverage --context current.json --out private/coverage
```

The fictional catalog has one eligible bulletin for seven open tickets. Its
eighth ticket already requires escalation. The separate proposal screen only
admits three of the eight *submitted proposals*. Catalog coverage and the
quality of a particular submission answer different questions.

- `coverage.json` contains totals and the snapshot date. Inspect it before sharing.
- `cases.csv` lists each private case with the number of matching and current
  sources. A source can be both expired and revoked. Those reason counts overlap.
  The source counts describe the topic even when a case is closed.
- `routes.csv` suggests `review_update` with the sole eligible evidence ID on
  an open ticket. Otherwise it suggests `escalate` for manual handling.
  It never breaks ties or drafts a message. Compare these routes and a model
  export against a separately prepared operator key in the agent audit.

`unique` means exactly one approved, current, exact-topic record. `multiple`
means there are competing records. `no_current` means all matching records are
revoked or outside their date ranges. `no_topic` means no topic match exists.
`closed` and `escalation` take precedence over these source checks. In Python,
`rain_atlas.guard.coverage(snapshot, day=today)` returns the summary and rows.

The output is a comparison baseline. A matching topic does not prove that a
template is suitable. Keep rejected proposals rejected and independently
review any new request. This command creates no approvals or queue entries.

## Require a reviewer signature

Use this path to accept a batch only once and to detect an edited choices file.
It requires OpenSSH with `ssh-keygen -Y verify` on the operator's trusted PATH,
Python's SQLite module and a local disk. Only the reviewer signs. ATLAS uses
public keys. Keep private keys outside the register and the agent's environment.

1. An administrator prepares `allowed_signers` with a verified public Ed25519 key
   for each authorized reviewer. Prefix each OpenSSH public key line with one
   opaque ID and a space, for example `reviewer-a ssh-ed25519 PUBLIC_KEY`.
   Replace `PUBLIC_KEY` with the actual base64 field. Comments are optional.
   Each ID and key must be unique. Aliases, wildcards and options are refused.
2. Create **one protected register per workspace**. This copies the public list
   into the new directory. Manage the active list at `private/register/allowed_signers`
   and rotate it between operations. Protect the directory, its database and
   backups from replacement or rollback. Keep the agent outside this boundary.

```sh
atlas guard init-register --workspace support-east --signers allowed_signers --out private/register
```

3. Screen and verify the queue as above. The reviewer checks its independently
   saved pin, reviews all decisions and inspects the downloaded choices file.
   Sign those exact bytes with a dedicated reviewer key on the reviewer's machine.

```sh
ssh-keygen -Y sign -f /path/to/reviewer-key -n rain-atlas-support-v1 operator-choices.json
```

4. Give the operator the choices and detached `.sig` file. The operator obtains
   a fresh snapshot. Substitute the original batch pin, then retain the returned
   `receipt_pin` independently and use it for export.

```sh
atlas guard admit private/inbox --pin BATCH_PIN --register private/register \
  --reviewer reviewer-a --context refreshed.json --choices operator-choices.json \
  --signature operator-choices.json.sig
atlas guard receipt private/inbox --pin BATCH_PIN --register private/register \
  --receipt-pin RECEIPT_PIN --out private/reviewed
```

`admit` checks the key, signature, batch, scope and current ticket facts.
The signature covers the choices and the batch pin binding the reviewed facts
and proposals. A duplicate batch pin or draft ID refuses the entire transaction
with exit 2. Even an all-deferred batch consumes its pin. Screen deferred cases
again in a new batch before accepting them. A new request ID alone does not
change a draft ID. A different source, template or message can change it.

`receipt` replays the archived facts and requires the reviewer key to remain
authorized. Without `--receipt-pin` it only inspects history. With the saved pin
and `--out` it exports the original choices, signature, verified drafts and
receipt to a new directory. A replay does not refresh current ticket status.
Removing a reviewer prevents replay through that register while the key is absent.
Preserve any historical trust records separately under your retention policy.

For the fictional queue use `--demo` instead of `--workspace support-east`,
create a separate register and supply the example's `context.json`.

**Integration boundary.** For signed workflows, consume only pinned register
receipts. The basic `finalize` and Python `resolve` paths remain unsigned.
Copies of exports can be made repeatedly. A local register cannot prevent
duplicates in a different register or a downstream system. Keep independent
delivery controls. A signature establishes use of an authorized key. It cannot
establish who operated the key or the accuracy of the records.

## Intercept completed function calls

The host can hand completed calls directly to the same policy. Select
`responses` for OpenAI Responses function items, `chat` for Chat Completions
tool calls or `messages` for Anthropic Messages tool-use blocks. These are
local format adapters. They never connect to an account or invoke a tool.

```sh
python -I atlas-data/atlas.pyz guard tool --format responses
python -I atlas-data/atlas.pyz guard demo --format responses --out atlas-data/call-example
```

Register the printed definition in your application's tool list. Keep the
real delivery tool and credentials outside the agent process. The model
proposes just two IDs. Your app binds the workspace, ticket and intended
recipient from the authenticated interaction **before** handling the
model result. A captured batch for one ticket looks like this.

```json
{
  "schema": "atlas.support-calls/v1",
  "format": "responses",
  "workspace": "support-east",
  "calls": [{
    "case_id": "ticket-01",
    "recipient_id": "customer-01",
    "call": {
      "type": "function_call",
      "call_id": "call_01",
      "name": "propose_support_update",
      "status": "completed",
      "arguments": "{\"evidence_id\":\"status-42\",\"template_id\":\"status-v2\"}"
    }
  }]
}
```

Use only the documented call fields. Never paste a transcript, credentials,
raw ticket body or an entire provider response into this file. In Python,
`rain_atlas.guard.tool_definition("responses")` returns the definition.
Pass the host envelope as the second argument to both `screen` and `resolve`.
For a file-based integration run

```sh
python -I atlas-data/atlas.pyz guard screen --context current.json \
  --calls captured.json --out private/call-queue
```

The queue stores the original `calls.json`. Verify and finalize it as above.
The batch pin includes the canonical capture, including call IDs and argument
strings. The reviewer sees the projected requests. The result references the
original call ID as `request_id`.

| Format | Put this completed item in each `call` | ID used |
| --- | --- | --- |
| `responses` | `type: function_call`, `call_id`, `name`, JSON string `arguments`. Optional item `id` up to 128 characters and `status` equal to `completed`. | `call_id` |
| `chat` | `type: function`, `id`, `function` containing `name` and JSON string `arguments`. | `id` |
| `messages` | `type: tool_use`, `id`, `name`, decoded `input` object. | `id` |

Use one format per batch. Capture all applicable calls, including parallel
proposals for the same ticket. Reject incomplete streams in the host.
Only `propose_support_update` with `template_id` and `evidence_id` is accepted.
String arguments are limited to 4,096 characters. Preserve duplicate-key
checks when decoding objects in the host. Extra fields, duplicate call IDs,
another tool or malformed arguments refuse the whole batch. Syntactically
valid proposals can still be blocked by the ticket policy.

The host remains responsible for authentication, complete capture and
preventing repeated execution. A saved call cannot establish which model
produced it. Use scripted `guard demo --format chat` and
`guard demo --format messages` with fresh output directories to test the
other formats before connecting an application.

### Capture a Python SDK response in memory

Use `capture_calls` on the trusted application side. Each tuple carries the
ticket and recipient the host already authenticated, followed by a completed
response dictionary. Pass **all** applicable turns together. A turn without
a proposed tool belongs in a separate handling path.

```python
from pathlib import Path
from rain_atlas.canonical import canonical_bytes
from rain_atlas.guard import capture_calls

capture = capture_calls(
    "responses",
    workspace="support-east",
    turns=[
        (case_id, recipient_id, response.model_dump(mode="json", by_alias=True))
        for case_id, recipient_id, response in completed_turns
    ],
)
with Path("private/captured.json").open("xb") as file:
    file.write(canonical_bytes(capture))
```

Screen the returned dictionary directly or use `guard screen --calls` with
the saved file. Keep the full responses in the host. The export includes
only the bound calls. The helper omits conversation text, usage and unrelated
metadata. It preserves parallel proposals and refuses the entire capture if
a turn fails validation. It cannot prove that the host supplied every turn.

- `responses` requires a completed response with completed direct function
  calls. Reasoning items are discarded. Additional output types, namespaces,
  asynchronous calls and programmatic callers are refused.
- `chat` requires exactly one assistant choice ending in `tool_calls`.
  Refusals and legacy `function_call` messages are refused.
- `messages` requires an assistant message ending in `tool_use`. Text and
  thinking blocks are discarded. Server tools and toolsets are refused.

To check interoperability without accounts, install the optional SDKs in a
development environment and run `python scripts/check_support_sdks.py`.
The check validates the three definitions, constructs 24 fictional calls
using SDK response models and compares every capture with its manual fixture.
Tested with `openai==3.76.1` and `anthropic==2.25.0`. The helper itself
uses only the standard library. No SDK is required to review saved calls.

## Use in a Python application

The package exposes `rain_atlas.guard.screen` and `resolve`. Pass decoded JSON
objects and a trusted UTC date. The application must own the trusted records
and clock, authenticate the reviewer, retain the batch pin independently,
and keep the agent from directly accessing any downstream tool.

```python
from datetime import datetime, timezone
from rain_atlas.canonical import sha256_json
from rain_atlas.guard import resolve, screen

review = screen(snapshot, requests, day=datetime.now(timezone.utc).date())
pin = sha256_json(review)
# After collecting decisions via a trusted reviewer, refresh from the system of record.
result = resolve(refreshed, requests, decisions, pin=pin, day=datetime.now(timezone.utc).date())
drafts = result["drafts"]
```

In this unsigned API the operator file is a trusted input. Anyone able to edit it can change an
eligible decision. A digest alone cannot establish identity or prevent reuse.
Apply your own authentication, access controls and duplicate handling. The
stable `draft_id` covers the workspace, case, destination, source, template and
message. No delivery, uniqueness across systems or compliance is certified.
