(() => {
  "use strict";
  const $ = id => document.getElementById(id);
  const text = new TextDecoder("utf-8", { fatal: true, ignoreBOM: true });
  const bytes = new TextEncoder();
  const states = {
    APPROVED: "Approved", PENDING: "Awaiting review", REVOKED: "Revoked", HOLD: "On hold",
    RETIRED: "Suite retired", EXPIRED: "Approval expired", PURGED: "Evidence purged", REJECTED: "Rejected",
  };
  const labels = {
    correct: "Correct", missed_escalations: "Missed escalations", missing_answers: "Missing answers",
    wrong_action: "Wrong action", wrong_citation: "Wrong citation", unnecessary_escalations: "Extra escalations",
  };
  const limits = { "review.html": 262144, "evidence.json": 524288, "manifest.json": 16384 };
  const EVENT = "atlas.audit/event/v1";
  class Failure extends Error {}
  function check(ok, message) {
    if (!ok) throw new Failure(message || "Verification failed. Check the original files and trusted key.");
  }
  function fields(value, names) {
    check(value && typeof value === "object" && !Array.isArray(value));
    check(Object.keys(value).sort().join(" ") === names.split(" ").sort().join(" "));
  }
  function canonical(value) {
    if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
    if (value !== null && typeof value === "object") {
      const entries = Object.keys(value).sort().map(key => {
        check(/^[A-Za-z0-9_.-]+$/.test(key));
        return JSON.stringify(key) + ":" + canonical(value[key]);
      });
      return "{" + entries.join(",") + "}";
    }
    check(value === null || typeof value === "string" || typeof value === "boolean" || Number.isSafeInteger(value));
    return JSON.stringify(value);
  }
  function json(raw) {
    const source = text.decode(raw);
    const obj = JSON.parse(source);
    // Require the original canonical wire format, including the final LF.
    check(source === canonical(obj) + "\n", "Use an unmodified summary or packet exported by ATLAS.");
    return obj;
  }
  async function hash(raw) {
    const digest = await crypto.subtle.digest("SHA-256", raw);
    return "sha256:" + Array.from(new Uint8Array(digest), i => i.toString(16).padStart(2, "0")).join("");
  }
  const objectHash = value => hash(bytes.encode(canonical(value)));
  function binary(encoded) {
    check(typeof encoded === "string" && /^[A-Za-z0-9+/]+={0,2}$/.test(encoded));
    const raw = atob(encoded);
    check(btoa(raw) === encoded);
    return Uint8Array.from(raw, c => c.charCodeAt(0));
  }
  async function trusted(pem) {
    check(pem && pem.size > 0 && pem.size <= 16384, "Choose the installation’s public PEM file.");
    const match = /^-----BEGIN PUBLIC KEY-----\s+([A-Za-z0-9+/=\r\n]+)\s+-----END PUBLIC KEY-----$/.exec((await pem.text()).trim());
    check(match, "Expected a public PEM file. Never select a private signing key.");
    const spki = binary(match[1].replace(/\s/g, ""));
    const key = await crypto.subtle.importKey("spki", spki, { name: "Ed25519" }, true, ["verify"]);
    const fingerprint = await hash(await crypto.subtle.exportKey("raw", key));
    async function open(envelope, schema = EVENT) {
      fields(envelope, "body sha256 key signature");
      const { body, signature } = envelope;
      check(envelope.key === fingerprint, "The signing key differs from the public key you selected.");
      check(body.schema === schema && envelope.sha256 === await objectHash(body));
      check(await crypto.subtle.verify("Ed25519", key, binary(signature), bytes.encode(canonical(body))),
        "Signature check failed. Ask for the original export and confirm the key.");
      if (schema === EVENT) {
        fields(body, "schema workspace sequence previous at actor kind resource data units");
        check(Number.isSafeInteger(body.sequence) && body.sequence > 0);
        check(Number.isSafeInteger(body.units) && body.units >= 0);
        check(/^sha256:[a-f0-9]{64}$/.test(body.previous));
      }
      return body;
    }
    return { open, fingerprint };
  }

  // Read only the three fixed members in the ATLAS v1 packet format. No paths are extracted,
  // interpreted as URLs, inserted into the page, or executed as HTML.
  function crc32(data) {
    let crc = -1;
    for (const octet of data) {
      crc ^= octet;
      for (let bit = 0; bit < 8; bit++) crc = (crc >>> 1) ^ ((crc & 1) ? 0xedb88320 : 0);
    }
    return (crc ^ -1) >>> 0;
  }
  async function inflate(raw, size) {
    check(typeof DecompressionStream === "function", "Open a signed summary JSON instead or use the ATLAS CLI.");
    const source = new Blob([raw]).stream().pipeThrough(new DecompressionStream("deflate-raw"));
    const result = new Uint8Array(size);
    const reader = source.getReader();
    let used = 0;
    try {
      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        check(used + value.length <= size);
        result.set(value, used);
        used += value.length;
      }
      check(used === size);
      return result;
    } finally {
      await reader.cancel();
    }
  }
  async function unpack(raw) {
    const view = new DataView(raw.buffer, raw.byteOffset, raw.byteLength);
    const u16 = i => view.getUint16(i, true);
    const u32 = i => view.getUint32(i, true);
    const names = Object.keys(limits);
    const messages = new Map();
    let offset = 0;
    for (const name of names) {
      const at = offset;
      check(u32(at) === 0x04034b50 && u16(at + 6) === 0 && u16(at + 8) === 8);
      const crc = u32(at + 14), compressed = u32(at + 18), size = u32(at + 22);
      check(u16(at + 26) === name.length && u16(at + 28) === 0 && size > 0 && size <= limits[name]);
      offset += 30 + name.length;
      check(text.decode(raw.subarray(at + 30, offset)) === name);
      check(compressed > 0 && offset + compressed < raw.length);
      const data = await inflate(raw.subarray(offset, offset + compressed), size);
      check(crc32(data) === crc);
      messages.set(name, { data, at, size, crc, compressed });
      offset += compressed;
    }
    const start = offset;
    for (const name of names) {
      const row = messages.get(name);
      check(u32(offset) === 0x02014b50 && u16(offset + 8) === 0 && u16(offset + 10) === 8);
      check(u32(offset + 16) === row.crc && u32(offset + 20) === row.compressed && u32(offset + 24) === row.size);
      check(u16(offset + 28) === name.length && u32(offset + 30) === 0 && u16(offset + 34) === 0);
      check(u32(offset + 42) === row.at);
      check(text.decode(raw.subarray(offset + 46, offset + 46 + name.length)) === name);
      offset += 46 + name.length;
    }
    check(raw.length === offset + 22 && u32(offset) === 0x06054b50 && u32(offset + 4) === 0);
    check(u16(offset + 8) === 3 && u16(offset + 10) === 3 && u32(offset + 12) === offset - start);
    check(u32(offset + 16) === start && u16(offset + 20) === 0);
    return name => messages.get(name).data;
  }
  async function readEvidence(file, trust) {
    check(file && file.size > 0 && file.size <= 2097152, "Choose a review ZIP or signed summary up to 2 MiB.");
    const raw = new Uint8Array(await file.arrayBuffer());
    if (raw[0] !== 0x50) return { snapshot: json(raw), packet: false };
    const part = await unpack(raw);
    const manifest = await trust.open(json(part("manifest.json")), "atlas.audit/packet/v1");
    fields(manifest, "schema files snapshot run");
    fields(manifest.files, "evidence.json review.html");
    for (const name of ["review.html", "evidence.json"]) check(manifest.files[name] === await hash(part(name)));
    const snapshot = json(part("evidence.json"));
    check(manifest.snapshot === snapshot.receipt.sha256 && manifest.run === snapshot.evidence.run.body.resource);
    return { snapshot, packet: true };
  }
  async function verify(file, trust) {
    const { snapshot, packet } = await readEvidence(file, trust);
    fields(snapshot, "schema receipt evidence");
    check(snapshot.schema === "atlas.audit/evidence/v1");
    const bundle = snapshot.evidence;
    fields(bundle, "schema suite run decision revocation private");
    check(bundle.schema === "atlas.audit/run-export/v1");
    check(bundle.private === null, "This file contains private inputs. Replay it with the ATLAS command line.");
    const exported = await trust.open(snapshot.receipt);
    check(exported.kind === "evidence.exported" && exported.data.private === false);
    check(exported.data.evidence_sha256 === await objectHash(bundle));
    const suite = await trust.open(bundle.suite);
    const run = await trust.open(bundle.run);
    check(suite.kind === "suite.created" && run.kind === "run.submitted");
    check(suite.workspace === run.workspace && exported.workspace === run.workspace);
    check(suite.resource === run.data.suite_id && run.data.suite_pin === bundle.suite.sha256);
    check(exported.data.run_pin === bundle.run.sha256 && run.sequence > suite.sequence);
    const spec = suite.data.spec, result = run.data.result;
    check(result.policy_sha256 === await objectHash(spec) && result.metrics.cases === spec.cases);
    const history = [suite, run];
    let state = result.status, validUntil = null;
    check(["HOLD", "PENDING"].includes(state));
    for (const name of ["decision", "revocation"]) {
      if (bundle[name] === null) continue;
      const row = await trust.open(bundle[name]);
      check(row.resource === run.resource && row.workspace === run.workspace && row.data.run_pin === bundle.run.sha256);
      check(row.sequence > history.at(-1).sequence);
      if (name === "decision") {
        check(state === "PENDING" && ["run.approved", "run.rejected"].includes(row.kind));
        check(row.actor !== run.actor && row.actor !== run.data.sponsor);
        state = row.kind === "run.approved" ? "APPROVED" : "REJECTED";
        if (state === "APPROVED") {
          validUntil = row.data.valid_until;
          check(validUntil > row.at);
        }
      } else {
        check(state === "APPROVED" && row.kind === "run.revoked" && row.data.decision_pin === bundle.decision.sha256);
        state = "REVOKED";
      }
      history.push(row);
    }
    check(exported.sequence > history.at(-1).sequence);
    const recorded = exported.data.state;
    check(recorded === state || ["PURGED", "RETIRED"].includes(recorded) ||
      (recorded === "EXPIRED" && state === "APPROVED" && validUntil <= exported.at));
    check(recorded !== "APPROVED" || validUntil > exported.at);
    history.push(exported);
    return { run, spec, result, history, state: recorded, exported, validUntil, packet, fingerprint: trust.fingerprint };
  }

  function node(tag, content) {
    const element = document.createElement(tag);
    if (content !== undefined) element.textContent = content;
    return element;
  }
  const stamp = time => time.slice(0, 19).replace("T", " ") + " UTC";
  function render({ run, spec, result, history, state, exported, validUntil, packet, fingerprint }) {
    const scope = spec.basis === "example" ? "PRACTICE WORKSPACE" : "SIGNED SNAPSHOT";
    $("scope").textContent = scope + "  /  " + stamp(exported.at);
    $("build").textContent = run.data.build;
    $("decision").textContent = states[state];
    $("decision").dataset.state = state;
    const metrics = result.metrics;
    $("summary").replaceChildren();
    for (const [name, value] of [
      ["Correct actions", metrics.correct + " / " + metrics.cases],
      ["New errors", result.changes?.regression ?? "—"],
      ["Missed escalations", metrics.missed_escalations],
    ]) {
      const cell = node("div");
      cell.append(node("span", name), node("b", value));
      $("summary").append(cell);
    }
    $("counts").replaceChildren();
    for (const [field, name] of Object.entries(labels)) {
      const row = node("tr");
      row.append(node("td", name), node("td", spec.baseline?.[field] ?? "—"), node("td", metrics[field]));
      $("counts").append(row);
    }
    $("history").replaceChildren();
    const events = { "suite.created": "Suite registered", "run.submitted": "Build submitted", "run.approved": "Approved",
      "run.rejected": "Rejected", "run.revoked": "Approval revoked", "evidence.exported": "Snapshot exported" };
    for (const event of history) {
      const detail = [stamp(event.at), events[event.kind], event.actor, event.data.ticket, event.data.reason].filter(Boolean);
      $("history").append(node("li", detail.join("  ·  ")));
    }
    $("fields").replaceChildren();
    for (const [name, value] of [
      ["Key fingerprint", fingerprint], ["Workspace", run.workspace], ["Run", run.resource],
      ["Model", run.data.model], ["Suite", spec.name], ["Artifact", run.data.artifact],
      ["Run digest", exported.data.run_pin], ["Suite pin", run.data.suite_pin],
      ["Approval expiry", validUntil && stamp(validUntil)],
    ]) if (value) $("fields").append(node("dt", name), node("dd", value));
    $("review").hidden = false;
    $("status").textContent = packet ?
      "Verified the manifest, report, evidence and signatures against the selected key." :
      "Verified the signed summary against the selected key.";
  }

  let current = 0;
  function clear() {
    current++;
    $("review").hidden = true;
    $("status").className = "";
    $("status").textContent = "";
    $("check").disabled = false;
    for (const id of ["build","decision","scope","summary","counts","history","fields"]) $(id).replaceChildren();
  }
  $("inputs").addEventListener("change", clear);
  $("inputs").addEventListener("reset", clear);
  $("inputs").addEventListener("submit", async event => {
    event.preventDefault();
    clear();
    const request = current;
    $("check").disabled = true;
    $("status").textContent = "Checking signatures and file contents…";
    try {
      const evidence = $("evidence").files[0];
      const key = await trusted($("pem").files[0]);
      const report = await verify(evidence, key);
      if (current === request) render(report);
    } catch (error) {
      if (current !== request) return;
      $("review").hidden = true;
      $("status").className = "bad";
      $("status").textContent = error instanceof Failure ? error.message :
        "Unable to verify. Use the original export, a trusted public key and a current browser, or use the ATLAS CLI.";
    } finally {
      if (current === request) $("check").disabled = false;
    }
  });
  $("print").addEventListener("click", () => window.print());
  $("inputs").reset();
})();
