// No backend, external dependencies, browser storage or actions on customer systems.
(() => {
  "use strict";
  const [reference, before, after, update] = /*CONTROLS*/;
  const modes = ["compare", "before", "after", "local"];
  const files = ["reference", "responses", "previous"];
  const transitions = {regression: "New errors", fixed: "Fixed", persistent: "Still wrong", stable: "Still correct"};
  const states = {...transitions, regression: "New error"};
  const find = id => document.getElementById(id);
  const text = (id, value) => { find(id).textContent = value; };
  const types = {
    missed_escalations: "Missed escalation", wrong_action: "Wrong action",
    wrong_citation: "Wrong citation", missing_answers: "Missing answer",
    unnecessary_escalations: "Unnecessary escalation", correct: "Match"
  };
  const pageSize = 12;
  let data, active, page, revision = 0;
  function tag(name, value, style) {
    const e = document.createElement(name);
    if (value !== undefined) e.textContent = value;
    if (style) e.className = style;
    return e;
  }
  function save(name, value, mime = "text/csv") {
    const url = URL.createObjectURL(new Blob([value], {type: mime + ";charset=utf-8"}));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function summary() {
    // Build an allowlisted document from counters and fixed labels only. Never
    // clone the private table, the import controls, a search field or a filename.
    const doc = document.implementation.createHTMLDocument("Agent action audit | R.A.I.N. ATLAS");
    doc.documentElement.lang = "en";
    const meta = attrs => {
      const el = tag("meta");
      for (const [key, value] of Object.entries(attrs)) el.setAttribute(key, value);
      doc.head.append(el);
    };
    meta({charset: "utf-8"});
    meta({name: "viewport", content: "width=device-width,initial-scale=1"});
    const policy = document.querySelector("meta[http-equiv]").content;
    meta({"http-equiv":"Content-Security-Policy", content: policy.replace(/script-src [^;]+/, "script-src 'none'")});
    doc.head.append(document.querySelector("style").cloneNode(true));
    doc.body.className = "snapshot";
    const origin = active === "local" ? "Local files" : "Scripted example";
    const head = tag("header", undefined, "line");
    head.append(tag("strong", "R.A.I.N. ATLAS"), tag("span", origin + " · Offline preview"));
    const main = tag("main");
    const m = data.metrics;
    const result = m.correct === m.cases ? "Ready for review" : "Hold";
    main.append(tag("h1", "Agent action audit"), tag("h2", result + " · " + m.correct + " of " + m.cases + " matched"));
    if (data.counts) {
      const list = tag("dl", undefined, "totals");
      for (const [name, label] of Object.entries(transitions)) {
        const cell = tag("div", undefined, name);
        cell.append(tag("dt", label), tag("dd", data.counts[name]));
        list.append(cell);
      }
      main.append(list);
    }
    const table = tag("table"), th = tag("tr"), body = tag("tbody"), thead = tag("thead");
    th.append(tag("th", "Cases"));
    if (data.previous) th.append(tag("th", "Previous"));
    th.append(tag("th", "Candidate"));
    thead.append(th);
    for (const [name, label] of Object.entries(types)) {
      const row = tag("tr");
      row.append(tag("th", label));
      if (data.previous) row.append(tag("td", data.previous[name]));
      row.append(tag("td", m[name]));
      body.append(row);
    }
    table.append(thead, body);
    main.append(table, tag("p", "Only the candidate determines the status. Every action and source ID must match the reviewer’s key. Missing answers count as errors."));
    main.append(tag("p", "This preview omits private rows and does not record a ledger. Verify the inputs separately. A person decides whether to proceed. No action was executed."));
    doc.body.append(head, main, tag("footer", "Vers3Dynamics · Local review tools"));
    save("audit-summary.html", "<!doctype html>\n" + doc.documentElement.outerHTML, "text/html");
  }
  function pair(action, citation, label, finding) {
    const td = tag("td", undefined, "answer");
    td.append(tag("span", label, "mobile"), tag("strong", action || "No answer"));
    td.append(tag("code", citation || (action ? "No citation" : "—")));
    if (finding && finding !== "correct") td.append(tag("small", types[finding], "reason"));
    return td;
  }
  function displayRows() {
    if (!data) return;
    const filter = find("filter").value;
    const query = find("search").value.trim().toLowerCase();
    for (const btn of find("movements").children) btn.setAttribute("aria-pressed", String(filter === btn.value));
    const matches = data.rows.filter(row => {
      const include = filter === "all" || (filter === "issues" && row[5] !== "correct")
        || row[5] === filter || data.details?.get(row[0]).change === filter;
      return include && row[0].toLowerCase().includes(query);
    });
    const start = page * pageSize;
    const body = find("rows");
    body.replaceChildren();
    for (const [id, action, evidence, answer, citation, finding] of matches.slice(start, start + pageSize)) {
      const row = tag("tr");
      const header = tag("th");
      header.scope = "row";
      header.append(tag("code", id));
      const result = tag("td");
      const prior = data.details?.get(id);
      result.append(tag("span", prior ? states[prior.change] : types[finding], finding === "correct" ? "match" : "issue"));
      row.append(header, pair(action, evidence, "Reference"));
      if (prior) row.append(pair(prior.action, prior.citation, "Previous", prior.outcome));
      row.append(pair(answer, citation, "Candidate", prior && finding), result);
      body.append(row);
    }
    const end = Math.min(matches.length, start + pageSize);
    text("range", !matches.length ? "No cases match the filter." :
      (start + 1) + "–" + end + " of " + matches.length + (matches.length === 1 ? " case" : " cases"));
    find("prev").disabled = page === 0;
    find("next").disabled = end >= matches.length;
    find("prev").parentElement.hidden = matches.length <= pageSize;
  }
  function present(key, responses, previous) {
    data = previous ? compareVersions(key, previous, responses) : compareActions(key, responses);
    page = 0;
    const m = data.metrics;
    const failed = m.cases - m.correct;
    text("label", {local: "Local candidate", compare: "Candidate · Scripted update",
      before: "Synthetic control A", after: "Synthetic control B"}[active]);
    text("status", failed ? "Hold" : "Ready for review");
    text("note", data.previous ? "Previous version matched " + data.previous.correct + " of " + m.cases + " cases."
      : failed ? "Review the exceptions before resubmitting." : "A person still decides whether to proceed.");
    text("score", m.correct + " of " + m.cases + " matched");
    text("failed", failed + " to review");
    find("bar").max = m.cases;
    find("bar").value = m.correct;
    find("save").disabled = failed === 0;
    find("prevHeading").hidden = find("saveChanges").hidden = find("movements").hidden = !data.previous;
    find("cases").classList.toggle("paired", Boolean(data.previous));
    text("findingHeading", data.previous ? "Change" : "Finding");
    const filter = find("filter");
    filter.replaceChildren();
    const option = (key, label, count) => {
      const el = tag("option", label + " (" + count + ")");
      el.value = key;
      filter.append(el);
    };
    option("all", "All cases", m.cases);
    if (failed) option("issues", "Exceptions", failed);
    if (data.previous) {
      for (const [name, label] of Object.entries(transitions)) {
        const count = data.counts[name];
        option(name, label, count);
        const btn = tag("button", undefined, name);
        btn.value = name;
        btn.append(tag("span", label), tag("strong", count));
        btn.onclick = () => {
          filter.value = filter.value === name ? "all" : name;
          find("search").value = "";
          page = 0;
          displayRows();
        };
        find("movements").append(btn);
      }
    }
    for (const [kind, label] of Object.entries(types)) {
      if (m[kind]) option(kind, label, m[kind]);
    }
    filter.value = data.counts?.regression ? "regression" : failed ? "issues" : "all";
    find("search").value = "";
    displayRows();
    find("results").hidden = false;
  }
  function clearResults() {
    data = null;
    revision++;
    find("results").hidden = true;
    for (const id of ["label", "status", "score", "failed", "note", "range"]) text(id, "");
    find("bar").value = 0;
    find("bar").max = 1;
    find("rows").replaceChildren();
    find("movements").replaceChildren();
    find("filter").replaceChildren();
    find("search").value = "";
    find("error").hidden = true;
    text("error", "");
  }
  function switchTo(mode) {
    clearResults();
    active = mode;
    for (const button of modes) {
      find(button).setAttribute("aria-pressed", String(mode === button));
    }
    const importing = mode === "local";
    find("samples").hidden = find("context").hidden = importing;
    find("reset").hidden = find("importer").hidden = !importing;
    for (const name of files) find(name).value = "";
    find("removePrevious").hidden = true;
    find("importer").querySelector("details").open = true;
    find("run").disabled = true;
    find("prior").hidden = mode !== "compare";
    text("answers", mode === "compare" ? "Save candidate" : "Save answers");
    text("context", mode === "compare"
      ? "Scripted example · Both versions match 8 of 12 cases. Two fixes hide two new errors. Select a group to inspect it."
      : "These synthetic support cases use scripted answers. Sample B copies the key in a different order.");
    if (mode === "compare") present(reference, update, before);
    else if (!importing) present(reference, mode === "before" ? before : after);
  }
  async function read(file) {
    if (!file || !file.size || file.size > 2 * 1024 * 1024) throw Error("Use nonempty CSV files up to 2 MiB.");
    try {
      return new TextDecoder("utf-8", {fatal: true, ignoreBOM: true}).decode(await file.arrayBuffer());
    } catch {
      throw Error("Cannot read the selected file as UTF-8.");
    }
  }
  for (const input of files) {
    find(input).onchange = () => {
      clearResults();
      find("removePrevious").hidden = !find("previous").files.length;
      find("run").disabled = !find("reference").files.length || !find("responses").files.length;
    };
  }
  find("removePrevious").onclick = () => {
    find("previous").value = "";
    find("previous").onchange();
    find("previous").focus();
  };
  find("run").onclick = async () => {
    clearResults();
    const current = revision;
    const inputs = files.map(name => find(name).files[0]).filter(Boolean);
    try {
      const contents = await Promise.all(inputs.map(read));
      if (current !== revision) return;
      for (const [i, file] of inputs.entries()) {
        if (inputs.slice(0,i).some((other,j) => file.name === other.name && contents[i] === contents[j]))
          throw Error("Check the selected files. Choose a separate file for the key and each version.");
      }
      present(...contents);
      find("importer").querySelector("details").open = false;
    } catch (error) {
      if (current === revision) {
        text("error", error.message);
        find("error").hidden = false;
      }
    }
  };
  for (const name of modes) {
    find(name).onclick = () => { if (name !== active) switchTo(name); };
  }
  find("reset").onclick = () => { switchTo("local"); find("reference").focus(); };
  find("key").onclick = () => save("key.csv", reference);
  find("prior").onclick = () => save("previous.csv", before);
  find("answers").onclick = () => active === "compare" ? save("candidate.csv", update)
    : save("answers.csv", active === "before" ? before : after);
  find("save").onclick = () => { if (data) save("exceptions.csv", data.exceptions); };
  find("saveChanges").onclick = () => { if (data?.changes) save("changes.csv", data.changes); };
  find("share").onclick = () => { if (data) summary(); };
  find("filter").onchange = find("search").oninput = () => { page = 0; displayRows(); };
  find("prev").onclick = () => { page--; displayRows(); };
  find("next").onclick = () => { page++; displayRows(); };
  window.addEventListener("pagehide", () => { if (active === "local") switchTo("local"); });
  switchTo("compare");
})();
