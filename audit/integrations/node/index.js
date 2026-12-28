/** ATLAS Audit • server-side build client. Never bundle service credentials in browser code. */
import { createHash, createPublicKey, randomBytes, verify } from "node:crypto";
import { constants, promises as fs } from "node:fs";

const DIGEST = /^sha256:[0-9a-f]{64}$/;
const ID = /^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$/;
const UUID = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/;
const TIMESTAMP = /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{6}Z$/;
const sha256 = bytes => "sha256:" + createHash("sha256").update(bytes).digest("hex");

export class AuditError extends Error {
  name = "AuditError";
}

function ensure(ok, message = "Invalid ATLAS evidence. No release authorized.") {
  if (!ok) throw new AuditError(message);
}

function match(value, pattern = ID) {
  ensure(typeof value === "string" && pattern.test(value), "Invalid ATLAS input or identifier.");
  return value;
}

// ATLAS build signatures use compact sorted UTF-8 JSON. This schema has only
// ASCII field names and safe integer counts. Reject other numeric domains.
function canonical(value) {
  if (Array.isArray(value)) return "[" + value.map(canonical).join(",") + "]";
  if (value !== null && typeof value === "object") {
    const fields = Object.keys(value).sort().map(k => {
      ensure(/^[a-z0-9_]+$/.test(k));
      return JSON.stringify(k) + ":" + canonical(value[k]);
    });
    return "{" + fields.join(",") + "}";
  }
  ensure(value === null || typeof value === "string" || typeof value === "boolean" || Number.isSafeInteger(value));
  return JSON.stringify(value);
}

function exact(observed, expected) {
  for (const [key, value] of Object.entries(expected)) ensure(observed[key] === value);
}

function answers(rows) {
  ensure(Array.isArray(rows) && rows.length <= 4096, "Supply up to 4,096 actions.");
  let text = "case_id,action,evidence_id\n";
  const seen = new Set();
  for (const row of rows) {
    const { caseId, action, evidenceId = "" } = row;
    match(caseId);
    ensure(!seen.has(caseId), "Duplicate case ID.");
    seen.add(caseId);
    if (action !== "" || evidenceId !== "") match(action);
    if (evidenceId !== "") match(evidenceId);
    text += [caseId, action, evidenceId].join(",") + "\n";
  }
  return text;
}

/** Hash a nonempty regular artifact locally. Use immutable artifact storage. */
export async function artifactDigest(path) {
  const before = await fs.lstat(path, { bigint: true });
  const same = stat => ensure(
    stat.isFile() && stat.size > 0n && stat.dev === before.dev && stat.ino === before.ino &&
      stat.size === before.size && stat.mtimeNs === before.mtimeNs && stat.ctimeNs === before.ctimeNs,
    "Use an unchanged, nonempty regular file."
  );
  same(before);
  const fd = await fs.open(path, constants.O_RDONLY | (constants.O_NOFOLLOW || 0) | (constants.O_NONBLOCK || 0));
  try {
    same(await fd.stat({ bigint: true }));
    const hash = createHash("sha256");
    for await (const block of fd.createReadStream({ autoClose: false })) hash.update(block);
    same(await fd.stat({ bigint: true }));
    same(await fs.lstat(path, { bigint: true }));
    return "sha256:" + hash.digest("hex");
  } finally {
    await fd.close();
  }
}

async function readResponse(response) {
  if (![200, 201].includes(response.status)) {
    await response.body?.cancel();
    const id = response.headers.get("x-request-id");
    const suffix = /^[a-f0-9]{24}$/.test(id ?? "") ? " · request " + id : "";
    throw new AuditError("ATLAS refused the request (HTTP " + response.status + suffix + ").");
  }
  ensure(response.headers.get("content-type")?.split(";")[0] === "application/json");
  const chunks = [];
  let size = 0;
  for await (const chunk of response.body) {
    size += chunk.length;
    ensure(size <= 256 * 1024);
    chunks.push(chunk);
  }
  return JSON.parse(new TextDecoder("utf-8", { fatal: true }).decode(Buffer.concat(chunks)));
}

