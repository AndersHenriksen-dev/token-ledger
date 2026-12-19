// OTLP/HTTP JSON receiver for Claude Code cloud sessions. Each export is stored as one row, unchanged
// apart from being re-serialised to a single line, so `ledger pull-cloud` can write it in the same
// JSON-lines shape the local Collector writes. Prompts and tool content are never sent, because the
// cloud environment sets no OTEL_LOG_* flags. Identity keys such as user.email are stored as sent and
// dropped by the loader on read, like every other redacted key.
const SIGNALS = { "/v1/metrics": "metrics", "/v1/logs": "logs", "/v1/traces": "traces" };
const PULL_LIMIT = 500;
// Claude Code's exports are a few kB; anything near this is not one of them.
const MAX_BODY_BYTES = 1_000_000;

async function digest(text) {
  return crypto.subtle.digest("SHA-256", new TextEncoder().encode(text));
}

async function authorised(request, token) {
  if (!token) return false;
  const [given, expected] = await Promise.all([
    digest(request.headers.get("authorization") || ""),
    digest(`Bearer ${token}`),
  ]);
  return crypto.subtle.timingSafeEqual(given, expected);
}

// Counts bytes after decompression too, so a small gzip body cannot expand past the limit.
async function readBody(request) {
  const gzip = (request.headers.get("content-encoding") || "").includes("gzip");
  const stream = gzip ? request.body.pipeThrough(new DecompressionStream("gzip")) : request.body;
  const reader = stream.getReader();
  const chunks = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > MAX_BODY_BYTES) return null;
    chunks.push(value);
  }
  const bytes = new Uint8Array(size);
  let offset = 0;
  for (const chunk of chunks) {
    bytes.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return JSON.parse(new TextDecoder().decode(bytes));
}

async function ingest(request, env, signal) {
  if (!(await authorised(request, env.INGEST_TOKEN))) return new Response("unauthorised", { status: 401 });
  if (!(request.headers.get("content-type") || "").includes("json")) {
    return new Response("send OTLP as http/json", { status: 415 });
  }
  if (Number(request.headers.get("content-length") || 0) > MAX_BODY_BYTES) {
    return new Response("too large", { status: 413 });
  }
  const parsed = await readBody(request);
  if (parsed === null) return new Response("too large", { status: 413 });
  const body = JSON.stringify(parsed);
  await env.DB.prepare("INSERT INTO batches (signal, received_at, body) VALUES (?, ?, ?)")
    .bind(signal, new Date().toISOString(), body)
    .run();
  return Response.json({});
}

async function pull(request, env, url) {
  if (!(await authorised(request, env.PULL_TOKEN))) return new Response("unauthorised", { status: 401 });
  const after = Number(url.searchParams.get("after") || 0);
  if (!Number.isInteger(after) || after < 0) return new Response("after must be a batch id", { status: 400 });
  const { results } = await env.DB.prepare("SELECT id, signal, body FROM batches WHERE id > ? ORDER BY id LIMIT ?")
    .bind(after, PULL_LIMIT)
    .all();
  return Response.json({ batches: results });
}

// Cloud session totals, written by the collector straight into D1. All rows at once: there are a few hundred.
async function sessions(request, env) {
  if (!(await authorised(request, env.PULL_TOKEN))) return new Response("unauthorised", { status: 401 });
  const { results } = await env.DB.prepare("SELECT record FROM cloud_sessions ORDER BY id").all();
  return Response.json({ records: results.map((row) => row.record) });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "POST" && SIGNALS[url.pathname]) return ingest(request, env, SIGNALS[url.pathname]);
    if (request.method === "GET" && url.pathname === "/pull") return pull(request, env, url);
    if (request.method === "GET" && url.pathname === "/sessions") return sessions(request, env);
    return new Response("not found", { status: 404 });
  },
};
