// The CSV preview has no access to recipients, messages, choices or actions.
// Keep this function independent of the UI so it can be checked against project().
"use strict";
const config = /*SAMPLE*/;

function changeDate(day, offset) {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(day) || day.startsWith("0000")) throw Error("Use YYYY-MM-DD.");
  const date = new Date(day + "T00:00:00Z");
  if (!Number.isFinite(date.getTime()) || date.toISOString().slice(0, 10) !== day)
    throw Error("Use a real calendar date.");
  date.setUTCDate(date.getUTCDate() + offset);
  return date.toISOString().slice(0, 10);
}

function parseCatalog(raw, type) {
  const columns = config[type];
  const rows = new Map();
  const label = type === "tickets" ? "Ticket" : "Bulletin";
  const lines = raw.split(/\r\n?|\n/, config.maxRows + 3);
  if (lines.at(-1) === "") lines.pop();
  if (lines.length < 2 || lines.length > config.maxRows + 1)
    throw Error(label + " CSV needs 1 to " + config.maxRows + " rows plus a header.");
  for (let i = 0; i < lines.length; i++) {
    const where = label + " row " + (i + 1);
    if (lines[i].length > 400) throw Error(where + " is too long.");
    const cells = lines[i].split(",").map(v => /^"[^"]*"$/.test(v) ? v.slice(1, -1) : v);
    if (i === 0) {
      if (cells.length !== columns.length || columns.some((k, j) => cells[j] !== k))
        throw Error(label + " CSV needs exactly these columns in order. " + columns.join(","));
      continue;
    }
    if (cells.length !== columns.length || cells.some(v => !/^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/.test(v)))
      throw Error(where + " needs " + columns.length + " fields with short IDs, status values or dates.");
    if (rows.has(cells[0])) throw Error(where + " repeats an earlier ID.");
    const row = Object.fromEntries(columns.map((name, j) => [name, cells[j]]));
    if (type === "tickets") {
      if (!["open", "escalate", "closed"].includes(row.state))
        throw Error(where + " needs open, escalate or closed.");
    } else {
      if (!["approved", "revoked"].includes(row.status)) throw Error(where + " needs approved or revoked.");
      try {
        changeDate(row.valid_from, 0);
        changeDate(row.valid_through, 0);
      } catch (error) {
        throw Error(where + " needs two dates. " + error.message);
      }
      if (row.valid_from > row.valid_through) throw Error(where + " ends before it starts.");
    }
    rows.set(cells[0], row);
  }
  return rows;
}

function issues(record, day) {
  const reasons = [];
  if (record.status === "revoked") reasons.push("revoked");
  if (record.valid_from > day) reasons.push("early");
  if (record.valid_through < day) reasons.push("expired");
  return reasons;
}

function projectCatalog(cases, sources, day) {
  if (day > config.lastStart) throw Error("Use a date on or before " + config.lastStart + ".");
  const horizon = changeDate(day, 7);
  const topics = new Map();
  for (const row of sources.values()) {
    if (!topics.has(row.topic)) topics.set(row.topic, []);
    topics.get(row.topic).push(row);
  }
  function counts(when) {
    const index = new Map();
    for (const [topic, records] of topics) {
      const active = [];
      const stats = {sources: records.length, expired: 0, early: 0, revoked: 0};
      for (const r of records) {
        const reasons = issues(r, when);
        if (!reasons.length) active.push(r.evidence_id);
        for (const problem of reasons) stats[problem]++;
      }
      index.set(topic, {...stats, eligible: active.length, id: active.length === 1 ? active[0] : ""});
    }
    return index;
  }
  function classify(entry, index) {
    const {case_id, topic, state} = entry;
    const {sources, eligible, expired, early, revoked, id} = index.get(topic) ||
      {sources: 0, eligible: 0, expired: 0, early: 0, revoked: 0, id: ""};
    let coverage;
    if (state === "closed") coverage = "closed";
    else if (state === "escalate") coverage = "escalation";
    else if (!sources) coverage = "no_topic";
    else if (!eligible) coverage = "no_current";
    else coverage = eligible === 1 ? "unique" : "multiple";
    const action = coverage === "unique" ? "review_update" : "escalate";
    const evidence_id = coverage === "unique" ? id : "";
    return {case_id, coverage, sources, eligible, expired, early, revoked, action, evidence_id};
  }
  const days = Array.from({length:8}, (_,i) => changeDate(day, i));
  const indices = days.map(counts);
  const items = [], changes = [], history = new Map(), interrupted = new Set();
  const empty = () => ({unique:0, multiple:0, no_current:0, no_topic:0, escalation:0, closed:0});
  const by_day = Object.fromEntries(days.map(d => [d, empty()]));
  const next = new Map(), movement = new Map();
  const coverage = by_day[day];
  const outlook = {as_of:horizon, review_updates:0, gained:0, lost:0, replaced:0};
  for (const case_id of [...cases.keys()].sort()) {
    const entry = cases.get(case_id);
    const rows = indices.map((index, i) => {
      const row = classify(entry, index);
      by_day[days[i]][row.coverage]++;
      return {...row, as_of:days[i], topic:entry.topic};
    });
    const now = rows[0], later = rows[7];
    const gap = now.evidence_id && later.evidence_id && rows.some(r => !r.evidence_id);
    if (gap) interrupted.add(case_id);
    for (const row of rows) row.interrupted = gap ? "yes" : "no";
    history.set(case_id, rows);
    next.set(case_id, later);
    items.push(now);
    if (later.evidence_id) outlook.review_updates++;
    if (now.evidence_id === later.evidence_id) continue;
    const change = !now.evidence_id ? "gained" : !later.evidence_id ? "lost" : "replaced";
    movement.set(case_id, change);
    outlook[change]++;
    changes.push({case_id, topic:entry.topic, change, coverage:now.coverage, evidence_id:now.evidence_id,
      next_coverage:later.coverage, next_evidence_id:later.evidence_id});
  }
  const summary = {schema:"atlas.support-coverage/v1", basis:"projection", as_of:day,
    cases:cases.size, sources:sources.size, coverage, review_updates:coverage.unique,
    escalations:cases.size - coverage.unique, outlook, week:{interrupted:interrupted.size, by_day}};
  const daily = days.flatMap((_,i) => items.map(row => history.get(row.case_id)[i]));
  return {summary, items, changes, next, topics, movement, daily, history, interrupted};
}

// IDs and enums cannot contain separators, quotes, newlines or spreadsheet formula prefixes.
function catalogCSV(columns, items) {
  return columns.join(",") + "\n" + items.map(row => columns.map(key => row[key]).join(",") + "\n").join("");
}