export class AtlasAudit {
  #origin;
  #token;
  #key;
  #fingerprint;

  constructor({ origin, token, publicKey }) {
    ensure(typeof origin === "string", "Provide the ATLAS origin.");
    const url = new URL(origin);
    ensure(origin === url.origin && (url.protocol === "https:" ||
      (url.protocol === "http:" && ["127.0.0.1", "localhost"].includes(url.hostname))),
      "Use a canonical HTTPS origin or HTTP on loopback only.");
    this.#origin = origin;
    this.#token = match(token, /^ata_[A-Za-z0-9_-]{43}$/);
    this.#key = createPublicKey(publicKey);
    ensure(this.#key.asymmetricKeyType === "ed25519");
    this.#fingerprint = sha256(Buffer.from(this.#key.export({format: "jwk"}).x, "base64url"));
  }

  #verified(envelope, schema) {
    ensure(Object.keys(envelope).sort().join(",") === "body,key,sha256,signature");
    const { body, signature } = envelope;
    const data = Buffer.from(canonical(body), "utf8");
    exact(envelope, { key: this.#fingerprint, sha256: sha256(data) });
    ensure(body.schema === schema);
    match(signature, /^[A-Za-z0-9+/]{86}==$/);
    ensure(verify(null, data, this.#key, Buffer.from(signature, "base64")));
    return body;
  }

  async #post(endpoint, payload, idempotencyKey) {
    const headers = { Authorization: "Bearer " + this.#token, "Content-Type": "application/json" };
    if (idempotencyKey !== undefined) headers["Idempotency-Key"] = match(idempotencyKey);
    try {
      return await readResponse(await fetch(this.#origin + "/api/v1/" + endpoint, {
        method: "POST", headers, redirect: "error", signal: AbortSignal.timeout(30000),
        body: JSON.stringify(payload), cache: "no-store", credentials: "omit",
      }));
    } catch (error) {
      if (error instanceof AuditError) throw error;
      throw new AuditError("Could not verify the ATLAS response. Keep the original key for retries.");
    }
  }

  /** A submission cannot authorize deployment. Persist its runId for the independent gate. */
  async submit({ suiteId, suitePin, build, model, artifact, rows, idempotencyKey }) {
    const request = {
      suite_id: match(suiteId, UUID), suite_pin: match(suitePin, DIGEST), build: match(build),
      model: match(model), artifact: match(artifact, DIGEST),
    };
    const csv = answers(rows);
    const { receipt } = await this.#post("runs", { ...request, answers_csv: csv }, match(idempotencyKey));
    const body = this.#verified(receipt, "atlas.audit/event/v1");
    ensure(body.kind === "run.submitted");
    exact(body.data, { ...request, request_sha256: sha256(canonical({ ...request, answers_sha256: sha256(csv) })) });
    const { status, failed } = body.data.result;
    ensure(["PENDING", "HOLD"].includes(status) && Array.isArray(failed));
    return Object.freeze({ runId: match(body.resource, UUID), runPin: receipt.sha256, status, failed: Object.freeze(failed) });
  }

  /** Throws on every non-approval, stale response, signature failure, or transport error. */
  async requireRelease({ runId, build, artifact, suitePin }) {
    const nonce = "g" + randomBytes(24).toString("hex");
    const common = { build: match(build), artifact: match(artifact, DIGEST), suite_pin: match(suitePin, DIGEST), nonce };
    const signed = await this.#post("gate", { ...common, run_id: match(runId, UUID) });
    const body = this.#verified(signed, "atlas.audit/gate/v1");
    exact(body, { ...common, run: runId });
    const now = Date.now();
    ensure(Math.abs(now - Date.parse(match(body.at, TIMESTAMP))) <= 30000);
    ensure(body.allowed === true && body.example === false && body.status === "APPROVED",
      "This build has no active release approval.");
    ensure(Date.parse(match(body.valid_until, TIMESTAMP)) > now, "The approval has expired.");
    return Object.freeze({
      runId, build, artifact, decisionPin: match(body.decision_pin, DIGEST),
      validUntil: body.valid_until, head: match(body.head, DIGEST),
    });
  }
}
