# Platform Connectivity and Deployment Model

Guidance for connecting the Itential MCP server to a highly-available Itential
Platform deployment, and what that means for scaling the MCP server itself.

## Overview

Itential MCP maintains a **single connection to a single Itential Platform
host for the lifetime of the server process.** This is a deliberate,
one-to-one design: an MCP server instance is meant to represent one focused
capability surface, not a router or gateway between multiple backends. There
is no configuration option, and no plan to add one, for pointing a single
itential-mcp instance at more than one Itential Platform host.

## Recommended pattern: point at the platform's own load-balanced endpoint

If your Itential Platform deployment is already highly available — running
behind a load balancer, or as a multi-node cluster presenting a single
virtual hostname — configure itential-mcp's `platform.host` (or
`ITENTIAL_MCP_PLATFORM_HOST`) to point directly at that load-balanced
endpoint, exactly as you would for any other HTTP client of the platform.

```bash
ITENTIAL_MCP_PLATFORM_HOST="platform-lb.example.com"
```

Do not attempt to build multi-endpoint failover or load balancing into
itential-mcp itself, and do not run itential-mcp against individual backend
nodes with your own client-side failover logic. Platform-side high
availability is the platform's responsibility, and it works transparently
from itential-mcp's perspective — itential-mcp only ever sees "a platform
host," and whether that hostname resolves to a single node or a load-balanced
fleet is invisible at the HTTP client level.

### Why this works without sticky sessions

Itential Platform holds its own authenticated session/token state on the
backend, independent of which load-balanced node services a given request.
itential-mcp presents the same credential on every call; the platform's own
infrastructure is responsible for validating that credential consistently
regardless of which backend node answers. No client-side sticky-session
behavior is required for this to work correctly, and itential-mcp does not
implement any.

"One connection for the life of the process" does not mean the underlying
token is static for that entire duration. itential-mcp automatically
reauthenticates when the configured authentication TTL elapses
(`platform.ttl` / `ITENTIAL_MCP_PLATFORM_TTL`, disabled by default), so a
long-running server process does not need to be restarted to pick up a fresh
token. This reauthentication is transparent to callers and does not change
anything about the connectivity model above — it is a detail of how the one
long-lived connection maintains itself, not a departure from it.

This has been validated against a real load-balanced, highly-available
Itential Platform deployment with no errors or authentication issues
attributable to backend rotation.

## Connection and state model

Understanding what state itential-mcp holds — and where — is useful context
for both the platform-connectivity guidance above and for planning any
horizontal scaling of the MCP server itself:

- **One platform connection per process.** The platform client is created
  once when the server starts and reused for every request handled by that
  process. It is not re-created per request.
- **Configuration is loaded once and is immutable for the life of the
  process.** Config values cannot change without restarting the server.
- **No per-client or per-request state accumulates.** Any request can be
  served identically regardless of what earlier requests that process
  handled — there is no session cache, request history, or per-caller state
  kept between calls.

In short: itential-mcp is stateless *between requests*, but each running
process is a stateful, long-lived connection to its configured platform host
for as long as that process runs.

## Scaling itential-mcp itself

If you need to scale the MCP server for throughput or availability reasons —
separate from platform-side HA — you can run multiple itential-mcp instances
behind their own load balancer. Because request handling is stateless (see
above), any instance can correctly handle any request. Each instance
independently authenticates and holds its own connection to the same
configured platform host.

Two things are worth planning around when doing this:

- **Each instance is its own platform session.** Running N itential-mcp
  replicas means N independent authenticated connections to the platform,
  not one shared connection — plan platform-side session/connection limits
  accordingly.
- **A given client's transport connection is sticky to whichever instance
  accepted it.** A single stdio process, or a single long-lived HTTP
  connection, is served by one instance for its duration — same as any other
  stateless-per-request service with a persistent client connection. This
  does not require special handling; it's just not something a load balancer
  in front of multiple itential-mcp instances needs to account for beyond
  normal connection routing.

## Host and Origin validation

The HTTP transport validates the `Host` and `Origin` request headers to
protect against DNS rebinding and cross-origin requests from web pages. It
applies to every route, including the `/status/*` health endpoints.

- A request whose `Host` is not accepted receives HTTP 421.
- A request whose `Origin` is not accepted receives HTTP 403.
- A request with no `Origin` header is never rejected for its origin.
  Non-browser MCP clients do not send one, so they are unaffected.

Configure it with `host_origin_protection` (`ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION`,
`--host-origin-protection`), `allowed_hosts` (`ITENTIAL_MCP_SERVER_ALLOWED_HOSTS`,
`--allowed-hosts`) and `allowed_origins` (`ITENTIAL_MCP_SERVER_ALLOWED_ORIGINS`,
`--allowed-origins`). The allowlists are comma separated and accept the `*`
wildcard.

### `auto` (default)

| Address the connection arrived on | Host validated | Origin validated |
|-----------|----------------|------------------|
| Loopback (`127.0.0.1`, `::1`, `localhost`) | yes | yes |
| Anything else, no allowlists | no | only when the request `Host` is loopback |

`auto` keys off the local address of each connection, as reported by the
server socket. A server bound to `0.0.0.0` therefore still validates
connections that arrive on `127.0.0.1`, and validates nothing for connections
that arrive on a non-loopback address.

With `true`, both are always validated; with `false`, nothing is validated.
Loopback names and the bind address are always accepted in addition to your
allowlists.

### Non-loopback binds

Binding to `0.0.0.0` with `auto` and no allowlists does not validate
connections that arrive on a non-loopback address, and the server logs a
warning at startup. To enable validation, list the names clients
use:

```ini
[server]
host = 0.0.0.0
allowed_hosts = mcp.example.com
allowed_origins = https://app.example.com
```

Setting `allowed_hosts` turns Host validation on for every bind address. In
Kubernetes, kubelet probes send the pod IP as the `Host` header by default and
would receive 421 unless that value is allowed (set `httpHeaders` on the probe
to an allowed `Host`, or add `*` or a matching pattern to
`allowed_hosts`). See [status-endpoints.md](status-endpoints.md).

To disable validation entirely, set `host_origin_protection = false`.

## Shutdown behavior

On SIGINT or SIGTERM the HTTP transport stops accepting connections
and wait up to 5 seconds for open streams (including `subscriptions/listen`
streams) and in-flight calls, then cancel whatever remains and exit. When a
stream is cancelled this way the log can show an "Exception in ASGI
application" traceback; it is expected and harmless.

## `subscriptions/listen` streams

On the 2026-07-28 protocol, FastMCP serves `subscriptions/listen` by default.
These streams stay idle unless the server publishes events, and itential-mcp
publishes none today. Handshake-era (2025-11-25 and earlier) clients are
unaffected. To disable the method, set `FASTMCP_ENABLE_SUBSCRIPTIONS_LISTEN=false`
before the server starts; it then answers `subscriptions/listen` with
METHOD_NOT_FOUND.

## What this guidance does not cover

Running one itential-mcp instance per *distinct* Itential Platform
environment (for example, separate production and staging platforms, or
multiple regional deployments) is a supported pattern — each instance is
simply configured with its own `platform.host` and credentials — but is
outside the scope of this document, which focuses on connecting to a single,
highly-available platform deployment.
