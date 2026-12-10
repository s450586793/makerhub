FROM node:20-slim AS webui-build

WORKDIR /webui
COPY webui/package.json webui/package-lock.json ./
RUN npm ci
COPY webui/ ./
RUN npm run build && npm prune --omit=dev


FROM python:3.12-slim

ARG MAKERHUB_APP_VERSION=""
ENV PYTHONUNBUFFERED=1 \
    MAKERHUB_LIBRARY_DIR=/app/library \
    MAKERHUB_CONFIG_DIR=/app/config \
    MAKERHUB_WEBUI_DIST=/app/webui/dist \
    MAKERHUB_APP_VERSION=${MAKERHUB_APP_VERSION}

WORKDIR /app

RUN apt-get update \
    && apt-get install -y --no-install-recommends \
        curl \
        nodejs \
    && rm -rf /var/lib/apt/lists/*

COPY requirements.txt ./requirements.txt
RUN pip install --no-cache-dir -r requirements.txt \
    && mkdir -p /app/library /app/config

COPY makerhub ./makerhub
COPY scripts ./scripts
COPY VERSION ./VERSION
COPY compose.yaml ./compose.yaml
COPY docker/entrypoint-v1.sh ./docker/entrypoint-v1.sh
COPY --from=webui-build /webui/dist ./webui/dist
COPY --from=webui-build /webui/node_modules ./webui/node_modules
RUN chmod +x /app/docker/entrypoint-v1.sh

EXPOSE 8000
ENTRYPOINT ["/app/docker/entrypoint-v1.sh"]
CMD ["app"]
