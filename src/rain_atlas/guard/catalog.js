// Display only parsed identifiers and controlled labels. No HTML comes from a file.
const $ = id => document.getElementById(id);
const show = (id, value) => { $(id).textContent = value; };
const text = (tag, value, kind = "") => {
  const el = document.createElement(tag);
  el.textContent = value;
  el.className = kind;
  return el;
};
const names = {
  unique:"One match", multiple:"Conflict", no_current:"No active source",
  no_topic:"No topic", closed:"Closed", escalation:"Escalate only"
};
const advice = {
  unique:"Check the approved wording and intended recipient before proposing an update.",
  multiple:"Ask the topic owner which bulletin applies. The rule never picks between competing sources.",
  no_current:"Review the dates and approval status with the topic owner. No current bulletin qualifies.",
  no_topic:"Check the topic ID with the catalog owner. No bulletin lists this exact topic.",
  escalation:"Keep this ticket with a person. A matching bulletin cannot override the escalation.",
  closed:"Keep this ticket closed. A matching bulletin does not reopen it."
};
const flags = {expired:"Expired", early:"Upcoming", revoked:"Revoked"};
const limit = 6, sourceLimit = 4;
let tickets, bulletins, report, selected, inspected, start, local, visible, offset, sourceOffset, sequence = 0;
function download(name, body, type = "text/csv") {
  const url = URL.createObjectURL(new Blob([body], {type:type + ";charset=utf-8"}));
  const link = document.createElement("a");
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 3000);
}

