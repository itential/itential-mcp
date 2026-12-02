# Copyright (c) 2025 Itential, Inc
# GNU General Public License v3.0+ (see LICENSE or https://www.gnu.org/licenses/gpl-3.0.txt)
# SPDX-License-Identifier: GPL-3.0-or-later

# Create the builder container
FROM ghcr.io/astral-sh/uv:python3.14-bookworm-slim AS builder

# Install the project into `/app`
WORKDIR /app

# Pin the project interpreter to the image's Python (3.14) so uv never uses a
# managed download (the repo's .python-version targets local development) -
# a managed interpreter lives outside the venv and is absent from the runtime stage
ENV UV_PYTHON=3.14
ENV UV_PYTHON_DOWNLOADS=never

# Enable bytecode compilation
ENV UV_COMPILE_BYTECODE=1

# Copy from the cache instead of linking since it's a mounted volume
ENV UV_LINK_MODE=copy

COPY pyproject.toml .
COPY README.md .

# Generate uv lock file
RUN uv lock

# Install the project's dependencies using the lockfile
RUN uv sync --frozen --no-install-project --no-dev --no-editable

# Then, add the rest of the project source code and install it
ADD . /app
RUN uv sync --frozen --no-dev --no-editable

# Create the final container with the application installed
FROM python:3.14-slim

WORKDIR /app

#COPY --from=builder --chown=app:app /app/.venv /app/.venv
COPY --from=builder /app/.venv /app/.venv

# Place executables in the environment at the front of the path
ENV PATH="/app/.venv/bin:$PATH"

ENTRYPOINT ["itential-mcp", "run"]
