# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Configuration data models for Itential MCP Server.

This module defines immutable dataclasses that represent the configuration
structure for the Itential MCP Server. The models are organized hierarchically
to provide clear separation of concerns between different configuration domains.
"""

from __future__ import annotations

from typing import Literal, Any

from pydantic import Field, field_validator
from pydantic.dataclasses import dataclass

from ..core import env
from .. import defaults
from .validators import (
    validate_tool_name,
    validate_port,
    validate_host,
    validate_transport,
    parse_transport_arg,
)


def _create_field_with_env(
    env_key: str,
    description: str,
    env_getter: callable = env.getstr,
    default: Any = None,
    **extra_kwargs: dict[str, Any],
) -> Field:
    """Create a Field with environment variable default factory.

    Args:
        env_key: Environment variable name to use for default value.
        description: Field description for documentation.
        env_getter: Function to get and transform environment value.
        default: Static default value if environment variable is not set.
        **extra_kwargs: Additional keyword arguments passed to Field.

    Returns:
        Field: Pydantic Field with environment variable default.

    Raises:
        None.
    """
    from functools import partial

    # If an explicit default is provided, we use it as the fallback for the env_getter
    # but we still want the env_getter to run to check the environment variable first.
    # However, if we want the dataclass to be truly optional in constructor,
    # we should probably use 'default' instead of 'default_factory' if we want static defaults.
    # Actually, default_factory is fine as long as we don't also pass 'default' to Field().
    return Field(
        description=description,
        default_factory=partial(env_getter, env_key, default),
        **extra_kwargs,
    )


@dataclass(frozen=True)
class Tool:
    """Base configuration for a tool exposed by the MCP server.

    This represents the common configuration for any tool type that can be
    exposed to AI agents through the MCP protocol.
    """

    name: str = Field(description="The name of the asset in Itential Platform")
    tool_name: str = Field(description="The tool name that is exposed")
    type: Literal["endpoint", "service"] = Field(description="The tool type")
    description: str | None = Field(
        description="Description of this tool", default=None
    )
    tags: str | None = Field(
        description="List of comma separated tags applied to this tool", default=None
    )

    @field_validator("tool_name")
    @classmethod
    def _validate_tool_name_field(cls, v: str) -> str:
        """Validate tool_name field using the validate_tool_name function.

        Args:
            v: The tool_name value to validate.

        Returns:
            The validated tool_name.

        Raises:
            ValueError: If the tool_name is invalid.
        """
        return validate_tool_name(v)


@dataclass(frozen=True)
class EndpointTool(Tool):
    """Configuration for an endpoint-based tool.

    Endpoint tools execute workflows through Itential Platform automation triggers.
    """

    automation: str = Field(
        description="The name of the automation the trigger is associated with"
    )


@dataclass(frozen=True)
class ServiceTool(Tool):
    """Configuration for a service-based tool.

    Service tools interact with Itential Gateway services in a specific cluster.
    """

    cluster: str = Field(description="The cluster where the Gateway service resides")


@dataclass(frozen=True)
class ServerConfig:
    """Server configuration for the MCP server.

    Controls MCP server behavior including transport, networking, logging,
    tool filtering, and authentication settings.
    """

    transport: Literal["stdio", "http"] = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_TRANSPORT",
        "The MCP server transport to use: 'stdio' or 'http' (Streamable HTTP).",
        default=defaults.ITENTIAL_MCP_SERVER_TRANSPORT,
        # Env-derived defaults skip validation unless this is set; without it
        # ITENTIAL_MCP_SERVER_TRANSPORT=sse would not be rejected.
        validate_default=True,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--transport",),
            "x-itential-mcp-options": {
                "choices": ("stdio", "http"),
                "metavar": "<value>",
                "type": parse_transport_arg,
            },
        },
    )

    host: str = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_HOST",
        "Address to listen for connections on",
        default=defaults.ITENTIAL_MCP_SERVER_HOST,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--host",),
            "x-itential-mcp-options": {"metavar": "<host>"},
        },
    )

    port: int = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_PORT",
        "Port to listen for connections on",
        default=defaults.ITENTIAL_MCP_SERVER_PORT,
        env_getter=env.getint,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--port",),
            "x-itential-mcp-options": {"metavar": "<port>", "type": int},
        },
    )

    certificate_file: str = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_CERTIFICATE_FILE",
        "Path to the certificate file to use for TLS connections",
        default=defaults.ITENTIAL_MCP_SERVER_CERTIFICATE_FILE,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--certificate-file",),
            "x-itential-mcp-options": {"metavar": "<path>"},
        },
    )

    private_key_file: str = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_PRIVATE_KEY_FILE",
        "path to the private key file to use for TLS connections",
        default=defaults.ITENTIAL_MCP_SERVER_PRIVATE_KEY_FILE,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--private-key-file",),
            "x-itential-mcp-options": {"metavar": "<path>"},
        },
    )

    path: str = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_PATH",
        "URI path used to accept requests from",
        default=defaults.ITENTIAL_MCP_SERVER_PATH,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--path",),
            "x-itential-mcp-options": {"metavar": "<path>"},
        },
    )

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL", "NONE"] = (
        _create_field_with_env(
            "ITENTIAL_MCP_SERVER_LOG_LEVEL",
            "Logging level for verbose output",
            default=defaults.ITENTIAL_MCP_SERVER_LOG_LEVEL,
            json_schema_extra={
                "x-itential-mcp-cli-enabled": True,
                "x-itential-mcp-arguments": ("--log-level",),
                "x-itential-mcp-options": {"metavar": "<level>"},
            },
        )
    )

    include_tags: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_INCLUDE_TAGS",
        "Include tools that match at least on tag",
        default=defaults.ITENTIAL_MCP_SERVER_INCLUDE_TAGS,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--include-tags",),
            "x-itential-mcp-options": {"metavar": "<tags>"},
        },
    )

    exclude_tags: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_EXCLUDE_TAGS",
        "Exclude any tool that matches one of these tags",
        default=defaults.ITENTIAL_MCP_SERVER_EXCLUDE_TAGS,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--exclude-tags",),
            "x-itential-mcp-options": {"metavar": "<tags>"},
        },
    )

    host_origin_protection: Literal["auto", "true", "false"] = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION",
        "Validate Host and Origin headers on the HTTP transport (auto, true, or false)",
        default=defaults.ITENTIAL_MCP_SERVER_HOST_ORIGIN_PROTECTION,
        # Env-derived defaults skip validation unless this is set.
        validate_default=True,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--host-origin-protection",),
            "x-itential-mcp-options": {
                "metavar": "<mode>",
                "choices": ("auto", "true", "false"),
            },
        },
    )

    allowed_hosts: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_ALLOWED_HOSTS",
        "Comma separated Host header values accepted by the HTTP transport",
        default=defaults.ITENTIAL_MCP_SERVER_ALLOWED_HOSTS,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--allowed-hosts",),
            "x-itential-mcp-options": {"metavar": "<hosts>"},
        },
    )

    allowed_origins: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_ALLOWED_ORIGINS",
        "Comma separated Origin header values accepted by the HTTP transport",
        default=defaults.ITENTIAL_MCP_SERVER_ALLOWED_ORIGINS,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--allowed-origins",),
            "x-itential-mcp-options": {"metavar": "<origins>"},
        },
    )

    tools_path: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_TOOLS_PATH",
        "Custom path to load tools from",
        default=defaults.ITENTIAL_MCP_SERVER_TOOLS_PATH,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--tools-path",),
            "x-itential-mcp-options": {"metavar": "<path>"},
        },
    )

    keepalive_interval: int = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_KEEPALIVE_INTERVAL",
        "Keepalive interval in seconds to prevent session timeout (0 = disabled)",
        default=defaults.ITENTIAL_MCP_SERVER_KEEPALIVE_INTERVAL,
        env_getter=env.getint,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--keepalive-interval",),
            "x-itential-mcp-options": {"metavar": "<seconds>", "type": int},
        },
    )

    response_format: Literal["json", "toon"] = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_RESPONSE_FORMAT",
        "Response serialization format (json, toon)",
        default=defaults.ITENTIAL_MCP_SERVER_RESPONSE_FORMAT,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--response-format",),
            "x-itential-mcp-options": {
                "choices": ("json", "toon"),
                "metavar": "<format>",
            },
        },
    )

    test_connection_on_startup: bool = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_TEST_CONNECTION_ON_STARTUP",
        "Test platform connection during server startup",
        default=defaults.ITENTIAL_MCP_SERVER_TEST_CONNECTION_ON_STARTUP,
        env_getter=env.getbool,
    )

    startup_test_timeout: int = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_STARTUP_TEST_TIMEOUT",
        "Timeout for startup connection test in seconds",
        default=defaults.ITENTIAL_MCP_SERVER_STARTUP_TEST_TIMEOUT,
        env_getter=env.getint,
    )

    enable_elicitation: bool = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_ENABLE_ELICITATION",
        "Ask the operator to confirm sensitive tool calls (opt-in)",
        default=defaults.ITENTIAL_MCP_SERVER_ENABLE_ELICITATION,
        env_getter=env.getbool,
    )

    @field_validator("host_origin_protection", mode="before")
    @classmethod
    def _validate_host_origin_protection(cls, v: Any) -> Any:
        """Normalize and validate the Host/Origin protection mode.

        Args:
            v: The configured value (case-insensitive string or bool).

        Returns:
            One of ``auto``, ``true`` or ``false``.

        Raises:
            ValueError: If the value is not auto, true or false.
        """
        if isinstance(v, bool):
            return "true" if v else "false"
        normalized = str(v).strip().lower()
        if normalized not in ("auto", "true", "false"):
            raise ValueError(
                f"Invalid host_origin_protection '{v}': must be one of "
                "auto, true, false"
            )
        return normalized

    @field_validator("transport", mode="before")
    @classmethod
    def _validate_transport(cls, v: Any) -> Any:
        """Reject the removed ``sse`` transport with an actionable message.

        Args:
            v: The transport value to validate.

        Returns:
            The value unchanged when it is not ``sse``.

        Raises:
            ValueError: If the transport is ``sse``.
        """
        return validate_transport(v)


@dataclass(frozen=True)
class AuthConfig:
    """Authentication configuration for the MCP server.

    Supports multiple authentication providers including JWT and OAuth Proxy.
    The "oauth" type (full OAuth authorization server mode) is accepted here
    for backward compatibility but always raises ConfigurationException at
    startup -- dynamic client registration cannot be persisted without a
    real storage backend. Use "oauth_proxy" for IdP-backed OAuth instead.
    """

    type: Literal["none", "jwt", "oauth", "oauth_proxy"] = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_TYPE",
        "Authentication provider type used to secure the MCP server. Note: "
        "'oauth' (full authorization server mode) is not currently supported "
        "and always raises ConfigurationException at startup; use "
        "'oauth_proxy' instead.",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_TYPE,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-type",),
            "x-itential-mcp-options": {
                "choices": ("none", "jwt", "oauth", "oauth_proxy"),
                "metavar": "<type>",
            },
        },
    )

    jwks_uri: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_JWKS_URI",
        "JWKS URI used to dynamically fetch signing keys for JWT validation",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_JWKS_URI,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-jwks-uri",),
            "x-itential-mcp-options": {"metavar": "<url>"},
        },
    )

    public_key: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_PUBLIC_KEY",
        "Static PEM encoded public key or shared secret for JWT validation",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_PUBLIC_KEY,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-public-key",),
            "x-itential-mcp-options": {"metavar": "<value>"},
        },
    )

    issuer: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_ISSUER",
        "Expected JWT issuer claim (iss)",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_ISSUER,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-issuer",),
            "x-itential-mcp-options": {"metavar": "<issuer>"},
        },
    )

    audience: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_AUDIENCE",
        "Expected JWT audience claims (comma separated for multiple values)",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_AUDIENCE,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-audience",),
            "x-itential-mcp-options": {"metavar": "<audience>"},
        },
    )

    algorithm: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_ALGORITHM",
        "Expected JWT signing algorithm (e.g., RS256, HS256)",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_ALGORITHM,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-algorithm",),
            "x-itential-mcp-options": {"metavar": "<algorithm>"},
        },
    )

    required_scopes: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_REQUIRED_SCOPES",
        "Comma separated list of scopes required on every JWT",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_REQUIRED_SCOPES,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-required-scopes",),
            "x-itential-mcp-options": {"metavar": "<scopes>"},
        },
    )

    oauth_client_id: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_CLIENT_ID",
        "OAuth client ID for authentication",
        default=defaults.ITENTIAL_MCP_SERVER_AUTH_OAUTH_CLIENT_ID,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-client-id",),
            "x-itential-mcp-options": {"metavar": "<client_id>"},
        },
    )

    oauth_client_secret: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_CLIENT_SECRET",
        "OAuth client secret for authentication",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-client-secret",),
            "x-itential-mcp-options": {"metavar": "<client_secret>"},
        },
    )

    oauth_authorization_url: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_AUTHORIZATION_URL",
        "OAuth authorization endpoint URL",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-authorization-url",),
            "x-itential-mcp-options": {"metavar": "<url>"},
        },
    )

    oauth_token_url: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_TOKEN_URL",
        "OAuth token endpoint URL",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-token-url",),
            "x-itential-mcp-options": {"metavar": "<url>"},
        },
    )

    oauth_userinfo_url: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_USERINFO_URL",
        "OAuth userinfo endpoint URL",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-userinfo-url",),
            "x-itential-mcp-options": {"metavar": "<url>"},
        },
    )

    oauth_scopes: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_SCOPES",
        "OAuth scopes to request (space or comma separated)",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-scopes",),
            "x-itential-mcp-options": {"metavar": "<scopes>"},
        },
    )

    oauth_redirect_uri: str | None = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_REDIRECT_URI",
        "OAuth redirect URI for callback",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-redirect-uri",),
            "x-itential-mcp-options": {"metavar": "<uri>"},
        },
    )

    oauth_provider_type: (
        Literal["generic", "google", "azure", "auth0", "github", "okta"] | None
    ) = _create_field_with_env(
        "ITENTIAL_MCP_SERVER_AUTH_OAUTH_PROVIDER_TYPE",
        "OAuth provider type for predefined configurations",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--auth-oauth-provider-type",),
            "x-itential-mcp-options": {
                "choices": ("generic", "google", "azure", "auth0", "github", "okta"),
                "metavar": "<type>",
            },
        },
    )


@dataclass(frozen=True)
class PlatformConfig:
    """Platform configuration for connecting to Itential Platform.

    Controls connection settings, authentication, and communication parameters
    for the Itential Platform API client.
    """

    host: str = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_HOST",
        "The host addres of the Itential Platform server",
        default=defaults.ITENTIAL_MCP_PLATFORM_HOST,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-host",),
            "x-itential-mcp-options": {"metavar": "<host>"},
        },
    )

    port: int = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_PORT",
        "The port to use when connecting to Itential Platform",
        default=defaults.ITENTIAL_MCP_PLATFORM_PORT,
        env_getter=env.getint,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-port",),
            "x-itential-mcp-options": {"metavar": "<port>", "type": int},
        },
    )

    disable_tls: bool = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_DISABLE_TLS",
        "Disable using TLS to connect to the server",
        default=defaults.ITENTIAL_MCP_PLATFORM_DISABLE_TLS,
        env_getter=env.getbool,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-disable-tls",),
            "x-itential-mcp-options": {"action": "store_true"},
        },
    )

    disable_verify: bool = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_DISABLE_VERIFY",
        "Disable certificate verification",
        default=defaults.ITENTIAL_MCP_PLATFORM_DISABLE_VERIFY,
        env_getter=env.getbool,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-disable-verify",),
            "x-itential-mcp-options": {"action": "store_true"},
        },
    )

    user: str = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_USER",
        "Username to use when authenticating to the server",
        default=defaults.ITENTIAL_MCP_PLATFORM_USER,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-user",),
            "x-itential-mcp-options": {"metavar": "<user>"},
        },
    )

    password: str = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_PASSWORD",
        "Password to use when authenticating to the server",
        default=defaults.ITENTIAL_MCP_PLATFORM_PASSWORD,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-password",),
            "x-itential-mcp-options": {"metavar": "<password>"},
        },
    )

    client_id: str | None = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_CLIENT_ID",
        "Client ID to use when authenticating using OAuth",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-client-id",),
            "x-itential-mcp-options": {"metavar": "<client_id>"},
        },
    )

    client_secret: str | None = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_CLIENT_SECRET",
        "Client secret to use when authenticating using OAuth",
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-client-secret",),
            "x-itential-mcp-options": {"metavar": "<client_secret>"},
        },
    )

    timeout: int = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_TIMEOUT",
        "Sets the timeout in seconds when communciating with the server",
        default=defaults.ITENTIAL_MCP_PLATFORM_TIMEOUT,
        env_getter=env.getint,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-timeout",),
            "x-itential-mcp-options": {"metavar": "<secs>"},
        },
    )

    ttl: int = _create_field_with_env(
        "ITENTIAL_MCP_PLATFORM_TTL",
        "Authentication TTL in seconds before forcing reauthentication (0 = disabled)",
        default=defaults.ITENTIAL_MCP_PLATFORM_TTL,
        env_getter=env.getint,
        json_schema_extra={
            "x-itential-mcp-cli-enabled": True,
            "x-itential-mcp-arguments": ("--platform-ttl",),
            "x-itential-mcp-options": {"metavar": "<secs>", "type": int},
        },
    )

    @field_validator("port")
    @classmethod
    def _validate_port(cls, v: int) -> int:
        """Validate that port is in the valid TCP port range.

        Args:
            v: The port number to validate.

        Returns:
            The validated port number.

        Raises:
            ValueError: If the port is not in the range 1-65535.
        """
        return validate_port(v)

    @field_validator("host")
    @classmethod
    def _validate_host(cls, v: str) -> str:
        """Validate that host is a valid hostname or IP address.

        Args:
            v: The host string to validate.

        Returns:
            The validated host string.

        Raises:
            ValueError: If the host is invalid.
        """
        return validate_host(v)


@dataclass(frozen=True)
class TelemetryConfig:
    """OpenTelemetry tracing configuration (opt-in).

    Tracing is off unless ``enabled`` is true. Fields left unset (None)
    defer to the standard ``OTEL_*`` environment variables, so operators
    can use either vocabulary; explicit values here win over ``OTEL_*``.
    The ``headers`` value is a secret (it usually carries a collector API
    key) and is therefore excluded from the dataclass repr.
    """

    enabled: bool = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_ENABLED",
        "Export FastMCP-native OpenTelemetry traces (opt-in)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_ENABLED,
        env_getter=env.getbool,
    )

    mode: Literal["native", "propagation_only", "off"] = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_MODE",
        "FastMCP telemetry mode applied when telemetry is enabled",
        default=defaults.ITENTIAL_MCP_TELEMETRY_MODE,
        validate_default=True,
    )

    endpoint: str | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_ENDPOINT",
        "OTLP collector endpoint (falls back to OTEL_EXPORTER_OTLP_* env vars)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_ENDPOINT,
    )

    protocol: Literal["http/protobuf", "grpc"] | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_PROTOCOL",
        "OTLP protocol: http/protobuf or grpc (falls back to "
        "OTEL_EXPORTER_OTLP_PROTOCOL, then http/protobuf)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_PROTOCOL,
        validate_default=True,
    )

    headers: str | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_HEADERS",
        "OTLP request headers as comma separated key=value pairs (secret)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_HEADERS,
        repr=False,
    )

    service_name: str | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_SERVICE_NAME",
        "service.name resource attribute (falls back to OTEL_SERVICE_NAME, "
        "then itential-mcp)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_SERVICE_NAME,
    )

    sampling_ratio: float | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_SAMPLING_RATIO",
        "Trace sampling ratio between 0 and 1 (falls back to "
        "OTEL_TRACES_SAMPLER_ARG, then 1.0)",
        default=defaults.ITENTIAL_MCP_TELEMETRY_SAMPLING_RATIO,
        env_getter=env.getfloat,
        validate_default=True,
    )

    resource_attributes: str | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_RESOURCE_ATTRIBUTES",
        "Additional resource attributes as comma separated key=value pairs",
        default=defaults.ITENTIAL_MCP_TELEMETRY_RESOURCE_ATTRIBUTES,
    )

    insecure: bool = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_INSECURE",
        "Connect to a gRPC collector without TLS",
        default=defaults.ITENTIAL_MCP_TELEMETRY_INSECURE,
        env_getter=env.getbool,
    )

    certificate_file: str | None = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_CERTIFICATE_FILE",
        "Path to a CA certificate bundle used to verify the collector",
        default=defaults.ITENTIAL_MCP_TELEMETRY_CERTIFICATE_FILE,
    )

    shutdown_timeout: float = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_SHUTDOWN_TIMEOUT",
        "Maximum seconds to spend flushing pending spans at server exit",
        default=defaults.ITENTIAL_MCP_TELEMETRY_SHUTDOWN_TIMEOUT,
        env_getter=env.getfloat,
        validate_default=True,
    )

    redact_exceptions: bool = _create_field_with_env(
        "ITENTIAL_MCP_TELEMETRY_REDACT_EXCEPTIONS",
        "Remove exception messages, stack traces and span status text from "
        "exported spans",
        default=defaults.ITENTIAL_MCP_TELEMETRY_REDACT_EXCEPTIONS,
        env_getter=env.getbool,
    )

    @field_validator("shutdown_timeout")
    @classmethod
    def _validate_shutdown_timeout(cls, v: float) -> float:
        """Validate that the shutdown timeout is positive.

        Args:
            v: The timeout in seconds.

        Returns:
            The validated timeout.

        Raises:
            ValueError: If the timeout is not greater than zero.
        """
        if v <= 0:
            raise ValueError("shutdown_timeout must be greater than 0")
        return v

    @field_validator("sampling_ratio")
    @classmethod
    def _validate_sampling_ratio(cls, v: float | None) -> float | None:
        """Validate that the sampling ratio is within 0..1.

        Args:
            v: The sampling ratio to validate, or None if unset.

        Returns:
            The validated sampling ratio.

        Raises:
            ValueError: If the ratio is outside the range 0.0-1.0.
        """
        if v is not None and not 0.0 <= v <= 1.0:
            raise ValueError("sampling_ratio must be between 0.0 and 1.0")
        return v


@dataclass(frozen=True)
class Config:
    """Complete configuration for the Itential MCP Server.

    This is the root configuration object that aggregates all configuration
    sections and provides convenient property accessors for downstream
    consumers.
    """

    server: ServerConfig = Field(default_factory=ServerConfig)
    auth: AuthConfig = Field(default_factory=AuthConfig)
    platform: PlatformConfig = Field(default_factory=PlatformConfig)
    telemetry: TelemetryConfig = Field(default_factory=TelemetryConfig)
    tools: list[Tool] = Field(
        description="List of Itential Platform assets to be exposed as tools",
        default_factory=list,
    )
