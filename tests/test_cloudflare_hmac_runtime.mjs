import assert from "node:assert/strict";
import { readFile } from "node:fs/promises";
import vm from "node:vm";
import { webcrypto } from "node:crypto";

const workerPath = process.argv[2];
if (!workerPath) throw new Error("worker.js path argument is required");
const source = await readFile(workerPath, "utf8");

const helperStart = source.indexOf("const hex=");
const signerEnd = source.indexOf("async function runWithIdentity", helperStart);
const verifierStart = source.indexOf("async function verifyGatewayProof");
const verifierEnd = source.indexOf("export default", verifierStart);
assert.ok(helperStart >= 0 && signerEnd > helperStart, "signing helpers not found");
assert.ok(verifierStart >= 0 && verifierEnd > verifierStart, "verification helper not found");

const helperSource = source.slice(helperStart, signerEnd);
const verifierSource = source.slice(verifierStart, verifierEnd);
const context = {
  crypto: webcrypto,
  TextEncoder,
  Uint8Array,
};
vm.runInNewContext(
  helperSource + verifierSource +
    "\nglobalThis.__gatewayTest = { signGatewayProof, verifyGatewayProof, hashRequestPayload };",
  context,
);

const { signGatewayProof, verifyGatewayProof, hashRequestPayload } = context.__gatewayTest;
const secret = "a".repeat(64);
const identity = {
  issuer: "https://example.supabase.co/auth/v1",
  userId: "11111111-1111-4111-8111-111111111111",
  role: "operator",
  departmentId: null,
};
const tenantId = "22222222-2222-4222-8222-222222222222";
const requestId = "dang-test-request-0001";
const requestPayload = {
  request: "Create a test inventory summary",
  operation: null,
  requestedWorkflowIds: [],
  requiresKnowledge: false,
  requestedTools: [],
  payload: { z: 1, a: { y: 2, b: 3 } },
};
const requestHash = await hashRequestPayload(requestPayload);
const proof = await signGatewayProof(
  { DANG_GATEWAY_HMAC_KEY: secret },
  identity,
  tenantId,
  requestId,
  requestHash,
);
const body = {
  ...requestPayload,
  requestId,
  gatewayStatus: "VERIFIED_GATEWAY",
  securityContext: {
    verified: true,
    tenantId,
    userId: identity.userId,
    roles: [identity.role],
    departmentId: null,
  },
  gatewayProof: proof,
};

const consumed = new Set();
const consumedIdempotencyKeys = new Set();
const env = {
  DANG_GATEWAY_HMAC_KEY: secret,
  DANG_SUPABASE_URL: "https://example.supabase.co",
  DANG_REPLAY: {
    idFromName: (name) => name,
    get: (_scope) => ({
      fetch: async (_url, init) => {
        const payload = JSON.parse(init.body);
        if (consumed.has(payload.jti) || consumedIdempotencyKeys.has(payload.idempotencyKey)) {
          return { ok: false, json: async () => ({ accepted: false }) };
        }
        consumed.add(payload.jti);
        consumedIdempotencyKeys.add(payload.idempotencyKey);
        return { ok: true, json: async () => ({ accepted: true }) };
      },
    }),
  },
};

const changedTask = await verifyGatewayProof(env, {
  ...body,
  request: "Change this task after it was signed",
});
assert.equal(changedTask.verified, false);
assert.equal(changedTask.code, "PROOF_CLAIMS_INVALID");
assert.equal(consumed.size, 0, "tampered payload must not consume a JTI");

const badSignature = {
  ...body,
  gatewayProof: { ...proof, signature: (proof.signature[0] === "0" ? "1" : "0") + proof.signature.slice(1) },
};
const invalidSignature = await verifyGatewayProof(env, badSignature);
assert.equal(invalidSignature.verified, false);
assert.equal(invalidSignature.code, "SIGNATURE_INVALID");
assert.equal(consumed.size, 0, "invalid signature must not consume a JTI");

const accepted = await verifyGatewayProof(env, body);
assert.equal(accepted.verified, true);
assert.equal(accepted.identity.tenantId, tenantId);
assert.equal(accepted.identity.userId, identity.userId);
assert.equal(accepted.identity.role, identity.role);
assert.equal(consumed.size, 1);

const replay = await verifyGatewayProof(env, body);
assert.equal(replay.verified, false);
assert.equal(replay.code, "REPLAY_DETECTED");
assert.equal(consumed.size, 1, "replay must not create another nonce");

const retryProof = await signGatewayProof(
  { DANG_GATEWAY_HMAC_KEY: secret },
  identity,
  tenantId,
  requestId,
  requestHash,
);
const retryWithFreshJti = await verifyGatewayProof(env, {
  ...body,
  gatewayProof: retryProof,
});
assert.equal(retryWithFreshJti.verified, false);
assert.equal(retryWithFreshJti.code, "REPLAY_DETECTED");
assert.equal(consumed.size, 1, "a fresh JTI must not bypass a consumed idempotency key");

