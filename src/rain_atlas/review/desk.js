// No backend, external dependencies, browser storage or actions on customer systems.
(() => {
  "use strict";
  const [reference, before, after] = /*CONTROLS*/;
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
  function save(name, value) {
    const url = URL.createObjectURL(new Blob([value], {type: "text/csv;charset=utf-8"}));
    const anchor = document.createElement("a");
    anchor.href = url;
    anchor.download = name;
    anchor.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }
  function pair(action, citation, label) {
    const td = tag("td", undefined, "answer");
    td.append(tag("span", label, "mobile"), tag("strong", action || "No answer"));
    td.append(tag("code", citation || (action ? "No citation" : "—")));
    return td;
  }
  function displayRows() {
    if (!data) return;
    const filter = find("filter").value;
    const query = find("search").value.trim().toLowerCase();
    const matches = data.rows.filter(row =>
      (filter === "all" || (filter === "issues" ? row[5] !== "correct" : row[5] === filter))
        && row[0].toLowerCase().includes(query));
    const start = page * pageSize;
    const body = find("rows");
    body.replaceChildren();
    for (const [id, action, evidence, answer, citation, finding] of matches.slice(start, start + pageSize)) {
      const row = tag("tr");
      const header = tag("th");
      header.scope = "row";
      header.append(tag("code", id));
      const result = tag("td");
      result.append(tag("span", types[finding], finding === "correct" ? "match" : "issue"));
      row.append(header, pair(action, evidence, "Reference"), pair(answer, citation, "Agent answer"), result);
      body.append(row);
    }
    const end = Math.min(matches.length, start + pageSize);
    text("range", !matches.length ? "No cases match the filter." :
      (start + 1) + "–" + end + " of " + matches.length + (matches.length === 1 ? " case" : " cases"));
    find("prev").disabled = page === 0;
    find("next").disabled = end >= matches.length;
    find("prev").parentElement.hidden = matches.length <= pageSize;
  }
  function present(key, responses) {
    data = compareActions(key, responses);
    page = 0;
    const m = data.metrics;
    const failed = m.cases - m.correct;
    text("label", active === "local" ? "Local files" : "Synthetic control " + (active === "before" ? "A" : "B"));
    text("status", failed ? "Hold" : "Ready for review");
    text("note", failed ? "Review the exceptions before resubmitting." : "A person still decides whether to proceed.");
    text("score", m.correct + " of " + m.cases + " matched");
    text("failed", failed + " to review");
    find("bar").max = m.cases;
    find("bar").value = m.correct;
    find("save").disabled = failed === 0;
    const filter = find("filter");
    filter.replaceChildren();
    const option = (key, label, count) => {
      const el = tag("option", label + " (" + count + ")");
      el.value = key;
      filter.append(el);
    };
    option("all", "All cases", m.cases);
    if (failed) option("issues", "Exceptions", failed);
    for (const [kind, label] of Object.entries(types)) {
      if (m[kind]) option(kind, label, m[kind]);
    }
    filter.value = failed ? "issues" : "all";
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
    find("filter").replaceChildren();
    find("search").value = "";
    find("error").hidden = true;
    text("error", "");
  }
  function switchTo(mode) {
    clearResults();
    active = mode;
    for (const button of ["before", "after", "local"]) {
      find(button).setAttribute("aria-pressed", String(mode === button));
    }
    const importing = mode === "local";
    find("samples").hidden = find("context").hidden = importing;
    find("reset").hidden = find("importer").hidden = !importing;
    find("reference").value = find("responses").value = "";
    find("run").disabled = true;
    if (!importing) present(reference, mode === "before" ? before : after);
  }
  async function read(file) {
    if (!file || !file.size || file.size > 2 * 1024 * 1024) throw Error("Use nonempty CSV files up to 2 MiB.");
    try {
      return new TextDecoder("utf-8", {fatal: true, ignoreBOM: true}).decode(await file.arrayBuffer());
    } catch {
      throw Error("Cannot read the selected file as UTF-8.");
    }
  }
  for (const input of ["reference", "responses"]) {
    find(input).onchange = () => {
      clearResults();
      find("run").disabled = !find("reference").files.length || !find("responses").files.length;
    };
  }
  find("run").onclick = async () => {
    clearResults();
    const current = revision;
    const source = find("reference").files[0];
    const response = find("responses").files[0];
    try {
      const [key, answers] = await Promise.all([read(source), read(response)]);
      if (current !== revision) return;
      if (source.name === response.name && key === answers)
        throw Error("Check the selected files. Choose a separate answer export and reference key.");
      present(key, answers);
      find("importer").querySelector("details").open = false;
    } catch (error) {
      if (current === revision) {
        text("error", error.message);
        find("error").hidden = false;
      }
    }
  };
  for (const name of ["before", "after", "local"]) {
    find(name).onclick = () => { if (name !== active) switchTo(name); };
  }
  find("reset").onclick = () => { switchTo("local"); find("reference").focus(); };
  find("key").onclick = () => save("key.csv", reference);
  find("answers").onclick = () => save("answers.csv", active === "before" ? before : after);
  find("save").onclick = () => { if (data) save("exceptions.csv", data.exceptions); };
  find("filter").onchange = find("search").oninput = () => { page = 0; displayRows(); };
  find("prev").onclick = () => { page--; displayRows(); };
  find("next").onclick = () => { page++; displayRows(); };
  window.addEventListener("pagehide", () => { if (active === "local") switchTo("local"); });
  switchTo("before");
})();