function sources() {
  const rows = report.topics.get(tickets.get(selected.case_id).topic) || [];
  const list = $("records");
  list.replaceChildren();
  show("sourceCount", rows.length + (rows.length === 1 ? " bulletin" : " bulletins"));
  for (const row of rows.slice(sourceOffset, sourceOffset + sourceLimit)) {
    const entry = document.createElement("div"), id = document.createElement("div");
    const broken = issues(row, inspected);
    entry.className = "record split";
    id.append(text("strong", row.evidence_id));
    if (broken.length) {
      for (const flag of broken) id.append(text("span", flags[flag], "tag issue"));
    } else id.append(text("span", "Current", "tag good"));
    entry.append(id, text("span", row.valid_from + " to " + row.valid_through));
    list.append(entry);
  }
  $("more").hidden = rows.length <= sourceLimit;
  show("rangeSources", (sourceOffset + 1) + "–" + Math.min(sourceOffset + sourceLimit, rows.length) + " of " + rows.length);
  $("previousSource").disabled = sourceOffset === 0;
  $("nextSource").disabled = sourceOffset + sourceLimit >= rows.length;
}
const month = new Intl.DateTimeFormat("en", {timeZone:"UTC", month:"short"});
const monthOf = day => month.format(new Date(day + "T00:00:00Z"));
function firstInterruption(id) {
  if (report.interrupted.has(id)) return report.history.get(id).find(row => !row.evidence_id);
}
function inspectDay(row) {
  inspected = row.as_of;
  for (const b of $("days").children) b.setAttribute("aria-pressed", b.value === inspected);
  show("inspection", inspected + " · " + names[row.coverage] + (row.evidence_id ? " · " + row.evidence_id : ""));
  show("advice", advice[row.coverage]);
  sourceOffset = 0;
  sources();
}
function showDays(id) {
  const rows = report.history.get(id);
  const buttons = $("days");
  buttons.replaceChildren();
  for (const row of rows) {
    const b = document.createElement("button");
    const issue = ["no_topic", "no_current", "multiple"].includes(row.coverage);
    b.className = issue ? "issue" : row.evidence_id ? "good" : "off";
    b.value = row.as_of;
    const label = names[row.coverage] + (row.evidence_id ? " · " + row.evidence_id : "");
    const shortMonth = monthOf(row.as_of), date = row.as_of.slice(8) + (issue ? " !" : "");
    b.title = row.as_of + " · " + label;
    b.append(text("span", shortMonth + " "), date);
    b.setAttribute("aria-label", shortMonth + " " + date + " " + row.as_of.slice(0,4) + " · " + label);
    b.onclick = () => inspectDay(row);
    buttons.append(b);
  }
  inspectDay(firstInterruption(id) || rows[0]);
}
function detail(row) {
  selected = row;
  $("detail").hidden = !row;
  $("empty").hidden = !!row;
  if (!row) return;
  for (const button of $("list").children) button.setAttribute("aria-pressed", button.value === row.case_id);
  const ticket = tickets.get(row.case_id), next = report.next.get(row.case_id);
  show("topic", ticket.topic);
  show("ticket", row.case_id + " · " + ticket.state);
  show("now", report.summary.as_of);
  show("future", report.summary.outlook.as_of);
  show("current", row.evidence_id || names[row.coverage]);
  show("later", next.evidence_id || names[next.coverage]);
  const movement = report.movement.get(row.case_id);
  const notes = {
    lost:next.coverage === "multiple" ? "Multiple bulletins cover the later date. Check their approval windows." :
      "No bulletin covers the later date. Check for a renewal before this one expires.",
    gained:"One bulletin qualifies on the later date. Recheck the catalog before using it.",
    replaced:"A different bulletin qualifies on the later date. Review the replacement wording."
  };
  const note = report.interrupted.has(row.case_id) ?
    "Coverage is interrupted. Select a date marked with an exclamation point to inspect the gap or conflict." :
    notes[movement] || "";
  show("change", note);
  $("change").hidden = !note;
  showDays(row.case_id);
}
function page() {
  const list = $("list");
  list.replaceChildren();
  for (const row of visible.slice(offset, offset + limit)) {
    const ticket = tickets.get(row.case_id), b = document.createElement("button");
    const label = text("span", ""), kind = row.coverage;
    b.value = row.case_id;
    b.className = "item";
    label.append(text("span", row.case_id), text("small", ticket.topic));
    const tone = kind === "unique" ? "good" : ticket.state === "open" ? "issue" : "";
    const first = $("filter").value === "interrupted" && firstInterruption(row.case_id);
    const issue = first && (first.coverage === "multiple" ? "Conflict" : "Gap");
    const status = first ? monthOf(first.as_of) + " " + first.as_of.slice(8) + " · " + issue : names[kind];
    b.append(label, text("span", status, "tag " + (first ? "issue" : tone)));
    b.onclick = () => {
      detail(row);
      if (matchMedia("(max-width:740px)").matches) $("detail").scrollIntoView({block:"nearest"});
    };
    list.append(b);
  }
  detail(visible[offset]);
  $("prev").disabled = offset === 0;
  $("next").disabled = offset + limit >= visible.length;
  show("range", visible.length ? (offset + 1) + "–" + Math.min(offset + limit, visible.length) + " of " + visible.length : "0 tickets");
}
function filter() {
  const kind = $("filter").value, query = $("find").value.toLowerCase();
  for (const b of document.querySelectorAll("[data-filter]")) b.setAttribute("aria-pressed", b.dataset.filter === kind);
  visible = report.items.filter(r => {
    const ticket = tickets.get(r.case_id);
    const matches = kind === "all" || r.coverage === kind || report.movement.get(r.case_id) === kind ||
      (kind === "interrupted" && report.interrupted.has(r.case_id)) ||
      (kind === "gap" && ["no_topic","no_current"].includes(r.coverage)) ||
      (kind === "restricted" && ticket.state !== "open");
    return matches && [r.case_id, ticket.topic].some(s => s.toLowerCase().includes(query));
  });
  offset = 0;
  page();
}
function choose(kind) {
  $("filter").value = kind;
  $("find").value = "";
  filter();
}
function pending() {
  const changed = $("day").value !== report.summary.as_of;
  $("dirty").hidden = !changed;
  $("export").disabled = changed;
  $("apply").disabled = !changed || !$("day").validity.valid;
  $("resetDate").hidden = $("day").value === start && report.summary.as_of === start;
}
function update(day) {
  report = projectCatalog(tickets, bulletins, day);
  const {coverage, outlook} = report.summary;
  $("day").value = day;
  pending();
  show("origin", local ? "Imported CSVs" : "Fictional example");
  $("clear").hidden = !local;
  show("size", day + "  ·  " + tickets.size + (tickets.size === 1 ? " ticket" : " tickets") +
    "  ·  " + bulletins.size + (bulletins.size === 1 ? " bulletin" : " bulletins"));
  const values = {unique:coverage.unique, multiple:coverage.multiple,
    gap:coverage.no_current + coverage.no_topic, restricted:coverage.escalation + coverage.closed};
  for (const [id, number] of Object.entries(values)) $(id).querySelector("b").textContent = number;
  show("outcome", "Tickets with one match on " + outlook.as_of + " · " + outlook.review_updates + " of " + tickets.size);
  for (const key of ["lost", "gained", "replaced"]) show(key, outlook[key] + " " + key);
  show("interrupted", report.summary.week.interrupted + " interrupted");
  choose("all");
}
function load(texts, day, own) {
  changeDate(day, 0);
  if (day > config.lastStart) throw Error("Use a date on or before " + config.lastStart + ".");
  const batch = parseCatalog(texts[0], "tickets"), records = parseCatalog(texts[1], "bulletins");
  tickets = batch;
  bulletins = records;
  local = own;
  start = day;
  show("scope", "");
  update(day);
}
function cancelFiles() {
  sequence++;
  for (const name of ["tickets", "bulletins", "asof"]) $(name).value = "";
  $("error").hidden = true;
  show("error", "");
  $("run").disabled = false;
}
async function readFile(file) {
  if (!file || !file.size || file.size > config.maxFile) throw Error("Choose two nonempty CSV files up to 2 MiB each.");
  let data;
  try { data = await file.arrayBuffer(); } catch { throw Error("Unable to read a file. Select both files again."); }
  if (data.byteLength > config.maxFile) throw Error("A file exceeds 2 MiB.");
  try { return new TextDecoder("utf-8", {fatal:true}).decode(data); }
  catch { throw Error("Save both CSVs in UTF-8."); }
}
$("import").onclick = () => {
  cancelFiles();
  $("asof").value = new Date().toISOString().slice(0,10);
  $("files").showModal();
};
$("cancel").onclick = () => $("files").close();
$("files").onclose = cancelFiles;
$("clear").onclick = () => { cancelFiles(); load(config.samples, config.day, false); };
for (const id of ["tickets", "bulletins", "asof"]) {
  $(id).oninput = () => { sequence++; $("error").hidden = true; $("run").disabled = false; };
}
$("run").onclick = async () => {
  if (!$("asof").reportValidity()) return;
  const day = $("asof").value, current = ++sequence;
  $("run").disabled = true;
  try {
    const data = await Promise.all([readFile($("tickets").files[0]), readFile($("bulletins").files[0])]);
    if (sequence !== current || !$("files").open) return;
    load(data, day, true);
    $("files").close();
  } catch (error) {
    if (sequence !== current) return;
    show("error", "Import refused. " + error.message + " Previous results are unchanged.");
    $("error").hidden = false;
    $("run").disabled = false;
  }
};
$("day").oninput = pending;
$("apply").onclick = () => { if ($("day").reportValidity()) update($("day").value); };
$("resetDate").onclick = () => update(start);
$("filter").onchange = filter;
$("find").oninput = filter;
$("all").onclick = () => choose("all");
for (const b of document.querySelectorAll("[data-filter]")) b.onclick = () => choose(b.dataset.filter);
$("prev").onclick = () => { offset -= limit; page(); };
$("next").onclick = () => { offset += limit; page(); };
$("previousSource").onclick = () => { sourceOffset -= sourceLimit; sources(); };
$("nextSource").onclick = () => { sourceOffset += sourceLimit; sources(); };
$("export").onclick = () => {
  show("scope", $("origin").textContent + " · " + report.summary.as_of +
    ". Downloads cover the full set of tickets, regardless of the current filter.");
  $("exports").showModal();
};
$("done").onclick = () => $("exports").close();
$("sampleTickets").onclick = () => download("tickets.csv", config.samples[0]);
$("sampleBulletins").onclick = () => download("bulletins.csv", config.samples[1]);
$("routes").onclick = () => download("routes.csv", catalogCSV(["case_id","action","evidence_id"], report.items));
$("cases").onclick = () => download("cases.csv", catalogCSV(config.cases, report.items));
$("changes").onclick = () => download("changes.csv", catalogCSV(config.changes, report.changes));
$("daily").onclick = () => download("daily.csv", catalogCSV(config.daily, report.daily));
$("totals").onclick = () => {
  const sort = (_, obj) => obj && typeof obj === "object" ?
    Object.fromEntries(Object.entries(obj).sort(([a],[b]) => a < b ? -1 : a > b ? 1 : 0)) : obj;
  download("coverage.json", JSON.stringify(report.summary, sort, 2) + "\n", "application/json");
};
load(config.samples, config.day, false);
