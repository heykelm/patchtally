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

Ask your agent to call `patchtally_scan` with `{"path":"/path/to/repo"}`. It returns stack names, file counts and recommendation counts by severity. Use `patchtally_verify` with the same arguments to check scope against `.patchtally.yml` or built-in defaults. It accepts `claimed_done` as a boolean. Neither tool runs tests or writes ledger events.

Both accept an optional Git `base_ref`. Clients expecting detailed fields such as `scope_violations` or `changed` must now pass `"full": true`. This can disclose sensitive filenames. See [privacy](privacy.md).
