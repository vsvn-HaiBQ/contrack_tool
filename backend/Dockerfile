FROM node:22-slim AS assets

WORKDIR /src

RUN apt-get update \
    && apt-get install -y --no-install-recommends ca-certificates \
    && rm -rf /var/lib/apt/lists/*
ENV NODE_OPTIONS=--use-openssl-ca
RUN npm config set cafile /etc/ssl/certs/ca-certificates.crt

COPY package.json package-lock.json ./
RUN npm ci --omit=dev
ENV PATH=/src/node_modules/.bin:$PATH

# Optional server-side Codex CLI for Daily Report; the normal image stays lean.
ARG CONTRACK_INSTALL_CODEX=false
ARG CONTRACK_CODEX_VERSION=0.180.0
RUN mkdir -p /opt/contrack-codex \
    && if [ "$CONTRACK_INSTALL_CODEX" = "true" ]; then \
         npm install --prefix /opt/contrack-codex --omit=dev --no-package-lock "@openai/codex@${CONTRACK_CODEX_VERSION}" \
         && cp /usr/local/bin/node /opt/contrack-codex/node; \
       fi

COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN npm ci --prefix frontend

COPY frontend ./frontend
COPY local-server ./local-server
COPY build ./build
RUN npm run build --prefix frontend && node local-server/scripts/build.cjs

FROM python:3.12-slim

WORKDIR /app
ARG CONTRACK_SWITCH_SSH=false
ARG CONTRACK_INSTALL_CODEX=false

COPY backend/requirements.txt ./requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends git ca-certificates \
    && if [ "$CONTRACK_SWITCH_SSH" = "true" ]; then apt-get install -y --no-install-recommends openssh-client sshpass; fi \
    && if [ "$CONTRACK_INSTALL_CODEX" = "true" ]; then apt-get install -y --no-install-recommends libstdc++6 libatomic1; fi \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY sql ./sql
COPY --from=assets /src/build_output/web ./frontend_dist
COPY --from=assets /src/build_output/releases/local-server ./local_server_releases
COPY --from=assets /opt/contrack-codex /opt/contrack-codex
ENV PATH="/opt/contrack-codex:/opt/contrack-codex/node_modules/.bin:$PATH"

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8009"]
