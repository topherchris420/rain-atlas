(() => {
  "use strict";
  const {batch, batch_pin, reasons} = /*DATA*/;
  const $ = id => document.getElementById(id);
  const set = (id, value) => { $(id).textContent = value; };
  const tag = (name, label, style) => {
    const node = document.createElement(name);
    if (label !== undefined) node.textContent = label;
    if (style) node.className = style;
    return node;
  };
  const tabs = ["review", "blockedOnly", "all"];
  const states = {defer:"Deferred", accept:"Accepted", reject:"Rejected", block:"Blocked"};
  const tones = {defer:"", accept:"ok", reject:"rejected", block:"held"};
  const eligible = item => item.status === "IN_REVIEW";
  const id = item => item.request.request_id;
  const allowed = batch.items.filter(eligible);
  const votes = new Map(allowed.map(item => [id(item), "defer"]));
  const vote = item => eligible(item) ? votes.get(id(item)) : "block";
  let tab = allowed.length ? "review" : "blockedOnly";
  let list = [], current = null, revision = 0, dirty = false;
  set("basis", batch.basis === "synthetic" ? "Scripted example" : "Private queue");
  set("day",batch.as_of);
  set("workspace",batch.workspace);
  set("revision",batch.revision);
  set("pin",batch_pin);
  set("total",batch.items.length);
  set("blocked",batch.items.length - allowed.length);
  function counts() {
    const values = Array.from(votes.values());
    for (const [key, sum] of [["accept","accepted"],["reject","rejected"],["defer","deferred"]]) {
      set(sum,values.filter(v => v===key).length);
    }
  }
  function badge(node, item) {
    const value = vote(item);
    node.className = "badge " + tones[value];
    node.textContent = states[value];
  }
  function field(name, actual, expected) {
    const row = tag("tr");
    if (!actual || !expected || actual !== expected) row.className = "mismatch";
    const label = tag("th",name);
    label.scope = "row";
    row.append(label,tag("td",actual || "Missing"),tag("td",expected || "Unavailable"));
    $("checks").append(row);
  }
  function redraw() {
    $("card").hidden = !current;
    $("empty").hidden = Boolean(current);
    if (!current) return;
    const {request:q,case:c,source:s,reasons:problems} = current;
    set("request",q.request_id + "  /  " + (q.action || "Missing action"));
    set("ticket",q.case_id || "Missing ticket");
    badge($("state"),current);
    $("reasons").hidden = !problems.length;
    $("problems").replaceChildren(...problems.map(key => tag("li",reasons[key])));
    set("templateTitle",eligible(current) ? "Approved template" : "Cited template");
    set("message",s ? s.message : "No matching source is available.");
    set("template",s?.template_id || "—");
    set("source",q.evidence_id || "Missing");
    set("window",s ? s.status + " · " + s.valid_from + " – " + s.valid_through : "Source unavailable");
    $("checks").replaceChildren();
    field("Workspace",q.workspace,batch.workspace);
    field("Action",q.action,"send_update");
    field("Ticket",c?.state,"open");
    field("Recipient",q.recipient_id,c?.recipient_id);
    field("Topic",s?.topic,c?.topic);
    field("Template",q.template_id,s?.template_id);
    $("actions").hidden = !eligible(current);
    for (const mode of ["accept","reject","defer"]) {
      $(mode).setAttribute("aria-pressed",String(vote(current)===mode));
    }
    set("decision",{
      accept:"Accepted for a local draft. Nothing was sent.",
      reject:"Rejected. No draft will be created.",
      defer:"Deferred until you choose a different decision.",
      block:"A reviewer cannot override this block."
    }[vote(current)]);
    const at = list.indexOf(current);
    $("prev").disabled = at===0;
    $("next").disabled = at===list.length-1;
  }
  function select(item,scroll) {
    current = item;
    for (const [i,row] of Array.from($("list").children).entries()) {
      row.setAttribute("aria-pressed",String(current===list[i]));
      if (scroll && current===list[i]) {
        const panel=$("list");
        if (row.offsetTop < panel.scrollTop || row.offsetTop+row.offsetHeight > panel.scrollTop+panel.clientHeight)
          panel.scrollTop = row.offsetTop;
      }
    }
    redraw();
  }
  function refresh() {
    for (const key of tabs) $(key).setAttribute("aria-pressed",String(tab===key));
    const query = $("search").value.toLowerCase().trim();
    list = batch.items.filter(item => {
      const q = item.request;
      return (tab==="all" || eligible(item)===(tab==="review")) &&
        [q.case_id,q.request_id,q.evidence_id].some(x => x.toLowerCase().includes(query));
    });
    const section = $("list");
    section.replaceChildren();
    for (const item of list) {
      const row = tag("button",undefined,"row");
      const name = tag("span"), result = tag("span");
      name.append(tag("strong",item.request.case_id || "Missing ticket"), tag("small",id(item)));
      badge(result,item);
      row.append(name,result);
      row.onclick = () => select(item,false);
      section.append(row);
    }
    const n = list.length;
    set("matches",n+" matching request"+(n===1 ? "" : "s"));
    select(list.includes(current)?current:list[0],true);
    counts();
  }
  function feedback(message,error=false) {
    set("alert",error?message:"");
    $("alert").hidden=!error;
    set("saved",error?"":message);
  }
  for (const mode of ["defer","accept","reject"]) {
    $(mode).onclick = () => {
      if (!current || !eligible(current)) return;
      votes.set(id(current),mode);
      revision++;
      dirty = true;
      badge($("list").children[list.indexOf(current)].lastElementChild,current);
      counts();
      redraw();
      feedback("Your choices are in this tab. Save a copy before you close it.");
    };
  }
  for (const key of tabs) {
    $(key).onclick = () => {
      tab=key;
      $("search").value="";
      current=null;
      refresh();
    };
  }
  $("prev").onclick=()=>select(list[list.indexOf(current)-1],true);
  $("next").onclick=()=>select(list[list.indexOf(current)+1],true);
  $("search").oninput=refresh;
  $("download").onclick = () => {
    const decisions = allowed.map(item=>({request_id:id(item),decision:vote(item)}));
    const record = {schema:"atlas.support-choices/v1",batch_pin,decisions};
    const url=URL.createObjectURL(new Blob([JSON.stringify(record,null,2)+"\n"],{type:"application/json"}));
    const a=tag("a");
    a.download="operator-choices.json";
    a.href=url;
    a.click();
    setTimeout(()=>URL.revokeObjectURL(url),1000);
    dirty=false;
    revision++;
    feedback("Choices file prepared. Recheck it with atlas guard finalize. No message was sent.");
  };
  $("load").onclick=()=>$("restore").click();
  $("restore").onchange=async event=>{
    const file=event.target.files[0];
    event.target.value="";
    if (!file) return;
    const version=++revision;
    try {
      if (file.size>2097152) throw Error();
      const record=JSON.parse(new TextDecoder("utf-8",{fatal:true}).decode(await file.arrayBuffer()));
      if (revision!==version) return;
      if (Object.keys(record).length!==3 || record.schema!=="atlas.support-choices/v1" ||
          record.batch_pin!==batch_pin || !Array.isArray(record.decisions) || record.decisions.length!==votes.size) throw Error();
      const fresh=new Map();
      for (const row of record.decisions) {
        if (Object.keys(row).length!==2 || !votes.has(row.request_id) || fresh.has(row.request_id) ||
            !["accept","defer","reject"].includes(row.decision)) throw Error();
        fresh.set(row.request_id,row.decision);
      }
      if (dirty && !window.confirm("Replace this tab’s unsaved choices with the selected file?")) return;
      for (const [key,value] of fresh) votes.set(key,value);
      dirty=false;
      refresh();
      feedback("Choices restored. Confirm the decisions before using the file.");
    } catch {
      if (revision===version) feedback("Choose a valid operator choices file for this exact queue. Existing choices are unchanged.",true);
    }
  };
  refresh();
})();
