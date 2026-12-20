# Connect an agent

Use the absolute path to the installed executable. Find it with `command -v patchtally` after activating the virtual environment.

## OpenCode

Merge this entry into your client configuration and check the connection with `opencode mcp list`.

```json
{
  "mcp": {
    "patchtally": {
      "type": "local",
      "command": ["/absolute/path/to/.venv/bin/patchtally", "mcp"],
      "enabled": true
    }
  }
}
```

## Clients using mcpServers

```json
{
  "mcpServers": {
    "patchtally": {
      "command": "/absolute/path/to/.venv/bin/patchtally",
      "args": ["mcp"]
    }
  }
}
```

## Tools

Call `patchtally_scan` with `{"path":"/path/to/repo"}` for stack and recommendation counts.
Use `patchtally_verify` with the same arguments and optional boolean `claimed_done` for scope
and pending check IDs. Both tools are read-only: neither runs repository checks nor writes
ledger events. Verification lists matching policy checks (or scanner suggestions without
a policy) as pending, never passed. A clean preview is PARTIAL, not VERIFIED.
Run `patchtally verify` locally only after reviewing the commands.

Both accept an optional Git `base_ref`. Clients expecting detailed fields such as `scope_violations` or `changed` must now pass `"full": true`. This can disclose sensitive filenames. See [privacy](privacy.md).
