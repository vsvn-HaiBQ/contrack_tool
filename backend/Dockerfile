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

COPY frontend/package.json frontend/package-lock.json ./frontend/
RUN npm ci --prefix frontend

COPY frontend ./frontend
COPY local-server ./local-server
COPY build ./build
RUN npm run build --prefix frontend && node local-server/scripts/build.cjs

FROM python:3.12-slim

WORKDIR /app
ARG CONTRACK_SWITCH_SSH=false

COPY backend/requirements.txt ./requirements.txt
RUN apt-get update \
    && apt-get install -y --no-install-recommends git \
    && if [ "$CONTRACK_SWITCH_SSH" = "true" ]; then apt-get install -y --no-install-recommends openssh-client sshpass; fi \
    && rm -rf /var/lib/apt/lists/*
RUN pip install --no-cache-dir -r requirements.txt

COPY backend/app ./app
COPY sql ./sql
COPY --from=assets /src/build_output/web ./frontend_dist
COPY --from=assets /src/build_output/releases/local-server ./local_server_releases

CMD ["uvicorn", "app.main:app", "--host", "0.0.0.0", "--port", "8009"]
