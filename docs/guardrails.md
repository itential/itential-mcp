# Guardrails

This page is an overview of what limits what an AI agent can do through the
Itential MCP server and what protects the connection. It links to the detailed
documentation for each control rather than repeating it. It is not a security
reference; to report a vulnerability, see [SECURITY.md](../SECURITY.md).

## Overview

The controls are layered, and most of them are opt-in. Some protections depend
on the operator's configuration or on the MCP client, and are listed as such
below.

Keep this model in mind when reading the rest of the page:

- An AI agent decides which tools to call. The server does not judge intent.
- The server is configured by an operator, who decides which tools are exposed
  and which protections are turned on.
- The server connects to Itential Platform with one configured credential (a
  user account or an OAuth client). Every tool call reaches the Platform as
  that single service identity.

## Tool safety classification

Every built-in tool is decorated with `@annotate(...)`, which attaches MCP tool
annotations (`readOnlyHint`, `destructiveHint`, `idempotentHint`,
`openWorldHint`). These are advisory hints to MCP clients, for example so a
client can ask for approval before running a destructive tool. They are
separate from [tags](tags.md), and the server does not enforce them.

CI checks that every built-in tool carries an annotation, that no tool is
marked both read-only and destructive, and that a fixed set of tools stays
marked destructive. At the time of writing, 79 built-in tools are annotated:
17 are marked destructive (they start or stop workflows, run commands or
services, change adapters or applications, apply or import configuration, or
delete inventory) and 45 are marked read-only.

This page does not list tools individually. See [Tools Reference](tools.md) for
the tool catalog and check your client for the annotations it shows per tool.
Custom tools are not covered by these checks.

## Operator confirmation

Confirmation (MCP elicitation) asks the human operator to approve a sensitive
call before it runs. It is **off by default**. Enable it with
`enable_elicitation` in the `[server]` section of the configuration file or with
`ITENTIAL_MCP_SERVER_ENABLE_ELICITATION=true`. It cannot be set on the command
line.

When enabled, the following tools ask for confirmation:

- `restart_adapter` and `stop_adapter`
- `restart_application` and `stop_application`
- `delete_inventory`
- `export_gateway_configuration`, only when the exported document contains
  secrets or user credentials

Behavior:

| Situation | Result |
|-----------|--------|
| `enable_elicitation` is off | No prompt; the tool runs |
| On, and the operator accepts | The tool runs |
| On, and the operator declines or cancels, or the answer is missing or malformed | The call is refused (`AuthorizationException`) |
| On, and the client does not support elicitation | The call is refused; the server does not skip the check |

This applies to both the 2026-07-28 and the earlier protocol eras. Other
destructive tools, such as `start_workflow`, `run_command` or
`apply_device_configuration`, are not gated by this setting.

