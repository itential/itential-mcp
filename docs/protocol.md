# Protocol Reference

This page describes the JSON-RPC messages the Itential MCP server puts on the
wire. It is for client developers, integrators, gateway and proxy authors,
security reviewers, and anyone debugging a connection. It describes what this
server sends and accepts. It does not restate the Model Context Protocol; for
that, read the specification:

- [MCP 2026-07-28](https://modelcontextprotocol.io/specification/2026-07-28)
- [MCP 2025-11-25](https://modelcontextprotocol.io/specification/2025-11-25)

The wire mechanics (framing, sessions, headers, version negotiation, error
codes for malformed requests) are implemented by the `fastmcp` and `mcp`
packages pinned in `pyproject.toml` and `uv.lock`. This server supplies the
tools and the application-level behavior on top of them: tool results, tool
failures, annotations, opt-in confirmation prompts, and Host/Origin checks.
Statements on this page that depend on those packages are true as of the
versions pinned in `pyproject.toml` and `uv.lock`, and can change when the pins
change.

> **Captured against itential-mcp 0.16.1.dev3+00bd729 with fastmcp 4.2.6 / mcp 2.3.0.**
> Every example below was captured from a locally running server with a dummy
> loopback Platform configuration, so no Itential Platform was contacted.
> Hostnames, ids, session ids and timestamps are normalized. The one successful
> `tools/call` example uses a stubbed Platform response; see
> [`tools/call` success](#toolscall-success) for how.

The captured behavior matches the audit statement for this server: it conforms
to all MUST-level requirements of MCP 2026-07-28 that apply to it, as served by
fastmcp/mcp. The optional Resources, Prompts, Completions, Progress, Tasks,
Roots and Sampling features are not implemented. That conclusion was verified
on the wire; it is not an official conformance certification, because the
official conformance suite has no 2026-07-28 scenarios yet.

## Contents

- [Two protocol eras](#two-protocol-eras)
- [Transports](#transports)
- [Capabilities](#capabilities)
- [`tools/list`](#toolslist)
- [`tools/call`](#toolscall)
- [Errors: `isError` versus JSON-RPC errors](#errors-iserror-versus-json-rpc-errors)
- [Elicitation](#elicitation)
- [Other utilities](#other-utilities)
- [Authentication on HTTP](#authentication-on-http)
- [Host and Origin validation](#host-and-origin-validation)
- [Ids and ordering](#ids-and-ordering)
- [Client examples](#client-examples)
- [Debugging](#debugging)

## Two protocol eras

The server speaks two eras of the protocol on both transports. The client picks
the era.

| | Legacy (up to 2025-11-25) | Modern (2026-07-28) |
|---|---|---|
| Start | `initialize` request, then `notifications/initialized` | None. Every request is self-contained |
| Discovery | Result of `initialize` | `server/discover` |
| State on HTTP | `Mcp-Session-Id` response header, which the client sends on every later request | None. No session id is issued or required |
| Per-request data | None | `params._meta` envelope on every request |
| Result marker | None | `resultType` on results (`"complete"` for every result captured here) |
| Cache hints | None | `ttlMs` and `cacheScope` on `server/discover` and `tools/list` results |

### Legacy handshake

On HTTP the client sends `initialize` and gets back a `Mcp-Session-Id` header.
It must send that header on every later request. A request without it is
rejected:

```json
{"jsonrpc": "2.0", "id": null, "error": {"code": -32600, "message": "Bad Request: Missing session ID"}}
```

The `initialize` result echoes the protocol version the client asked for
(`2025-11-25` in the capture), the capabilities, `serverInfo` and the server
`instructions` text:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "protocolVersion": "2025-11-25",
    "capabilities": {
      "logging": {},
      "prompts": {"listChanged": true},
      "resources": {"subscribe": false, "listChanged": true},
      "tools": {"listChanged": true}
    },
    "serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"},
    "instructions": "<server instructions text>"
  }
}
```

### Modern, sessionless requests

A modern request carries its protocol version and client capabilities in
`params._meta` and selects the era with HTTP headers. On HTTP the client sends:

| Header | Value |
|---|---|
| `MCP-Protocol-Version` | `2026-07-28` |
| `Mcp-Method` | The JSON-RPC `method` in the body, for example `tools/list` |
| `Mcp-Name` | For `tools/call`, the tool name in `params.name` |

The envelope in `params._meta`:

```json
{
  "io.modelcontextprotocol/protocolVersion": "2026-07-28",
  "io.modelcontextprotocol/clientCapabilities": {}
}
```

`server/discover` request and result:

```bash
curl -s -X POST http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'MCP-Protocol-Version: 2026-07-28' \
  -H 'Mcp-Method: server/discover' \
  -d '{"jsonrpc":"2.0","id":1,"method":"server/discover","params":{"_meta":{"io.modelcontextprotocol/protocolVersion":"2026-07-28","io.modelcontextprotocol/clientCapabilities":{}}}}'
```

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "result": {
    "_meta": {
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    },
    "ttlMs": 0,
    "cacheScope": "private",
    "supportedVersions": ["2026-07-28"],
    "capabilities": {
      "logging": {},
      "prompts": {"listChanged": true},
      "resources": {"subscribe": true, "listChanged": true},
      "tools": {"listChanged": true},
      "extensions": {"io.modelcontextprotocol/ui": {}}
    },
    "instructions": "<server instructions text>",
    "resultType": "complete"
  }
}
```

What the server enforces on a modern HTTP request, each observed on the wire:

| Request problem | HTTP status | JSON-RPC error |
|---|---|---|
| `params._meta` missing the envelope keys | 400 | `-32602` |
| `Mcp-Method` missing or different from the body `method` | 400 | `-32020` |
| `Mcp-Name` missing or different from `params.name` on `tools/call` | 400 | `-32020` |
| `MCP-Protocol-Version` different from the envelope version | 400 | `-32020` |

Missing envelope:

```json
{
  "jsonrpc": "2.0",
  "id": 1,
  "error": {
    "code": -32602,
    "message": "params._meta must be an object carrying the required 'io.modelcontextprotocol/protocolVersion' and 'io.modelcontextprotocol/clientCapabilities' envelope keys"
  }
}
```

Header mismatch:

```json
{"jsonrpc": "2.0", "id": 7, "error": {"code": -32020, "message": "mcp-method header does not match the request body's method"}}
```

A modern-looking body sent without the `MCP-Protocol-Version` header is treated
as a legacy request and rejected for the missing session id shown above.

Both `server/discover` and `tools/list` results advertise `ttlMs: 0` and
`cacheScope: "private"`. A client should not cache them across connections on
the basis of these hints.

## Transports

### stdio

`itential-mcp run` (the default transport) reads newline-delimited JSON-RPC
messages from stdin and writes newline-delimited JSON-RPC to stdout. Both eras
are served. The one-line-per-message framing means a request is one line of
JSON and a response is one line of JSON.

**Nothing else may be written to stdout.** The server writes its logs and
diagnostics to stderr, and a startup usage error also goes to stderr, so a host
that parses stdout never sees them. If a wrapper script, shell profile or
launcher prints to stdout before or while the server runs, the host sees a
protocol error or a closed connection. See the
[troubleshooting guide](troubleshooting.md#mcp-host-shows-connection-closed--rapid-init-close-loop-stdio)
and [Debugging](#debugging).

Legacy exchange over stdio (input lines in the order sent):

```bash
printf '%s\n' \
  '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"pipe","version":"0"}}}' \
  '{"jsonrpc":"2.0","method":"notifications/initialized"}' \
  '{"jsonrpc":"2.0","id":2,"method":"tools/call","params":{"name":"get_health","arguments":{}}}' \
  '{"jsonrpc":"2.0","id":3,"method":"foo/bar"}' | itential-mcp run
```

Each output line is a complete JSON-RPC message. The `tools/call` and `foo/bar`
requests were sent back to back, and the `foo/bar` error came out before the
`tools/call` result. Responses are not guaranteed to come back in request order,
so match them to requests by `id`.

The piped example assumes the `tools/call` finishes before stdin closes. When
the input ends, the server shuts down, so a slow call (for example one waiting
on an unreachable Platform) can come back as a `-32000` "Connection closed"
error instead of the `isError` result. Keep stdin open, as a real client does,
to see the tool result.

The modern era works over stdio too: send `server/discover` or any other
request with the `params._meta` envelope and no HTTP headers.

### Streamable HTTP

Run it with `itential-mcp run --transport http`. The defaults, from
`src/itential_mcp/defaults.py`:

| Setting | Default | Environment variable | Flag |
|---|---|---|---|
| Transport | `stdio` | `ITENTIAL_MCP_SERVER_TRANSPORT` | `--transport` |
| Host | `127.0.0.1` | `ITENTIAL_MCP_SERVER_HOST` | `--host` |
| Port | `8000` | `ITENTIAL_MCP_SERVER_PORT` | `--port` |
| Path | `/mcp` | `ITENTIAL_MCP_SERVER_PATH` | `--path` |

Every JSON-RPC message is a `POST` to the MCP path with `Content-Type:
application/json` and an `Accept` header that lists both `application/json` and
`text/event-stream`. A request whose `Accept` lists only `application/json` was
rejected with HTTP 406.

The response format depends on the era:

- Legacy requests are answered as a server-sent events stream
  (`Content-Type: text/event-stream`). Each message is an `event: message`
  line followed by a `data:` line holding the JSON-RPC message.
- Modern requests were answered with a single JSON body
  (`Content-Type: application/json`).

Legacy frame, as received:

```text
event: message
data: {"jsonrpc":"2.0","id":2,"result":{}}
```

For legacy requests, a JSON-RPC error is delivered inside the event stream with
HTTP 200. For modern requests, errors raised before the tool runs come back as a
plain JSON body with a 4xx status (400 for `-32602` and `-32020`, 404 for
`-32601`).

The deprecated HTTP+SSE transport (`sse`, with its `/sse` and `/messages`
endpoints) was removed. Setting `sse` fails at startup with an error that says to
use `http`. The Streamable HTTP endpoint uses SSE framing only for the legacy
responses described above.

For TLS, see [TLS Configuration](tls.md).

## Capabilities

The `capabilities` object in the `initialize` and `server/discover` results is
what the server advertises. In the captures above:

| Capability | Legacy `initialize` | Modern `server/discover` |
|---|---|---|
| `tools` | `{"listChanged": true}` | `{"listChanged": true}` |
| `prompts` | `{"listChanged": true}` | `{"listChanged": true}` |
| `resources` | `{"subscribe": false, "listChanged": true}` | `{"subscribe": true, "listChanged": true}` |
| `logging` | `{}` | `{}` |
| `extensions` | not present | `{"io.modelcontextprotocol/ui": {}}` |

The server registers tools only. It registers no resources and no prompts, and
the capability entries come from FastMCP's defaults. Calling `resources/list` or
`prompts/list` on a legacy session returned an empty list:

```json
{"jsonrpc": "2.0", "id": 7, "result": {"resources": []}}
```

Completions, sampling and roots are not advertised and not implemented. Calling
an unimplemented method returns `-32601` ([see below](#errors-iserror-versus-json-rpc-errors)).
The server does not send log notifications to clients; its logs stay on the
server side.

## `tools/list`

`tools/list` returns every registered tool. A tool object has these fields:

| Field | Content |
|---|---|
| `name` | Tool name, for example `get_adapters` |
| `description` | The tool docstring |
| `inputSchema` | JSON Schema for the arguments (`type: object`) |
| `outputSchema` | JSON Schema for the structured result, when the tool has one |
| `annotations` | Hints: `readOnlyHint`, `idempotentHint`, `openWorldHint`, `destructiveHint` (where set), and `title` |
| `title` | Display name (modern era) |
| `_meta.fastmcp.tags` | The tool's tags, see [Tagging System](tags.md) |

The annotations are advisory. The server does not enforce them; see
[Guardrails](guardrails.md#tool-safety-classification).

A modern `tools/list` result carries `resultType`, `ttlMs`, `cacheScope` and the
server info in `_meta`, next to `tools`. One tool from the result, with the
long description text and the `outputSchema` item schema replaced by
placeholders:

```json
{
  "jsonrpc": "2.0",
  "id": 2,
  "result": {
    "cacheScope": "private",
    "resultType": "complete",
    "ttlMs": 0,
    "_meta": {
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    },
    "tools": [
      {
        "_meta": {"fastmcp": {"tags": ["adapters", "default", "get_adapters"]}},
        "annotations": {
          "idempotentHint": true,
          "openWorldHint": false,
          "readOnlyHint": true,
          "title": "Get Adapters"
        },
        "description": "Get all adapters configured on the Itential Platform instance.",
        "inputSchema": {"type": "object", "additionalProperties": false, "properties": {}},
        "name": "get_adapters",
        "outputSchema": {
          "properties": {
            "result": {
              "description": "<model description>",
              "items": {"type": "object", "properties": {"name": {"type": "string"}}},
              "type": "array"
            }
          },
          "required": ["result"],
          "type": "object",
          "x-fastmcp-wrap-result": true
        },
        "title": "Get Adapters"
      }
    ]
  }
}
```

A tool that returns a list is described with an object-typed `outputSchema`
that wraps the list under a `result` key (`x-fastmcp-wrap-result: true`), because
an output schema must be an object at the root. A tool whose return type is a
union of models is described the same way: the union is wrapped under `result`
as an `anyOf` of the member schemas (`x-fastmcp-wrap-result: true`). Every
registered tool advertises an `outputSchema`.

The legacy `tools/list` result has the same tool objects without `resultType`,
`ttlMs` and `cacheScope`.

## `tools/call`

The request names the tool and passes its arguments:

```json
{"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "get_adapters", "arguments": {}}}
```

(For a modern request, add the `_meta` envelope to `params` and the headers
described [above](#modern-sessionless-requests).)

There are three kinds of outcome, and a client must tell them apart:

| Outcome | Where it appears | Example |
|---|---|---|
| Success | `result` with `isError: false` | Tool output in `content` and `structuredContent` |
| Tool failure | `result` with `isError: true` | `Error calling tool 'x': ...` |
| Protocol error | `error` object, no `result` | `-32602`, `-32601`, `-32020` |

### `tools/call` success

A successful call returns the tool output as a JSON string in `content` and as
an object in `structuredContent`. The `fastmcp.wrap_result` flag in `_meta`
marks results whose list was wrapped under `result` to match the `outputSchema`.

This example was **not** produced by a live Platform. It was captured from the
real server over HTTP with a single Platform call stubbed in the capture
harness: the raw `GET /health/adapters` call made by `get_adapters` was replaced
with a fixed one-adapter response. The server code, tool, models and wire
format are the real ones; only the Platform data is invented.

```json
{
  "jsonrpc": "2.0",
  "id": 4,
  "result": {
    "_meta": {
      "fastmcp": {"wrap_result": true},
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    },
    "content": [
      {
        "text": "[{\"name\":\"ServiceNow\",\"package\":\"@itentialopensource/adapter-servicenow\",\"version\":\"1.2.3\",\"description\":\"ServiceNow adapter\",\"state\":\"RUNNING\"}]",
        "type": "text"
      }
    ],
    "isError": false,
    "resultType": "complete",
    "structuredContent": {
      "result": [
        {
          "name": "ServiceNow",
          "package": "@itentialopensource/adapter-servicenow",
          "version": "1.2.3",
          "description": "ServiceNow adapter",
          "state": "RUNNING"
        }
      ]
    }
  }
}
```

### Tool failure

If the tool raises, the server returns a normal result with `isError: true` and
the message as text. The text has the form `Error calling tool '<name>': <reason>`.
The server's error handling does not convert it to a JSON-RPC `-32603` error.
This `get_health` call was made with no reachable Platform:

```json
{
  "jsonrpc": "2.0",
  "id": 4,
  "result": {
    "content": [
      {"text": "Error calling tool 'get_health': All connection attempts failed", "type": "text"}
    ],
    "isError": true,
    "resultType": "complete",
    "_meta": {
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    }
  }
}
```

In the legacy era the result is the same minus `resultType` and `_meta`:

```json
{
  "jsonrpc": "2.0",
  "id": 4,
  "result": {
    "content": [
      {"text": "Error calling tool 'get_health': All connection attempts failed", "type": "text"}
    ],
    "isError": true
  }
}
```

The HTTP status is 200. A client that only checks the HTTP status or the
presence of `error` will treat these failures as successes.

### Unknown tool and invalid arguments

These two cases also come back as `isError: true` results with HTTP 200, not as
JSON-RPC errors.

Unknown tool name:

```json
{
  "jsonrpc": "2.0",
  "id": 5,
  "result": {
    "content": [{"text": "Unknown tool: 'nope'", "type": "text"}],
    "isError": true,
    "resultType": "complete",
    "_meta": {
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    }
  }
}
```

Arguments that fail schema validation (here `get_device_configuration` called
without its required `name`):

```json
{
  "jsonrpc": "2.0",
  "id": 6,
  "result": {
    "content": [
      {
        "text": "1 validation error for call[get_device_configuration]\nname\n  Missing required argument [type=missing_argument, input_value={}, input_type=dict]\n    For further information visit https://errors.pydantic.dev/2.14/v/missing_argument",
        "type": "text"
      }
    ],
    "isError": true,
    "resultType": "complete",
    "_meta": {
      "io.modelcontextprotocol/serverInfo": {"name": "Itential Platform MCP", "version": "0.16.1.dev3+00bd729"}
    }
  }
}
```

The validation text comes from Pydantic and includes a URL for the installed
Pydantic version, so do not parse it.

## Errors: `isError` versus JSON-RPC errors

This is the distinction that matters most when writing a client.

- **`result.isError: true`** means the request was well formed and routed to the
  tool layer, and the call failed there. That includes the tool raising (Platform
  unreachable, resource not found, a failed Platform request), an unknown tool
  name, and arguments that fail validation. The text in `content` is written to
  be read by the model so it can react. The HTTP status is 200.
- **A JSON-RPC `error` object** means the request itself could not be processed
  as an MCP request: the method does not exist, the modern envelope or headers
  are wrong, or the session is missing. There is no `result`.

JSON-RPC error codes seen in the captures on this page:

| Code | Seen when | HTTP status on Streamable HTTP |
|---|---|---|
| `-32601` | Method not found. The request used a method the server does not implement, such as `foo/bar`. The method name is in `error.data`. | 404 (modern), 200 inside the SSE stream (legacy) |
| `-32602` | Modern request whose `params._meta` is missing the envelope keys | 400 |
| `-32020` | Modern request whose `MCP-Protocol-Version`, `Mcp-Method` or `Mcp-Name` header does not match the request | 400 |
| `-32600` | Legacy HTTP request with no `Mcp-Session-Id` | 400 |

```json
{"jsonrpc": "2.0", "id": 8, "error": {"code": -32601, "message": "Method not found", "data": "foo/bar"}}
```

Methods that do not exist in an era get `-32601`. For example, a modern
request for `ping` returned `-32601`; `ping` is answered (with an empty
`result`) in the legacy era.

## Elicitation

Elicitation is off by default. When an operator sets
`ITENTIAL_MCP_SERVER_ENABLE_ELICITATION=true`, a few tools ask the operator to
confirm before they act (for example restarting or stopping an adapter or
application, deleting inventory, or returning gateway exports that contain
secrets). The server uses the client's elicitation support in the legacy era,
and the input-required result flow in the modern era. A client that does not
declare elicitation is refused for those tools while the option is on.

This page does not show an elicitation round trip, because none was captured for
it. See [Guardrails](guardrails.md#operator-confirmation) for the behavior and
the list of tools, and the
[troubleshooting entry](troubleshooting.md#gateway-export-refused-client-does-not-support-elicitation)
for the refusal.

## Other utilities

- **`ping`**: answered with an empty `result` in the legacy era (shown in the
  capture above); `-32601` in the modern era.
- **Cancellation**: handled by the `mcp` SDK. This server adds no behavior.
- **Progress**: not used. No tool reports progress.
- **`subscriptions/listen`**: provided by the SDK. No resources are registered,
  so there is nothing to subscribe to. On shutdown the HTTP server cancels open
  streams after 5 seconds, so an open stream does not block exit.
- **Pagination**: the server returns no cursors; `tools/list` returns the whole
  list in one result.
- **Tasks, Roots, Sampling, Completions**: not implemented.

## Authentication on HTTP

When authentication is configured, the server expects an
`Authorization: Bearer <token>` header on HTTP requests and checks the token
before any MCP message is handled. Without a valid token the response is HTTP
401 with a `WWW-Authenticate` header and no MCP body. Captured with a JWT
verifier configured from a throwaway local secret, on a request with no token:

```text
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer
content-length: 0
```

and on a request with an invalid token:

```text
HTTP/1.1 401 Unauthorized
www-authenticate: Bearer error="invalid_token", error_description="Authentication failed. ..."
content-type: application/json
```

```json
{"error": "invalid_token", "error_description": "Authentication failed. The provided bearer token is invalid, expired, or no longer recognized by the server. To resolve: clear authentication tokens in your MCP client and reconnect. Your client should automatically re-register and obtain new tokens."}
```

That body is not a JSON-RPC message, so a client must handle a 401 before it
tries to parse a JSON-RPC response. Accepted tokens, issuers, audiences and
scopes are covered in [JWT Authentication](jwt-authentication.md) and
[OAuth Authentication](oauth-authentication.md). The 403 for a successful
authentication with missing scopes was not captured.

## Host and Origin validation

The HTTP transport validates the `Host` and `Origin` headers on every route.
On a loopback bind with the default `auto` mode:

| Request | Response |
|---|---|
| `Host` header not accepted (for example `evil.example.com`) | HTTP 421, plain-text body |
| `Origin` header not accepted (for example `https://evil.example.com`) | HTTP 403, plain-text body |
| `Host: 127.0.0.1:<port>` or no `Origin` header | Handled normally |

These are plain HTTP responses, not JSON-RPC messages. See
[Guardrails](guardrails.md#transport-security) and
[Deployment](deployment.md#host-and-origin-validation) for the configuration
options and the behavior on non-loopback binds. This matters for gateways and
proxies that rewrite the `Host` header: add the forwarded name to
`allowed_hosts`.

## Ids and ordering

- The server echoes the request `id` unchanged. Both integer ids and string ids
  (`"abc-1"`) were echoed as sent. An error response for a request that could not
  be parsed far enough to read its id has `"id": null`.
- Notifications (requests with no `id`, such as `notifications/initialized`)
  get no JSON-RPC response; HTTP returns 202.
- `tools/list` returns the same tools in the same order on repeated calls. The
  order is by tool module and then by tool name within a module, not one global
  alphabetical sort, so do not rely on the list being sorted by `name`.
- Responses to concurrent requests can arrive in a different order than the
  requests were sent (seen on stdio). Match responses to requests by `id`.

## Client examples

Read-only calls against a server started with `itential-mcp run --transport http
--port 8000 --path /mcp`. The failing `get_health` call shows the `isError`
behavior when the Platform is unreachable; against a reachable Platform
`is_error` is false.

With the `fastmcp` client:

```python
import asyncio

from fastmcp import Client


async def main() -> None:
    async with Client("http://127.0.0.1:8000/mcp") as client:
        tools = await client.list_tools()
        print(len(tools), tools[0].name)

        result = await client.call_tool("get_health", {}, raise_on_error=False)
        print(result.is_error)
        print(result.content[0].text)


asyncio.run(main())
```

With the `mcp` SDK:

```python
import asyncio

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


async def main() -> None:
    async with streamable_http_client("http://127.0.0.1:8000/mcp") as streams:
        read, write = streams[0], streams[1]
        async with ClientSession(read, write) as session:
            await session.initialize()
            result = await session.call_tool("get_health", {})
            print(result.is_error, result.content[0].text)


asyncio.run(main())
```

Both scripts were run against the captured server and printed
`Error calling tool 'get_health': All connection attempts failed` with
`is_error` true. Their attribute names (`is_error`) are those of `mcp` 2.3.0 and
differ from the JSON field `isError`.

With `curl`, legacy era (the session id is in the `mcp-session-id` response
header of the first call):

```bash
curl -si -X POST http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -d '{"jsonrpc":"2.0","id":1,"method":"initialize","params":{"protocolVersion":"2025-11-25","capabilities":{},"clientInfo":{"name":"curl","version":"0"}}}'

curl -s -X POST http://127.0.0.1:8000/mcp \
  -H 'Content-Type: application/json' \
  -H 'Accept: application/json, text/event-stream' \
  -H 'Mcp-Session-Id: <session-id>' \
  -H 'MCP-Protocol-Version: 2025-11-25' \
  -d '{"jsonrpc":"2.0","id":2,"method":"tools/list"}'
```

The modern `curl` call is shown under
[Modern, sessionless requests](#modern-sessionless-requests).

## Debugging

- **Server logs.** Set `ITENTIAL_MCP_SERVER_LOG_LEVEL=DEBUG` (or
  `itential-mcp run --log-level DEBUG`). Logs go to stderr, so they do not
  disturb a stdio session. At `DEBUG` the server logs one `event=request_start`
  and one `event=request_success` or `event=request_error` line per message,
  with the method and duration, and the failed-tool message:

  ```text
  INFO: event=request_start method=tools/call source=client payload={...}
  ERROR: event=request_error method=tools/call source=client duration_ms=4.63 error=Error calling tool 'get_health': All connection attempts failed
  INFO: Tool 'get_health' failed after 4.68ms: Error calling tool 'get_health': All connection attempts failed
  ```

  Sensitive values are redacted; see
  [Troubleshooting](troubleshooting.md#logging--debug-mode).
- **Watch the wire on stdio.** Pipe test input as shown under [stdio](#stdio)
  and read stdout. Anything on stdout that is not a JSON-RPC line is a bug in the
  launcher, not the server.
- **Watch the wire on HTTP.** `curl -si` shows the status line and headers
  (`mcp-session-id`, `www-authenticate`) that the examples above rely on.
- **MCP Inspector.** The MCP project publishes an
  [Inspector](https://modelcontextprotocol.io/docs/tools/inspector) for
  exploring a server interactively. It was not run for this page.
- **Conformance suite.** The MCP project publishes a
  [conformance suite](https://github.com/modelcontextprotocol/conformance).
  At the time of the audit it had no 2026-07-28 scenarios, so it cannot check the
  modern era. Run it against the legacy era with
  `npx @modelcontextprotocol/conformance server --url <url>`. Some of its
  scenarios fail for this server because they require features it does not
  implement (resources, prompts, completions, progress, sampling).

See also: [Observability](observability.md), [Guardrails](guardrails.md),
[Troubleshooting](troubleshooting.md).
