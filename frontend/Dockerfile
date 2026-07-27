# syntax=docker/dockerfile:1.7
# ==============================================================================
# AstraSocial frontend (Next.js 15, standalone output)
# ------------------------------------------------------------------------------
# Three stages. The important one is the last: Next's `output: "standalone"` traces the
# modules the server actually imports, so the runtime image ships those instead of the
# whole node_modules tree — roughly 180 MB rather than 1.2 GB.
# ==============================================================================

FROM node:22-alpine AS deps
WORKDIR /app
# Only the manifests, so the install layer caches on dependency changes alone.
COPY package.json package-lock.json* ./
# `npm ci` when there is a lockfile (reproducible), `npm install` when there is not.
RUN --mount=type=cache,target=/root/.npm \
    if [ -f package-lock.json ]; then npm ci; else npm install; fi

# ------------------------------------------------------------------------------
FROM node:22-alpine AS builder
WORKDIR /app
COPY --from=deps /app/node_modules ./node_modules
COPY . .

# Baked in at build time: NEXT_PUBLIC_* values are inlined into the client bundle, so
# they must be present now rather than at runtime.
ARG NEXT_PUBLIC_API_BASE=http://localhost:8000/api/v1
ENV NEXT_PUBLIC_API_BASE=$NEXT_PUBLIC_API_BASE
ENV NEXT_TELEMETRY_DISABLED=1

RUN npm run build

# ------------------------------------------------------------------------------
FROM node:22-alpine AS runtime
WORKDIR /app

ENV NODE_ENV=production \
    NEXT_TELEMETRY_DISABLED=1 \
    PORT=3000 \
    HOSTNAME=0.0.0.0

RUN apk add --no-cache curl && \
    addgroup -g 10001 -S astra && \
    adduser -S -u 10001 -G astra astra

# `standalone` contains a minimal server.js plus only the traced dependencies.
COPY --from=builder --chown=astra:astra /app/.next/standalone ./
COPY --from=builder --chown=astra:astra /app/.next/static ./.next/static
COPY --from=builder --chown=astra:astra /app/public ./public

USER astra
EXPOSE 3000

HEALTHCHECK --interval=30s --timeout=5s --start-period=20s --retries=3 \
  CMD curl -fsS http://localhost:3000/ || exit 1

CMD ["node", "server.js"]
