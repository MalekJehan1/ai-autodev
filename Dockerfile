# AutoDev with everything a cycle needs: agent CLIs (Codex, opencode, Claude Code)
# and the LMI toolchains (Go, Flutter). Same image locally (Docker Desktop) and on a cloud VM.
FROM python:3.12-slim-bookworm

ARG GO_VERSION=1.27.0
ARG FLUTTER_VERSION=3.41.9
ARG NODE_MAJOR=22
ARG CODEX_VERSION=0.159.2
ARG OPENCODE_VERSION=2.0.11

RUN apt-get update && apt-get install -y --no-install-recommends \
        git curl ca-certificates ripgrep unzip xz-utils zip procps gnupg \
    && curl -fsSL https://deb.nodesource.com/setup_${NODE_MAJOR}.x | bash - \
    && apt-get install -y --no-install-recommends nodejs \
    && rm -rf /var/lib/apt/lists/*

RUN curl -fsSL "https://go.dev/dl/go${GO_VERSION}.linux-amd64.tar.gz" | tar -C /usr/local -xz

RUN npm install -g "@openai/codex@${CODEX_VERSION}" "@opencode/cli@${OPENCODE_VERSION}" \
        @anthropic-ai/claude-code \
    && npm cache clean --force

# Agent CLIs run commands in login shells, where /etc/profile resets PATH.
RUN printf 'export PATH="/opt/flutter/bin:/usr/local/go/bin:$HOME/go/bin:$HOME/.local/bin:$PATH"\nexport PUB_CACHE="$HOME/.pub-cache"\n' \
        > /etc/profile.d/toolchains.sh

# Claude Code refuses --dangerously-skip-permissions as root: run everything as a user.
RUN useradd --create-home --shell /bin/bash autodev \
    && mkdir -p /opt/flutter && chown autodev:autodev /opt/flutter
USER autodev
ENV PATH="/opt/flutter/bin:/usr/local/go/bin:/home/autodev/go/bin:${PATH}" \
    PUB_CACHE=/home/autodev/.pub-cache \
    FLUTTER_SUPPRESS_ANALYTICS=true \
    PYTHONUNBUFFERED=1
RUN git clone --depth 1 --branch "${FLUTTER_VERSION}" https://github.com/flutter/flutter.git /opt/flutter \
    && flutter config --no-analytics --no-cli-animations \
    && flutter precache --no-android --no-ios --no-web --no-linux --no-windows --no-macos \
    && dart --disable-analytics

WORKDIR /srv/ai-autodev
COPY --chown=autodev:autodev requirements.txt .
RUN pip install --no-cache-dir --user -r requirements.txt
COPY --chown=autodev:autodev . .
# Volume mount points must exist here so named volumes inherit the autodev owner.
RUN chmod +x docker/entrypoint.sh && mkdir -p workspace data \
    && mkdir -p /home/autodev/.codex /home/autodev/.local/share/opencode \
       /home/autodev/.pub-cache /home/autodev/go

EXPOSE 8000
HEALTHCHECK --interval=60s --timeout=10s --start-period=60s --retries=3 \
    CMD curl -fsS http://localhost:8000/health || exit 1
ENTRYPOINT ["/srv/ai-autodev/docker/entrypoint.sh"]
CMD ["python", "-m", "uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8000", "--no-access-log"]
