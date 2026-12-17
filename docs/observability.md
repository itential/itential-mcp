# Observability: OpenTelemetry Tracing

The server can export OpenTelemetry traces so operators can see which tools are called, how long they take, and whether they fail. It uses FastMCP's native telemetry. Itential MCP adds no spans, attributes, metrics or logs of its own; it only installs a tracer provider and an OTLP exporter so FastMCP's spans leave the process.

Tracing is **off by default**. When it is off, the OpenTelemetry SDK is never imported and the server behaves exactly as before.

Only the traces signal is supported. Metrics and logs export are not implemented, and neither are custom spans around Itential Platform API calls.

## Install

The SDK and exporters are optional extras.

```bash
pip install 'itential-mcp[otel]'        # SDK + OTLP over HTTP (http/protobuf)
pip install 'itential-mcp[otel-grpc]'   # SDK + OTLP over gRPC
```

If `enabled` is true and the extra is missing, the server refuses to start with a message naming the extra to install.

## Configuration

Set options in the `[telemetry]` section of the config file or with environment variables. There are no command line flags. See [mcp.conf.example](mcp.conf.example) for the full reference.

| Option | Environment variable | Default | Notes |
|---|---|---|---|
| `enabled` | `ITENTIAL_MCP_TELEMETRY_ENABLED` | `false` | Master switch |
| `mode` | `ITENTIAL_MCP_TELEMETRY_MODE` | `native` | `native`, `propagation_only` or `off`. Passed to FastMCP's `telemetry_mode` when enabled |
| `endpoint` | `ITENTIAL_MCP_TELEMETRY_ENDPOINT` | unset | See precedence below |
| `protocol` | `ITENTIAL_MCP_TELEMETRY_PROTOCOL` | unset (`http/protobuf`) | `http/protobuf` or `grpc` |
| `headers` | `ITENTIAL_MCP_TELEMETRY_HEADERS` | unset | Secret. Comma separated `key=value` |
| `service_name` | `ITENTIAL_MCP_TELEMETRY_SERVICE_NAME` | unset (`itential-mcp`) | `service.name` resource attribute |
| `sampling_ratio` | `ITENTIAL_MCP_TELEMETRY_SAMPLING_RATIO` | unset (`1.0`) | 0.0 to 1.0 |
| `resource_attributes` | `ITENTIAL_MCP_TELEMETRY_RESOURCE_ATTRIBUTES` | unset | Comma separated `key=value` |
| `insecure` | `ITENTIAL_MCP_TELEMETRY_INSECURE` | `false` | gRPC only; plaintext connection |
| `certificate_file` | `ITENTIAL_MCP_TELEMETRY_CERTIFICATE_FILE` | unset | CA bundle to verify the collector |
| `shutdown_timeout` | `ITENTIAL_MCP_TELEMETRY_SHUTDOWN_TIMEOUT` | `5` | Seconds; bounds the exit-time flush and each export request. Must be > 0 |

The usual precedence applies between the config file and the environment: environment variable, then config file, then default.

### Standard `OTEL_*` variables

An option left unset defers to the standard OpenTelemetry variable instead of overriding it. A value set through Itential MCP wins over the matching `OTEL_*` variable.

| Itential MCP option | Falls back to |
|---|---|
| `endpoint` | `OTEL_EXPORTER_OTLP_TRACES_ENDPOINT`, then `OTEL_EXPORTER_OTLP_ENDPOINT`, then the OpenTelemetry default (`http://localhost:4318`) |
| `headers` | `OTEL_EXPORTER_OTLP_TRACES_HEADERS`, then `OTEL_EXPORTER_OTLP_HEADERS` |
| `protocol` | `OTEL_EXPORTER_OTLP_TRACES_PROTOCOL`, then `OTEL_EXPORTER_OTLP_PROTOCOL`, then `http/protobuf` |
| `service_name` | `OTEL_SERVICE_NAME` (or `service.name` in `OTEL_RESOURCE_ATTRIBUTES`), then `itential-mcp` |
| `sampling_ratio` | `OTEL_TRACES_SAMPLER_ARG`, then `1.0` |
| `resource_attributes` | merged with `OTEL_RESOURCE_ATTRIBUTES`; keys set here win |
| `shutdown_timeout` | export request timeout only: `OTEL_EXPORTER_OTLP_TRACES_TIMEOUT` or `OTEL_EXPORTER_OTLP_TIMEOUT` (seconds) wins for requests; the exit-time flush stays bounded by `shutdown_timeout` |
| `certificate_file`, `insecure` | handled by the exporter, which also reads `OTEL_EXPORTER_OTLP_CERTIFICATE` and `OTEL_EXPORTER_OTLP_INSECURE` |

