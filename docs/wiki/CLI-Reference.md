# CLI Reference

`trackie --help` lists the commands. `trackie <command> --help` shows a command's options.

## Commands

Generated from the code: don't edit, run `uv run scripts/gen-wiki.py`.

<!-- generated:start cli -->
### `trackie config`

Print the effective configuration and where each value came from. Secrets are masked.

| Option | Environment variable | Description |
|---|---|---|
| `--config`, `-c` | `TRACKIE_CONFIG` | Config file (default /etc/trackie/config.yaml; missing is fine). |

### `trackie health`

Exit 0 if the running server answers its health endpoint with 2xx, 1 if not.

The image's HEALTHCHECK runs it (template-python decision 0010). It reads the config as
serve does and asks http://<listen.host>:<listen.port>, or 127.0.0.1 when listen.host is
0.0.0.0 or ::. One line on stderr says why it failed; nothing is printed on success.

| Option | Environment variable | Description |
|---|---|---|
| `--config`, `-c` | `TRACKIE_CONFIG` | Config file (default /etc/trackie/config.yaml; missing is fine). |
| `--ready` |  | Ask /readyz (readiness) instead of /health (liveness). |
| `--timeout` |  | Seconds to wait for the answer. |

### `trackie serve`

Run the HTTP server.

| Option | Environment variable | Description |
|---|---|---|
| `--config`, `-c` | `TRACKIE_CONFIG` | Config file (default /etc/trackie/config.yaml; missing is fine). |

### `trackie version`

Print the version.
<!-- generated:end cli -->

## Exit codes

| Code | Meaning |
|---|---|
| 0 | Success |
| 1 | Failure while running |
| 2 | Bad usage or invalid configuration |

A tracker failing is not an exit code: `serve` keeps running and reports it in `/health`.

### Examples

```sh
trackie serve                                   # what the image runs: uvicorn on listen.host:listen.port
trackie serve -c ./config.yaml                  # with a config file (or TRACKIE_CONFIG)
trackie config                                  # every setting, its value and its source; secrets masked
TRACKIE_IPT_ENABLED=false trackie config        # check a change before restarting
docker exec trackie trackie config              # inside the running container
trackie version
```

`trackie config` prints one line per setting, `key = value  (source)`, where the source is `default`, `file`, or the variable that set it (`TRACKIE_IPT_COOKIE_FILE`).
