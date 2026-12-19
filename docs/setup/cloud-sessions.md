# Cloud session usage

Cloud sessions (claude.ai/code and project threads) keep no transcript on my PC. Two sources cover them:

- **From now on:** live OTel to the Cloudflare receiver (`cloud/`), pulled with `uv run ledger pull-cloud` and loaded
  with `uv run ledger load-otel`.
- **History:** each cloud session's own totals. A cloud thread stores them in the receiver's D1 table
  `cloud_sessions`; `uv run ledger pull-cloud` writes them to `data/raw/cloud/` and `uv run ledger load-cloud` loads them.

## Collecting the totals

Only a cloud session can read other sessions, so a project thread collects them:

1. Find the session ids: `session_` followed by 24 letters and digits, in PR bodies and comments, commit messages and
   `%LOCALAPPDATA%\Claude-Data`. Add every `parent_session_id` the records name, which are the project chats.
2. For each id, call the `get_session` tool and write one JSON line:

   ```json
   {"id": "session_...", "title": "...", "created_at": "...", "updated_at": "...", "origin": "...",
    "environment_kind": "ccs", "parent_session_id": null, "repos": ["owner/name"],
    "usage": {"input_tokens": 0, "output_tokens": 0, "cache_read_tokens": 0, "cache_write_tokens": 0, "cost_usd": 0.0}}
   ```

   `usage` is `external_metadata.usage`, or `null` when the session has none. A session that cannot be read gets
   `"environment_kind": "error"`.
3. Store each line in D1 through the Cloudflare API (cloud sessions reach it with the environment's network secret):
   `INSERT OR REPLACE INTO cloud_sessions (id, record, collected_at) VALUES (?, ?, ?)`, at most 30 rows a statement.
4. On the PC, run `uv run ledger pull-cloud` and then `uv run ledger load-cloud`. A later file replaces an earlier
   line for the same session, and a JSONL file dropped into `data/raw/cloud/` by hand loads the same way.
