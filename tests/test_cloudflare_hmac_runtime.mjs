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
  proof,
};

const consumed = new Set();
const env = {
  DANG_GATEWAY_HMAC_KEY: secret,
  DANG_SUPABASE_URL: "https://example.supabase.co",
  DANG_REPLAY: {
    idFromName: (name) => name,
    get: (jti) => ({
      fetch: async (_url, init) => {
        const payload = JSON.parse(init.body);
        if (consumed.has(payload.jti)) {
          return { ok: false, json: async () => ({ accepted: false }) };
        }
        consumed.add(payload.jti);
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
  proof: { ...proof, signature: (proof.signature[0] === "0" ? "1" : "0") + proof.signature.slice(1) },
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

const expired = await verifyGatewayProof(env, {
  ...body,
  proof: { ...proof, issuedAt: Math.floor(Date.now() / 1000) - 300, expiresAt: Math.floor(Date.now() / 1000) - 180 },
});
assert.equal(expired.verified, false);
assert.equal(expired.code, "PROOF_CLAIMS_INVALID");

console.log("HMAC runtime checks passed: payload binding, invalid signature, expiry, and one-time JTI.");