Details:

- For `http/protobuf`, a base `endpoint` such as `http://collector:4318` gets `/v1/traces` appended. A URL already ending in `/v1/traces` is used as is. For `grpc`, give `host:port` or a URL.
- The sampler is always parent-based with a trace-id ratio root. `OTEL_TRACES_SAMPLER` is not read; only the ratio is configurable.
- `insecure` is ignored for `http/protobuf`; the endpoint scheme decides.
- The SDK exporter selector `OTEL_TRACES_EXPORTER` is not read. Export is always OTLP.

### Example

```bash
export ITENTIAL_MCP_TELEMETRY_ENABLED=true
export ITENTIAL_MCP_TELEMETRY_ENDPOINT=https://otel.example.com:4318
export ITENTIAL_MCP_TELEMETRY_HEADERS='authorization=Bearer <token>'
export ITENTIAL_MCP_TELEMETRY_RESOURCE_ATTRIBUTES='deployment.environment=prod'
itential-mcp run
```

## What is emitted

FastMCP opens one span of kind `SERVER` per inbound MCP request. Observed span names are `initialize` (legacy protocol era only), `tools/list` and `tools/call <tool>`. Trace context in a request's `_meta` is honored, so a client's trace continues through the server.

Span attributes observed on FastMCP 4.2.6 against a live server (14 over stdio, 16 over HTTP):

| Attribute | When |
|---|---|
| `mcp.method.name` | always |
| `fastmcp.server.name` | always |
| `fastmcp.span.seam` | always (marker) |
| `mcp.protocol.version` | always |
| `mcp.session.id` | requests with a session |
| `jsonrpc.request.id` | requests with an id |
| `network.transport` | always (`tcp`) |
| `network.protocol.name`, `network.protocol.version` | HTTP only |
| `gen_ai.tool.name` | `tools/call` |
| `gen_ai.operation.name` | `tools/call` (`execute_tool`) |
| `fastmcp.component.type`, `fastmcp.component.key`, `fastmcp.provider.type` | `tools/call` |
| `error.type`, `rpc.response.status_code` | failed calls only; for failed tool calls `error.type` is `tool_error`, or `ValidationError` when argument validation fails (tool failures are `isError` results, not JSON-RPC errors) |

Resource attributes on every span: `service.name`, `service.instance.id` and `telemetry.sdk.*`, plus anything set through `service_name` or `resource_attributes`.

FastMCP also defines `enduser.id` and `enduser.scope` (set only for OAuth-authenticated requests), `gen_ai.prompt.name` and `mcp.resource.uri`. These were not observed in the live test, which ran without authentication and without prompts or resources. The attribute set reflects the installed FastMCP version and may change when FastMCP is upgraded.

A failed call also records an `exception` event and sets the span status to error; see Privacy for what those contain. For a failed tool call on FastMCP 4.2.6 the exception type is `fastmcp.exceptions.ToolError` (`fastmcp.exceptions.ValidationError` for argument validation failures) and the call returns an `isError` result rather than a JSON-RPC error.

## Privacy

Tool arguments and results of **successful** calls are never exported: a test in the repository asserts that neither appears in any span attribute or event.

**Failed calls are different, and this is the main residual exposure.** A failing tool call exports an `exception` event (`exception.type`, `exception.message`, `exception.stacktrace`) and a span status message. Observed against a live Itential Platform, these contained:

