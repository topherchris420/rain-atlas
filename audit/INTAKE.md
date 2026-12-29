# Prepare an existing ticket export

Run these commands on a trusted intake workstation with the [client installed](README.md#run-locally).
They run offline without an ATLAS service, login or model account. They can
convert a reference, a baseline and a candidate from CSV or JSONL into
the three columns used by **Test suites** and **Build reviews**.

The output includes pseudonymous case and source IDs and the action codes
you explicitly approved. Other fields stay local. The same ID produces the
same alias under the same key and role, so reviewers can compare builds.
This is pseudonymization. Record order, matches, frequency and action codes
can still identify people. Treat all inputs, outputs, digests and keys as private.

## Try six fictional cases

From the extracted client folder, activate the installed Python environment.
Use Bash. The example uses a new private directory and a disposable key.
It does not create a workspace, record usage or authorize deployment.

```bash
umask 077
work="$(mktemp -d)"
sample=integrations/intake
atlas-audit intake-key --out "$work/practice.key"
args=(--key-file "$work/practice.key" --profile "$sample/profile.json")

atlas-audit prepare "${args[@]}" --kind reference \
  --source "$sample/reference.csv" --out "$work/expected.csv"

atlas-audit prepare "${args[@]}" --kind answers \
  --source "$sample/candidate.jsonl" --out "$work/candidate.csv" \
  --against "$work/expected.csv"

atlas-audit prepare "${args[@]}" --kind answers \
  --source "$sample/corrected.jsonl" --out "$work/corrected.csv" \
  --against "$work/expected.csv"
```

The first candidate has five responses for six tickets. It gets three right,
misses an escalation, cites an outdated source and skips a case. The corrected
file gets all six right. Inspect the prepared CSVs in a text editor. Neither
the original ticket references nor the article titles appear.

The optional `--against` flag compares with a prepared reference using the
server's scorer. Exit zero means **preparation succeeded**, even when the
preview shows mistakes. Only a fresh [deployment check](API.md) can authorize
release after independent review. Omit `--against` on a runner that should
never see the answer key.

## Set up a private import

1. Obtain permission to process the exports. Use encrypted local storage.
   Keep the intake key in a protected location separate from the application
   keys. Generate it once for each suite or other agreed comparison boundary.
   Use the same key for all files you want to compare. Back it up securely.
   A new key changes every ID and requires a new reference and suite.
2. Copy [profile.json](integrations/intake/profile.json) outside the installation.
   Set `case`, `action` and `evidence` to the exact field names in your exports.
   Each entry in `actions` maps a private label to one distinct public code.
   Verify the mapping with the policy owner, especially the reserved code
   `escalate`. Use opaque codes such as `open_ticket` and never put names,
   secrets or account references in codes. Keep the reviewed profile under
   change control, separate from the model and its output.
3. Export one record per ticket from the trusted system. Use stable case and
   evidence identifiers, including source versions when needed. Bind model
   results to the exact artifact on the runner. Never let the agent select
   ticket IDs, the comparison key or the reference.
4. Repeat the commands with your new key, approved profile and source files.
   Inspect the output. An owner registers only the prepared reference CSV
   and optional prepared baseline under **Test suites**. Submit only prepared
   answer rows under **Build reviews** or through the [runner](API.md).
   Keep raw exports and the intake key off the server and out of release bundles.
   Use a fresh destination for every export. The CLI refuses to replace files.
5. Retain the original snapshot, its profile and the returned prepared
   `sha256` digest alongside your protected source records. Never use the
   prepared CSV digest in place of a release artifact digest.

## Trace a finding back to a source record

For the example, look up the case with an incorrect citation using the
original reference. Substitute the reported case ID and retained export
when investigating your own data.

```bash
case_id="$(tail -1 "$work/candidate.csv" | cut -d, -f1)"
atlas-audit prepare "${args[@]}" --kind reference \
  --source "$sample/reference.csv" --locate "$case_id"
```

Expect `source_record` 4. The command returns a one-based data record position,
excluding the CSV header. It never prints a source row or generates a lookup
table. Compare the returned digest with the one retained during preparation.
Check the source system's immutable snapshot as well. A change to a column
that ATLAS ignores does not change the prepared digest.

## File limits

- Use UTF-8 `.csv` with a unique header, or `.jsonl` with one JSON object per
  line. An initial UTF-8 BOM is accepted. Supply 1 to 4,096 records and up to
  16 MiB. CSV uses commas and standard double-quote escaping, up to 256 fields
  and the Python CSV field size limit. Repeated case IDs and duplicate fields
  stop processing.
- All three selected values must be strings. Preserve leading zeros. IDs and
  nonempty labels must contain 1 to 512 printable characters with no surrounding
  whitespace. Matching is exact, including Unicode and case. Actions use an
  explicit map of 1 to 128 labels. An unknown action stops the entire import.
  Public codes start with an ASCII letter or digit and use letters, digits,
  periods, underscores and hyphens, up to 64 characters.
- A reference needs a citation unless its action is `escalate`, which must
  have a blank citation. For an unanswered case use empty strings for both
  action and evidence, or omit that case from the answers. It still counts
  against the full reference. A blank citation on an answered case remains
  blank for scoring. A missing citation never gets filled from the reference.
- The CLI uses HMAC-SHA-256 with a random 32-byte key and distinct domains
  for cases and sources. It encodes the full tag in lowercase Base32. Restrict
  the key file to the owner (0600 or 0400 on POSIX). Use an equivalent private
  ACL on Windows. Never send this key to ATLAS, a model provider or a seller.