const expired = await verifyGatewayProof(env, {
  ...body,
  gatewayProof: { ...proof, issuedAt: Math.floor(Date.now() / 1000) - 300, expiresAt: Math.floor(Date.now() / 1000) - 180 },
});
assert.equal(expired.verified, false);
assert.equal(expired.code, "PROOF_CLAIMS_INVALID");


const classStart = source.indexOf("export class GatewayReplayGuard");
const classEnd = source.indexOf("async function verifyGatewayProof", classStart);
assert.ok(classStart >= 0 && classEnd > classStart, "Durable Object class not found");
const classSource = source.slice(classStart, classEnd).replace("export class GatewayReplayGuard", "class GatewayReplayGuard");
const doContext = {
  DurableObject: class {
    constructor(ctx, env) { this.ctx = ctx; this.env = env; }
  },
  Request,
  Response,
  json: (value, status = 200) => new Response(JSON.stringify(value), { status }),
};
vm.runInNewContext(
  helperSource + classSource + "\nglobalThis.__ReplayGuard = GatewayReplayGuard;",
  doContext,
);
const ReplayGuard = doContext.__ReplayGuard;
const replayRows = new Map();
const replayJtis = new Set();
let lastChanges = 0;
let alarmAt = null;
const storage = {
  sql: {
    exec(query, ...values) {
      if (query.startsWith("CREATE TABLE IF NOT EXISTS replay_proofs")) return { one: () => ({}) };
      if (query.startsWith("DELETE FROM replay_proofs WHERE expires_at <=")) {
        const [now] = values;
        let removed = 0;
        for (const [key, row] of replayRows) {
          if (row.expiresAt <= now) { replayRows.delete(key); replayJtis.delete(row.jti); removed += 1; }
        }
        lastChanges = removed;
        return { one: () => ({}) };
      }
      if (query.startsWith("INSERT OR IGNORE INTO replay_proofs")) {
        const [idempotencyKey, jti, expiresAt] = values;
        if (replayRows.has(idempotencyKey) || replayJtis.has(jti)) lastChanges = 0;
        else { replayRows.set(idempotencyKey, { jti, expiresAt }); replayJtis.add(jti); lastChanges = 1; }
        return { one: () => ({}) };
      }
      if (query.startsWith("SELECT changes()")) return { one: () => ({ changed: lastChanges }) };
      if (query.startsWith("SELECT MIN(expires_at)")) {
        const expiries = [...replayRows.values()].map(row => row.expiresAt);
        return { one: () => ({ expires_at: expiries.length ? Math.min(...expiries) : null }) };
      }
      if (query.startsWith("DELETE FROM replay_proofs WHERE expires_at <=")) {
        const [now] = values;
        for (const [key, row] of replayRows) {
          if (row.expiresAt <= now) { replayRows.delete(key); replayJtis.delete(row.jti); }
        }
        return { one: () => ({}) };
      }
      if (query.startsWith("DELETE FROM replay_proofs")) {
        replayRows.clear(); replayJtis.clear();
        return { one: () => ({}) };
      }
      throw new Error("Unexpected Durable Object SQL: " + query);
    },
  },
  transactionSync: (callback) => callback(),
  setAlarm: async (timestamp) => { alarmAt = timestamp; },
};
const guard = new ReplayGuard({ storage }, {});
const doJti = "33333333-3333-4333-8333-333333333333";
const doExpiry = Math.floor(Date.now() / 1000) + 120;
const doIdempotencyKey = "dang-test-idempotency-0001";
const consume = async (jti, idempotencyKey) => guard.fetch(new Request("https://replay.internal/consume", {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ jti, idempotencyKey, expiresAt: doExpiry }),
}));
const firstConsume = await consume(doJti, doIdempotencyKey);
assert.equal(firstConsume.status, 200);
assert.equal((await firstConsume.json()).accepted, true);
assert.equal(alarmAt, doExpiry * 1000 + 60000);
const duplicateJti = await consume(doJti, "dang-test-idempotency-0002");
assert.equal(duplicateJti.status, 409, "a JTI cannot be reused under another idempotency key");
const duplicateIdempotency = await consume("44444444-4444-4444-8444-444444444444", doIdempotencyKey);
assert.equal(duplicateIdempotency.status, 409, "a new JTI cannot reuse an existing idempotency key");
// Expired rows are removed without deleting a newer, still-valid request.
const secondJti = "55555555-5555-4555-8555-555555555555";
const laterExpiry = doExpiry + 90;
const later = await guard.fetch(new Request("https://replay.internal/consume", {
  method: "POST",
  headers: { "content-type": "application/json" },
  body: JSON.stringify({ jti: secondJti, idempotencyKey: "dang-test-idempotency-0003", expiresAt: laterExpiry }),
}));
assert.equal(later.status, 200);
replayRows.set(doIdempotencyKey, { jti: doJti, expiresAt: Math.floor(Date.now() / 1000) - 1 });
await guard.alarm();
assert.equal(replayRows.size, 1, "alarm cleanup must retain unexpired proofs");
assert.equal(replayJtis.has(secondJti), true);

console.log("HMAC + replay runtime checks passed: request binding, invalid signature, expiry, one-time JTI, and Durable Object insert-once behavior.");
