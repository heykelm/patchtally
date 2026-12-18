# PatchTally Log Adapters (Synthetic Examples)

All files in this directory are **synthetic fixtures** demonstrating the API usage formats supported by `patchtally convert`.

## Supported Formats

- `openai`: OpenAI Chat Completions (`prompt_tokens`, `completion_tokens`, `prompt_tokens_details.cached_tokens`) and Responses API (`input_tokens`, `output_tokens`, `input_tokens_details.cached_tokens`). Subtracting `cached_tokens` from total input prevents double-counting.
- `anthropic`: Anthropic Messages API (`usage.input_tokens`, `cache_creation_input_tokens`, `cache_read_input_tokens`, `output_tokens`).
- `gemini`: Google Gemini `GenerateContentResponse` (`usageMetadata.promptTokenCount`, `cachedContentTokenCount`, `candidatesTokenCount`, `thoughtsTokenCount`). Subtracting `cachedContentTokenCount` from `promptTokenCount` prevents double-counting.
- `generic`: Normalized JSON/JSONL records with `usage` or flat `input_tokens` / `cached_input_tokens` / `output_tokens`.

## Limitations

- These adapters parse **API usage JSON/JSONL payloads**, not unverified native CLI session logs (`~/.codex`, `~/.claude`, etc.).
- PatchTally never invents pricing tables, verdicts (`status` stays `null`), or missing `task_id` / `run_id` / `attempt_id` metadata.
- Prompts, completions, and API keys are never stored in `LedgerEvent`.

## Try each provider

```bash
for provider in openai anthropic gemini generic; do
  patchtally convert "$provider" "examples/adapters/$provider.jsonl" --task-id demo --run-id "demo__$provider" --attempt-id a1 --strict --output "$provider-events.jsonl"
done
```

Explicit fields in records take precedence over CLI defaults. See the [adapter guide](../../docs/adapters.md) for metadata requirements and limitations.
