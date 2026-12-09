# LLM token economics

## Why it matters

Every number in the ledger is a token count times a price. To read the dashboard, or to guess why one session cost
10 times another, I need to know what the four token types are, why caching changes the bill so much, and how a
conversation's cost grows as it gets longer.

## The ideas

### A model is stateless, so every call resends the conversation

The model remembers nothing between calls. Each time Claude Code asks it for the next step, it sends the whole
conversation so far: the system prompt, CLAUDE.md, tool definitions, every earlier message and every tool result.
The model reads all of that (the prompt) and writes a short reply (the output).

One session is therefore many API calls, each with a prompt a little longer than the one before:

```text
call 1:  [system + rules + tools][prompt 1]                                  -> reply 1
call 2:  [system + rules + tools][prompt 1][reply 1][tool result 1]          -> reply 2
call 3:  [system + rules + tools][prompt 1][reply 1][tool result 1][reply 2][tool result 2] -> reply 3
```

If each step adds 5,000 tokens, call 20 sends about 100,000 prompt tokens, and the 20 calls together send about
1,050,000 (5,000 times 1 + 2 + ... + 20). Total prompt tokens grow with the square of the number of steps. That is
the single most important fact for reading this ledger.

### The four token types

Every API response reports four counts. The ledger keeps all four.

| Type | What it is | Price relative to input |
|---|---|---|
| `input_tokens` | Prompt tokens not found in the cache and not written to it | 1x |
| `cache_read_input_tokens` | Prompt tokens served from the prompt cache | 0.1x on most models (0.05x on Opus 5.5 and Sonnet 5.5, 0.025x on Fable and Mythos 5.1 and 5.2) |
| `cache_creation_input_tokens` | Prompt tokens written into the cache for later calls | 1.25x for a 5-minute cache, 2x for a 1-hour cache |
| `output_tokens` | Tokens the model wrote, including thinking | 5x on every model in the price table |

The prompt is the sum of the first three. Output is separate.

### Prompt caching

The start of call 3 is identical to all of call 2. Prompt caching lets the API keep that prefix ready, so the next
call pays the cheap cache read rate for it instead of the full input rate. Claude Code marks cache points for you.

Two facts follow:

- **A cache entry expires.** The default lives 5 minutes after its last use; a 1-hour cache costs more to write. If I
  step away for 10 minutes and come back, the next call finds nothing in the cache and writes the whole conversation
  again at 1.25x instead of reading it at 0.1x. That one call costs 12.5 times more for its prompt.
- **A change near the start breaks the cache for everything after it.** The cache matches a prefix. Editing CLAUDE.md
  or switching model in the middle of a session means the next call rewrites the whole prompt.

The cache hit ratio on the dashboard is `cache_read / (input + cache_read + cache_write)`. In a healthy long session
it is above 90%.

### Pricing one call

From [`prices.yaml`](../../src/app/config/ledger/prices.yaml) (USD per million tokens, checked December 2026), Opus
5.5 is 4.00 input, 20.00 output, 0.20 cache read, 5.00 cache write (5 minutes).

A typical mid-session call: 3 input, 50,000 cache read, 2,000 cache write, 800 output.

```text
input        3      x  4.00 / 1M = $0.000012
cache read   50,000 x  0.20 / 1M = $0.010000
cache write  2,000  x  5.00 / 1M = $0.010000
output       800    x 20.00 / 1M = $0.016000
                                   ---------
                                   $0.036012
```

The same call with an expired cache (52,003 tokens written at 5.00, 800 out) costs about $0.276, almost 8 times more.
With no caching at all (52,003 at 4.00) it is about $0.224.

Three things change the rate:

- **Fast mode** multiplies the cost (2x for Opus 5.5, Opus 5 and Fable 5.2 in the table). Transcripts mark it as
  `usage.speed == "fast"`.
- **Long context**: some models charge a higher rate for every token once the prompt passes a threshold (200,000 for
  every model id starting `claude-sonnet-4` except 4.6, 100,000 for Haiku 5.5 in the table).
- **The model**: Haiku 4.5 is 1.00 input and 5.00 output, a quarter of Opus 5.5. A subagent that only searches files
  does not need Opus.

