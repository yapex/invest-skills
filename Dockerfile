# syntax=docker/dockerfile:1

FROM node:22-bookworm-slim AS node-stage
ARG NPM_REGISTRY=""
RUN mkdir -p /opt/westock \
 && if [ -n "$NPM_REGISTRY" ]; then \
      npm install --prefix /opt/westock --no-audit --no-fund --registry="$NPM_REGISTRY" westock-data-skillhub@1.0.5; \
    else \
      npm install --prefix /opt/westock --no-audit --no-fund westock-data-skillhub@1.0.5; \
    fi \
 && test -x /opt/westock/node_modules/.bin/westock-data-skillhub

FROM python:3.10-slim-bookworm AS runtime
ARG PIP_INDEX_URL=""
ARG UV_DEFAULT_INDEX=""

RUN apt-get update \
 && apt-get install -y --no-install-recommends \
      ca-certificates \
      tzdata \
      fontconfig \
      fonts-wqy-zenhei \
 && fc-cache -f \
 && rm -rf /var/lib/apt/lists/*

COPY --from=node-stage /usr/local/bin/node /usr/local/bin/node
COPY --from=node-stage /usr/local/lib/node_modules /usr/local/lib/node_modules
COPY --from=node-stage /opt/westock /opt/westock
RUN ln -sf /usr/local/lib/node_modules/npm/bin/npm-cli.js /usr/local/bin/npm \
 && ln -sf /usr/local/lib/node_modules/npm/bin/npx-cli.js /usr/local/bin/npx \
 && node --version \
 && npx --version

# Keep system /usr/local/bin/python3 pure stdlib; isolate uv in its own venv
RUN python3 -m venv /opt/venvs/uv \
 && /opt/venvs/uv/bin/pip install --no-cache-dir ${PIP_INDEX_URL:+-i "$PIP_INDEX_URL"} "uv>=0.6,<1.0" \
 && ln -sf /opt/venvs/uv/bin/uv /usr/local/bin/uv \
 && ln -sf /opt/venvs/uv/bin/uvx /usr/local/bin/uvx

ENV UV_PYTHON_DOWNLOADS=never \
    UV_PYTHON_PREFERENCE=only-system

# Venv 1: core business skills (Python 3.10 + whitelist 5 libs + pytest only)
RUN set -e; \
    IDX="${UV_DEFAULT_INDEX:-$PIP_INDEX_URL}"; \
    if [ -n "$IDX" ]; then export UV_DEFAULT_INDEX="$IDX"; fi; \
    uv venv --python /usr/local/bin/python3 /opt/venvs/core; \
    uv pip install --python /opt/venvs/core/bin/python --no-cache \
      pandas numpy scipy matplotlib openpyxl pytest

# Venv 2: data-pipeline (canonical PyPI uses uv sync --locked; custom mirror exports pinned hashes)
WORKDIR /app
COPY skills/data-pipeline/pyproject.toml skills/data-pipeline/uv.lock /app/skills/data-pipeline/
RUN set -e; \
    IDX="${UV_DEFAULT_INDEX:-$PIP_INDEX_URL}"; \
    if [ -n "$IDX" ]; then \
      uv export --project /app/skills/data-pipeline --frozen --no-emit-project \
        --no-header --no-annotate -o /tmp/pipeline-reqs.txt; \
      uv venv --python /usr/local/bin/python3 /opt/venvs/pipeline; \
      uv pip install --python /opt/venvs/pipeline/bin/python \
        --default-index "$IDX" --require-hashes --no-cache -r /tmp/pipeline-reqs.txt; \
      rm -f /tmp/pipeline-reqs.txt; \
    else \
      UV_PROJECT_ENVIRONMENT=/opt/venvs/pipeline \
        uv sync --project /app/skills/data-pipeline --python /usr/local/bin/python3 --locked --no-install-project --no-cache; \
    fi

COPY . /app
COPY docker/entrypoint.sh /usr/local/bin/invest-entrypoint
RUN chmod 0755 /usr/local/bin/invest-entrypoint \
 && chmod -R a+rX /opt/venvs /opt/westock \
 && mkdir -p /data/ir-materials /data/invest-db /data/cache /app/work \
 && chmod 0777 /data /data/ir-materials /data/invest-db /data/cache /app/work \
 && ln -sfn /app/work /work

ENV TZ=Asia/Shanghai \
    PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    UV_PROJECT_ENVIRONMENT=/opt/venvs/pipeline \
    CORE_PYTHON=/opt/venvs/core/bin/python \
    PIPELINE_PYTHON=/opt/venvs/pipeline/bin/python \
    WESTOCK_CMD=/opt/westock/node_modules/.bin/westock-data-skillhub \
    IR_MATERIALS=/data/ir-materials \
    INVEST_DB_ROOT=/data/invest-db \
    DATA_PIPELINE_CACHE_DIR=/data/cache \
    INVEST_TMP=/app/work/tmp \
    HOME=/data/cache/home \
    MPLCONFIGDIR=/data/cache/matplotlib \
    XDG_CACHE_HOME=/data/cache/xdg \
    UV_CACHE_DIR=/data/cache/uv \
    PATH="/opt/venvs/core/bin:/usr/local/bin:/usr/sbin:/usr/bin:/sbin:/bin"

ENTRYPOINT ["/usr/local/bin/invest-entrypoint"]
CMD ["--help"]
