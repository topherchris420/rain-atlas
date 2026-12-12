# Offline research index pilot

Use [Ontology Anything](https://github.com/gogoymh/ontology-anything) to turn
a published ATLAS experiment into a structured index. For example, find every
unresolved synchronization condition, then open its original summary row using
the recorded JSON pointer and verdict record ID. This is a small public-data
pilot, not a new source of scientific evidence.

The pilot projects the 30 conditions in the pinned [synthetic synchronization
summary](https://github.com/topherchris420/rain-atlas/blob/52fe5331352abf543d966f392deb53374f5754b0/docs/demonstration/summary.json)
to a temporary CSV. The schema admits a simulated condition and a study, with
only a `RECORDED_IN` link. All condition IDs, parameter values and verdicts
must match the original summary. The pilot also checks source ranges against
the CSV, requires zero model calls and rejects partial results, schema
extensions, held records, or missing links. JSON pointers point to the original
summary; the extractor's offsets are for the intermediate CSV, not the report.

## Reproduce

From the ATLAS checkout, build the reviewed upstream source separately. The
pilot was developed for Linux with CPython 3.12 and Rust 1.100.1. Upstream is
Apache-2.0; it is executed as a separate tool, not copied into ATLAS.

```sh
git clone https://github.com/gogoymh/ontology-anything /tmp/ontology-anything
git -C /tmp/ontology-anything checkout --detach e4c69a7e466f44643c89ba9fac4d21e98277798a
cargo +1.100.1 build --locked --no-default-features --bin ontology-anything \
  --manifest-path /tmp/ontology-anything/Cargo.toml
python3 scripts/ontology_pilot.py \
  --engine /tmp/ontology-anything/target/debug/ontology-anything > /tmp/atlas-ontology-index.json
```

Installing the toolchain and fetching build dependencies need network access.
The extraction command takes only the pinned public fixture, uses
`--offline --mode strict`, and does not pass the calling environment's API
credentials. Use a trusted, locally reviewed binary; the wrapper records its
SHA-256, but is not an OS sandbox. The output and temporary files are outside
the evidence ledger. Existing ATLAS installations and scientific runs do not
need Rust, a database, a model account or any new dependencies.

Inspect a condition and its source pointer:

```sh
jq '.conditions[] | select(.verdict == "unresolved") |
    {json_pointer, coupling, diffusion, phase_lag}' /tmp/atlas-ontology-index.json
```

The pilot recovered **30 conditions and 30 links** in two Linux runs: 5 supported, 10
unresolved, and 15 contradicted, all within one published **synthetic** study.
Those labels describe its finite-window criterion, not physical synchronization
or independent replication. The runs produced byte-identical indexes using the
same binary, with Internet socket creation blocked by Linux seccomp and without
model credentials. The regular wrapper does not install that OS restriction.

## What is deliberately not connected

This does not run a service, parse private files, use a model, infer causal
relationships, write evidence, or change verdicts. The existing ledger remains
the source of record. The pilot checks faithful indexing of known fields, not
general document extraction accuracy. A separate benchmark on independently
annotated public reports should measure both missed records and unsupported
links before using document or multimedia extraction more broadly. Do not feed
model suggestions directly into the evidence ledger or infer that a citation
establishes its claim.
