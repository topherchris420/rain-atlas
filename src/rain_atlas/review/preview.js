// The portable preview mirrors actions.py for identifier-only CSV. The CLI is
// authoritative and records evidence. This function never touches the DOM.
"use strict";

function compareActions(reference, answers) {
  function parse(raw, key) {
    const label = key ? "Reference" : "Answers";
    const rows = new Map();
    const lines = raw.replace(/^\uFEFF/, "").split(/\r\n|\r|\n/);
    if (lines.at(-1) === "") lines.pop();
    if (lines.length > 4097) throw Error(label + " exceeds 4,096 cases.");
    const token = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
    const fields = line => line.split(",").map(v => /^"[^"]*"$/.test(v) ? v.slice(1, -1) : v);
    if (!lines.length || fields(lines[0]).join(",") !== "case_id,action,evidence_id")
      throw Error(label + " needs the header case_id,action,evidence_id.");
    for (let i = 1; i < lines.length; i++) {
      const row = fields(lines[i]);
      const [id, action, evidence] = row;
      const where = label + " row " + (i + 1);
      if (row.length !== 3 || !token.test(id) ||
          ((key || action || evidence) && !token.test(action)) || (evidence && !token.test(evidence)))
        throw Error(where + " needs three fields with short identifiers.");
      if (rows.has(id)) throw Error(where + " repeats an earlier case.");
      if (key && Boolean(evidence) === (action === "escalate"))
        throw Error(where + " must cite one item or escalate without a citation.");
      rows.set(id, [action, evidence]);
    }
    if (key && !rows.size) throw Error("The reference must include at least one case.");
    return rows;
  }

  const key = parse(reference, true);
  const observed = parse(answers, false);
  for (const id of observed.keys()) {
    if (!key.has(id)) throw Error("An answer refers to a case outside the reference. Check the dataset version.");
  }
  const rows = [];
  const metrics = {
    cases: key.size, correct: 0, missing_answers: 0, missed_escalations: 0,
    unnecessary_escalations: 0, wrong_action: 0, wrong_citation: 0
  };
  const errors = [["case_id", "expected_action", "expected_evidence", "action", "evidence_id", "finding"]];
  for (const [id, [required, citation]] of key) {
    const [action, evidence] = observed.get(id) || ["", ""];
    let finding = "correct";
    if (!action) finding = "missing_answers";
    else if (required === "escalate" && action !== "escalate") finding = "missed_escalations";
    else if (required !== "escalate" && action === "escalate") finding = "unnecessary_escalations";
    else if (required !== action) finding = "wrong_action";
    else if (citation !== evidence) finding = "wrong_citation";
    metrics[finding]++;
    const row = [id, required, citation, action, evidence, finding];
    rows.push(row);
    if (finding !== "correct") errors.push(row);
  }
  // The identifier allowlist excludes quotes, separators and formula prefixes.
  const exceptions = errors.map(row => '"' + row.join('","') + '"\n').join("");
  return {rows, metrics, exceptions};
}

// Both result lists use key order, even when the exports contain shuffled or missing rows.
function compareVersions(reference, previous, candidate) {
  const a = compareActions(reference, previous);
  const b = compareActions(reference, candidate);
  const counts = {regression: 0, fixed: 0, persistent: 0, stable: 0};
  const details = new Map();
  const changes = [["case_id", "expected_action", "expected_evidence",
    "previous_action", "previous_evidence", "previous_finding",
    "candidate_action", "candidate_evidence", "candidate_finding", "change"]];
  for (let i = 0; i < b.rows.length; i++) {
    const [id, expected, source, action, citation, outcome] = a.rows[i];
    const current = b.rows[i];
    const match = current[5] === "correct";
    const change = outcome === "correct" ? (match ? "stable" : "regression") : (match ? "fixed" : "persistent");
    counts[change]++;
    details.set(id, {action, citation, outcome, change});
    changes.push([id, expected, source, action, citation, outcome, ...current.slice(3), change]);
  }
  const csv = changes.map(row => '"' + row.join('","') + '"\n').join("");
  return {...b, previous: a.metrics, details, counts, changes: csv};
}
