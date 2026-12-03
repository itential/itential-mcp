# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

"""Span exporter wrapper that strips exception text from exported spans.

A failed tool call records an ``exception`` span event carrying
``exception.message`` and ``exception.stacktrace`` and sets a span status
description, all of which can include Platform URLs, response bodies,
identifiers and local filesystem paths. ``RedactingSpanExporter`` wraps the
configured exporter and removes that text just before export, keeping the
exception type (``exception.type``, ``exception.escaped``), the span status
code and every other attribute.

This module imports the OpenTelemetry SDK at import time. It must only be
imported from the SDK-enabled path of ``configure_tracing``, where the SDK
has already been verified to be installed.

Public API:
    RedactingSpanExporter: SpanExporter wrapper that redacts exception text.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any

from opentelemetry.sdk.trace import Event, ReadableSpan
from opentelemetry.sdk.trace.export import SpanExporter, SpanExportResult
from opentelemetry.trace import Status

__all__ = ("RedactingSpanExporter",)

_EXCEPTION_EVENT = "exception"
_REDACTED_EVENT_ATTRIBUTES = frozenset({"exception.message", "exception.stacktrace"})


def _redact_event(event: Event) -> Event:
    """Return an event with exception message and stacktrace removed.

    Events other than ``exception`` are returned unchanged.

    Args:
        event: The span event to redact.

    Returns:
        The original event, or a new event without the redacted attributes.

    Raises:
        None.
    """
    if event.name != _EXCEPTION_EVENT:
        return event

    attributes = {
        key: value
        for key, value in (event.attributes or {}).items()
        if key not in _REDACTED_EVENT_ATTRIBUTES
    }
    return Event(
        name=event.name,
        attributes=attributes,
        timestamp=event.timestamp,
        limit=None,
    )


def _redact_span(span: ReadableSpan) -> ReadableSpan:
    """Return a copy of a finished span without exception text.

    Ended ``ReadableSpan`` objects are immutable in practice, so a new span
    is built. The status code is preserved and its description cleared.

    Args:
        span: The finished span to redact.

    Returns:
        A new ``ReadableSpan`` with redacted events and status description.

    Raises:
        None.
    """
    status = span.status
    if status.description:
        status = Status(status.status_code)

    return ReadableSpan(
        name=span.name,
        context=span.context,
        parent=span.parent,
        resource=span.resource,
        attributes=span.attributes,
        events=[_redact_event(event) for event in span.events],
        links=span.links,
        kind=span.kind,
        status=status,
        start_time=span.start_time,
        end_time=span.end_time,
        instrumentation_scope=span.instrumentation_scope,
    )


class RedactingSpanExporter(SpanExporter):
    """Wrap a ``SpanExporter`` and strip exception text before export.

    Removes ``exception.message`` and ``exception.stacktrace`` from
    ``exception`` events and clears the span status description. The
    exception type, status code and all other data are exported unchanged.
    """

    def __init__(self, exporter: Any) -> None:
        """Initialize the wrapper.

        Args:
            exporter: The exporter that receives the redacted spans.

        Returns:
            None.

        Raises:
            None.
        """
        self._exporter = exporter

    def export(self, spans: Sequence[ReadableSpan]) -> SpanExportResult:
        """Export spans after removing exception text.

        Args:
            spans: Finished spans to export.

        Returns:
            The result of the wrapped exporter.

        Raises:
            None.
        """
        return self._exporter.export([_redact_span(span) for span in spans])

    def shutdown(self) -> None:
        """Shut down the wrapped exporter.

        Returns:
            None.

        Raises:
            None.
        """
        self._exporter.shutdown()

    def force_flush(self, timeout_millis: int = 30000) -> bool:
        """Flush the wrapped exporter.

        Args:
            timeout_millis: Maximum time to wait, in milliseconds.

        Returns:
            True if the flush succeeded.

        Raises:
            None.
        """
        return self._exporter.force_flush(timeout_millis)
