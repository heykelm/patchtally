# Log Adapters


## Supported Providers

- **`openai`**: Chat Completions (`prompt_tokens`, `completion_tokens`, `prompt_tokens_details.cached_tokens`) and Responses API (`input_tokens`, `output_tokens`, `input_tokens_details.cached_tokens`). Cached tokens are subtracted from total input tokens so `input_tokens + cached_input_tokens` never double-counts.
- **`anthropic`**: Messages API (`usage.input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`).
- **`gemini`**: `GenerateContentResponse` (`usageMetadata.promptTokenCount`, `cachedContentTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`). Cached tokens are subtracted from `promptTokenCount`.
- **`generic`**: Normalized JSON/JSONL records with `usage` or flat token fields.

## Rules & Privacy

- Reads JSON or JSONL locally; never reads `~/.codex`, `~/.claude`, or other private home directories automatically.
- Never invents pricing tables, API invoices from subscriptions, verdicts (`status` stays `null`), or `task_id` / `run_id` / `attempt_id`.
- Drops prompts, completions, and API keys; never writes secrets into `LedgerEvent`.
- Refuses to overwrite the input file (`--output` must differ from `source`).

## Convert and import

From the repository root, choose a fresh destination for each conversion.

```bash
patchtally convert openai examples/adapters/openai.jsonl --task-id dates --run-id dates__demo --attempt-id a1 --strict --output usage.jsonl
patchtally import usage.jsonl --strict --ledger demo-ledger.jsonl
```

Accepts a single JSON object, an array of objects or JSON Lines. Each record needs a model, timestamp, task, run and attempt identifiers. Supply missing identifiers or the model with CLI options. Add a `timestamp` to exports lacking a creation time, including raw Messages responses. Specify costs as decimal strings with an explicit `cost_source` of `actual` or `estimated`. Omit the amount for unknown costs. Currency defaults to USD. Without provider IDs the fallback ID includes the line number, so preserve order across reimports.

Usage records alone have no verification verdict. Join a separate verification event with matching task, run and attempt IDs and a unique event ID before interpreting success rates. Until then reports flag unclassified attempts. Only put safe values in metadata fields such as IDs, model and agent, which are copied to the ledger. Conversion replaces the destination file. Strict mode leaves it untouched on invalid records.

## Field references

- [OpenAI prompt caching](https://platform.openai.com/docs/guides/prompt-caching)
- [Anthropic prompt caching](https://platform.claude.com/docs/en/build-with-claude/prompt-caching). Cache writes count toward uncached input and cache reads toward cached input.
- [Google generation usage metadata](https://ai.google.dev/api/generate-content). Tool prompts count toward input and thought tokens toward output.