### Why the same task can cost 10 times more

Put the ideas together and the usual causes of an expensive session are:

1. **Long sessions.** Cost grows with the square of the step count. Two sessions of 20 steps send about half the prompt
   tokens of one session of 40.
2. **Large tool results.** A 50 KB test log stays in the conversation and is paid again, at the cache read rate, on
   every later call.
3. **Cache misses.** Pauses over 5 minutes, or changes at the start of the prompt.
4. **Loops.** Five tries at the same failing command add five rounds of tool output that every later call carries.
5. **The wrong model.** Opus for work Haiku could do.

Milestone 3's waste rules look for exactly these.

### API-equivalent cost versus what I pay

On a Max subscription I pay a flat fee. The ledger still prices every call at API list price, which is also what
Claude Code's own `cost_usd` telemetry reports. That is the right unit for comparing sessions and testing rules, and
it is what a company on API billing would pay.

## How it is built here

- [`prices.yaml`](../../src/app/config/ledger/prices.yaml): one row per model id prefix, five rates, optional
  `fast_multiplier` and `long_context`.
- [`prices.py`](../../src/app/lib/ledger/prices.py): `price_key` picks the longest prefix the model id starts with, so
  `claude-opus-4-5-20251101` uses `claude-opus-4-5` and not `claude-opus-4`. `cost_of` applies the five rates, the long
  context switch and the fast multiplier.
- A model with no matching key gets `cost_usd = NULL` and is reported as unpriced, never guessed. The backfill prints
  how many calls that hit.
- Older transcripts have one cache write count with no 5-minute or 1-hour split. Those writes are priced as 5-minute,
  the default.

## Try it

After the backfill in [the big picture](00-big-picture.md#try-it):

```sql
-- The fixture's fast-mode call: 1,000 input and 1,000 output on Opus 5.5, doubled.
SELECT model, speed, input_tokens, output_tokens, cost_usd FROM transcript_messages WHERE speed = 'fast';

-- Cache hit ratio per session, the same formula as the dashboard.
SELECT session_id, round(100.0 * cache_read_tokens
       / nullif(input_tokens + cache_read_tokens + cache_write_tokens, 0), 1) AS cache_hit_pct
FROM sessions;
```

Check the first by hand: (1,000 x 4.00 + 1,000 x 20.00) / 1,000,000 x 2 = $0.048.

## Gotchas

- **Output looks small but is expensive.** 800 output tokens cost as much as 4,000 input tokens.
- **"Tokens" on its own means little.** A session with 2 million cache read tokens can be cheaper than one with 100,000
  input tokens. Always split by type, or look at cost.
- **Prices change.** Check the [pricing page](https://platform.claude.com/docs/en/about-claude/pricing) when a new model
  appears in the unpriced count, and add it to `prices.yaml`.

## Check yourself

1. Call 40 of a session sends 200,000 prompt tokens and 95% are cache reads. Which type dominates its cost on Opus 5.5?
   <details><summary>Answer</summary>190,000 cache read x 0.20 = $0.038. 10,000 other prompt tokens, likely cache
   writes at 5.00 = $0.050. The cache writes win, even though they are only 5% of the tokens. Output depends on its
   size: 1,000 tokens add $0.020.</details>
2. Why does a 15-minute coffee break make the next call expensive?
   <details><summary>Answer</summary>The 5-minute cache expired, so the whole prompt is written again at 1.25x input
   instead of read at 0.05x to 0.1x.</details>
3. Why is it cheaper to start a fresh session for a new task than to continue a long one?
   <details><summary>Answer</summary>Every call resends the whole conversation, so every later call in the long session
   pays for the old, now irrelevant, context again.</details>
4. A model id `claude-sonnet-4-5-20250929` arrives. Which price row does it use?
   <details><summary>Answer</summary>`claude-sonnet-4`, the longest key it starts with, including its 200,000 token
   long-context rates.</details>

## Read more

- [Prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching) in the Anthropic docs.
- [Pricing](https://platform.claude.com/docs/en/about-claude/pricing).
- [`tests/ledger/test_prices.py`](../../tests/ledger/test_prices.py) for worked cases of prefix matching, long context
  and fast mode.
