CREATE TABLE IF NOT EXISTS batches (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  signal TEXT NOT NULL,
  received_at TEXT NOT NULL,
  body TEXT NOT NULL
);

-- Whole-session totals of cloud sessions, written by the collector (docs/setup/cloud-sessions.md)
-- through the Cloudflare API and read by `ledger pull-cloud`. One row per session, replaced on a new collection.
CREATE TABLE IF NOT EXISTS cloud_sessions (
  id TEXT PRIMARY KEY,
  record TEXT NOT NULL,
  collected_at TEXT NOT NULL
);