Confirmation only works if the client actually shows the prompt to a person.
Some hosts, such as Claude Desktop, do not advertise elicitation. On
2026-07-28 clients, the retry after a prompt relies on FastMCP's sealed request
state, which uses a per-process key by default. Running multiple server
replicas is not supported for confirmation because that key is not
configurable. See
[Gateway Export Refused: Client Does Not Support Elicitation](troubleshooting.md#gateway-export-refused-client-does-not-support-elicitation).

## Preview by default

`complete_manual_task` has a `confirm` parameter that defaults to `False`. A
call without `confirm=True` returns a preview of the task and changes nothing.
The tool description instructs the agent to show the preview to the human and
call again with `confirm=True` only after the human approves. This is an
instruction to the agent, not a server-enforced approval.

When a task is completed, the Platform records the completion against the
account or OAuth client the MCP server uses, not against the person who asked.
The server does not perform per-user authorization.

## Restricting the tool surface

All built-in tools are enabled by default, except those tagged `experimental`
or `beta`, which are excluded by default. Use `include_tags` and `exclude_tags`
to expose only what an agent needs. Each tool can be selected by its own name
or by its group name.

- [Tags](tags.md): tags, groups, and the include and exclude options
- [Tools Reference](tools.md): the tools in each group
- [Bindings](bindings.md): how bindings expose Platform assets as tools
- [Custom Tools](custom-tools.md): tools loaded with `--tools-path`

## Authentication

Authentication of MCP clients is configured with `auth_type`. The default is
`none`.

| `auth_type` | Status |
|-------------|--------|
| `none` | Default; no client authentication |
| `jwt` | Supported; see [JWT Authentication](jwt-authentication.md) |
| `oauth_proxy` | Supported; see [OAuth Authentication](oauth-authentication.md) |
| `oauth` | Not supported; the server fails at startup. Use `oauth_proxy` |

The OAuth providers require the `http` transport. The `stdio` transport is a
local process started by the client.

## Transport security

- **Host and Origin validation.** The HTTP transport validates `Host` and
  `Origin` headers. `host_origin_protection` is `auto` by default, which
  validates only connections that arrive on a loopback address unless
  `allowed_hosts` or `allowed_origins` is set. The server logs a warning when
  bound to a non-loopback host without allowlists. See
  [Deployment](deployment.md#host-and-origin-validation).
- **TLS to the Platform.** On by default, with certificate verification on. The
  options `disable_tls` and `disable_verify` turn these off; the server logs a
  warning when either is set. Use them for development only.
- **TLS for the MCP server.** The HTTP transport serves TLS when
  `certificate_file` and `private_key_file` are set. Otherwise it serves plain
  HTTP. See [TLS Configuration](tls.md).
- **TLS version.** This project sets no minimum TLS version and does not change
  it. The floor comes from the `ssl` defaults of the Python interpreter that
  runs the server (Python 3.11 and later default to TLS 1.2 as the minimum).

## Error and data handling

- Tool failures are returned to the client as MCP tool errors (`isError`
  results), not as protocol errors.
- Server log messages written through the project logger are scanned for
  patterns such as API keys, bearer tokens, JWTs, passwords, secrets,
  credentials embedded in URLs, database connection strings and private keys,
  and matches are redacted. This is on by default and is pattern based, so it
  can miss data that does not match a known pattern.
- Telemetry is off by default. When tracing is enabled, failed calls export
  exception text unless `redact_exceptions` (`ITENTIAL_MCP_TELEMETRY_REDACT_EXCEPTIONS`)
  is set. See [Observability](observability.md#redacting-exception-text).
- The server does not send logging notifications to clients; diagnostics go to
  the server log.

## Defaults at a glance

| Guardrail | Default | How to change | Scope |
|-----------|---------|---------------|-------|
| Operator confirmation | Off | `enable_elicitation` (env or config file) | Six tools listed above |
| Tool exposure | All tools, except `experimental` and `beta` | `include_tags`, `exclude_tags` | Server-wide |
| Client authentication | `none` | `auth_type` | MCP clients (OAuth requires HTTP) |
| Host/Origin validation | `auto` | `host_origin_protection`, `allowed_hosts`, `allowed_origins` | HTTP transport |
| TLS to Platform | On | `disable_tls` | Platform connection |
| Platform certificate verification | On | `disable_verify` | Platform connection |
| TLS for the MCP server | Off (plain HTTP) | `certificate_file`, `private_key_file` | HTTP transport |
| Platform request timeout | 30 seconds | `timeout` in `[platform]` | Platform requests |
| Log redaction | On | Not exposed as a setting | Server log messages |
| Telemetry | Off | `[telemetry]` section | Trace export |
| Telemetry exception redaction | Off | `redact_exceptions` | Trace export |

See [mcp.conf.example](mcp.conf.example) for every option.

## Recommendations

These are suggestions, not behavior the server enforces.

- Use a least-privilege Platform account for the server, and change the default
  Platform credentials. Everything the agent does runs as that account.
- Expose only the tools you need with `include_tags` or `exclude_tags`.
- Enable `enable_elicitation` if your client shows confirmation prompts.
- For HTTP deployments, use a certificate and key, or a TLS-terminating reverse
  proxy, and enable client authentication.
- Set `allowed_hosts` and `allowed_origins` when binding to a non-loopback
  address.
- Keep Platform TLS and certificate verification on outside development.

## Known limitations

- There is no per-user authorization. All calls use the service identity.
- Confirmation is opt-in, covers only the tools listed above, and depends on
  the client showing the prompt.
- Annotations are advisory hints and are not enforced by the server.
- The server has no rate, size or quota limits of its own. The only rate-limit
  error handled is a `429` response from the Platform.
- The server does not retry or back off on Platform failures.
- The Platform request timeout is a single configured value (`timeout`,
  `ITENTIAL_MCP_PLATFORM_TIMEOUT`); a call that exceeds it fails.
- `auth_type = oauth` is not supported.
- The key used for confirmation state across replicas is not configurable.
- The minimum TLS version is inherited from Python and not enforced here.
- TLS and certificate verification to the Platform can be disabled by
  configuration.

See also: [Protocol](protocol.md) for the wire-level behavior of tool failures, authentication and Host/Origin checks.
