export class AuditError extends Error {}
export function artifactDigest(path: string): Promise<string>;

export interface Action {
  caseId: string;
  action: string;
  evidenceId?: string;
}
export interface Build {
  build: string;
  suitePin: string;
  artifact: string;
}
export interface Submission extends Build {
  suiteId: string;
  model: string;
  rows: readonly Action[];
  idempotencyKey: string;
}
export interface Receipt {
  readonly runId: string;
  readonly runPin: string;
  readonly status: "PENDING" | "HOLD";
  readonly failed: readonly string[];
}
export interface Permission {
  readonly runId: string;
  readonly build: string;
  readonly artifact: string;
  readonly decisionPin: string;
  readonly validUntil: string;
  readonly head: string;
}
export class AtlasAudit {
  constructor(options: { origin: string; token: string; publicKey: string });
  submit(input: Submission): Promise<Receipt>;
  /** Throws on any failure. Check immediately before deployment. */
  requireRelease(input: Build & { runId: string }): Promise<Permission>;
}
