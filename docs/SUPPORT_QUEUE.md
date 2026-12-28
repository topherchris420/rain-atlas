# Review proposed support updates before dispatch

Run the operator side on a trusted computer. ATLAS accepts identifiers from
an agent. The operator controls the ticket records, templates, dates and
approvals. Only open tickets matching an approved source, topic and recipient
can reach a reviewer. The output consists of local drafts. No message is sent.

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

The operator file is a trusted input. Anyone able to edit it can change an
eligible decision. A digest alone cannot establish identity or prevent reuse.
Apply your own authentication, access controls and duplicate handling. The
stable `draft_id` covers the workspace, case, destination, source, template and
message. No delivery, uniqueness across systems or compliance is certified.