- the full Platform URL that was called (hostname and path);
- the Platform's response body text;
- caller-supplied identifiers, such as a job id. Tool argument values (ids, names) can appear in the exception text and the span status message when a call fails, even though arguments of successful calls are never exported;
- `exception.stacktrace`, which includes the server's local filesystem paths.

Other attributes that identify callers:

- `mcp.session.id` identifies a client session and lets spans be correlated.
- `enduser.id` and `enduser.scope` carry the OAuth client id and granted scopes. They appear only when the server authenticates callers (OAuth); they were not observed without authentication.

`headers` is a secret. It is not logged and is excluded from the config repr, but it is sent to the collector on every export. The SDK's own transient-error log lines (for example when the collector refuses connections) include the endpoint host and port at the SDK's log level; headers never appear in them.

### Redacting exception text

Set `redact_exceptions = true` (or `ITENTIAL_MCP_TELEMETRY_REDACT_EXCEPTIONS=true`) to strip exception text before spans leave the process. It is off by default.

When on, the exporter removes `exception.message` and `exception.stacktrace` from `exception` events and clears the span status description. Still exported: the `exception` event itself with `exception.type` (and `exception.escaped`), the status code (`ERROR`), `error.type`, `rpc.response.status_code` and all other span attributes. FastMCP sets no other attribute that carries exception text. `mcp.session.id`, `enduser.id` and `enduser.scope` are not affected by this option.

Other mitigations:

- use TLS (`https://` or gRPC with TLS) and restrict who can read stored traces;
- alternatively drop exception details at the collector, for example with the OpenTelemetry Collector `attributes` or `transform` processor;
- lower `sampling_ratio` to reduce volume.

## Behavior

- **Non-blocking.** Spans are exported by a background batch processor thread. A slow or unreachable collector does not delay or fail tool calls; the SDK logs the export failure and drops the batch when its queue is full.
- **Shutdown.** With a reachable collector, shutdown is fast. On server exit the pending batch is flushed, bounded by `shutdown_timeout` (5 seconds by default). With an unreachable collector, exit is delayed by at most about that long plus one second of margin, and pending spans are dropped. A stdio host that force-terminates the server quickly (FastMCP's own client does so after about 2 seconds) can cut the final flush short when the collector is unreachable.
- **Transports.** Works the same on `stdio` and `http`. On `stdio`, nothing is written to stdout by the exporter.
- **`mode`.** `native` creates spans. `propagation_only` creates none but still continues incoming trace context. `off` disables both. With `mode = off`, no tracer provider is installed, but the setting is still applied to FastMCP's global `telemetry_mode` for the process. Because FastMCP only uses the OpenTelemetry API, spans are a no-op without an SDK, which is why tracing does nothing until `enabled` is true.

## Testing locally

Run a throwaway OTLP/HTTP receiver that prints each export request:

```python
# receiver.py
from http.server import BaseHTTPRequestHandler, HTTPServer

class Handler(BaseHTTPRequestHandler):
    def do_POST(self):
        body = self.rfile.read(int(self.headers.get("content-length", 0)))
        print(self.path, len(body), "bytes", flush=True)
        self.send_response(200)
        self.end_headers()

HTTPServer(("127.0.0.1", 4318), Handler).serve_forever()
```

```bash
python receiver.py &
ITENTIAL_MCP_TELEMETRY_ENABLED=true \
ITENTIAL_MCP_TELEMETRY_ENDPOINT=http://127.0.0.1:4318 \
itential-mcp run --transport http
```

Call any tool from a client; a `POST /v1/traces` line appears after the batch delay (about 5 seconds) or on shutdown. To inspect span contents, run an OpenTelemetry Collector with the `debug` exporter and point `endpoint` at it.

In Python tests, install a `TracerProvider` with `InMemorySpanExporter` instead; see `tests/test_server_telemetry.py`.

See also: [Protocol](protocol.md#debugging) for the messages the server logs and sends on the wire.
