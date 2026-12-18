// OTLP/HTTP JSON receiver for Claude Code cloud sessions. Each export is stored as one row, unchanged
// apart from being re-serialised to a single line, so `ledger pull-cloud` can write it in the same
// JSON-lines shape the local Collector writes. Content is never sent: the cloud environment sets no
// OTEL_LOG_* flags, and the loader drops the redacted keys again on read.
const SIGNALS = { "/v1/metrics": "metrics", "/v1/logs": "logs", "/v1/traces": "traces" };
const PULL_LIMIT = 500;

function authorised(request, token) {
  return Boolean(token) && request.headers.get("authorization") === `Bearer ${token}`;
}

async function readBody(request) {
  const gzip = (request.headers.get("content-encoding") || "").includes("gzip");
  const stream = gzip ? request.body.pipeThrough(new DecompressionStream("gzip")) : request.body;
  return JSON.parse(await new Response(stream).text());
}

async function ingest(request, env, signal) {
  if (!authorised(request, env.INGEST_TOKEN)) return new Response("unauthorised", { status: 401 });
  if (!(request.headers.get("content-type") || "").includes("json")) {
    return new Response("send OTLP as http/json", { status: 415 });
  }
  const body = JSON.stringify(await readBody(request));
  await env.DB.prepare("INSERT INTO batches (signal, received_at, body) VALUES (?, ?, ?)")
    .bind(signal, new Date().toISOString(), body)
    .run();
  return Response.json({});
}

async function pull(request, env, url) {
  if (!authorised(request, env.PULL_TOKEN)) return new Response("unauthorised", { status: 401 });
  const after = Number(url.searchParams.get("after") || 0);
  const { results } = await env.DB.prepare("SELECT id, signal, body FROM batches WHERE id > ? ORDER BY id LIMIT ?")
    .bind(after, PULL_LIMIT)
    .all();
  return Response.json({ batches: results });
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    if (request.method === "POST" && SIGNALS[url.pathname]) return ingest(request, env, SIGNALS[url.pathname]);
    if (request.method === "GET" && url.pathname === "/pull") return pull(request, env, url);
    return new Response("not found", { status: 404 });
  },
};
