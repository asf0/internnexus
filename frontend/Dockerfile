# Frontend Dockerfile
ARG NODE_IMAGE=node:26.13.1-slim@sha256:e6bedef217677b276c591795e169840edd9096dbf13f29df8ef8d1856b8820bc
FROM ${NODE_IMAGE} AS base

RUN npm install --global pnpm@12.21.0

WORKDIR /app

# Build arguments (must be passed at build time)
ARG BACKEND_URL
RUN test -n "$BACKEND_URL" || (echo "BACKEND_URL is required" && exit 1)
ARG NEXT_PUBLIC_BASE_URL
RUN test -n "$NEXT_PUBLIC_BASE_URL" || (echo "NEXT_PUBLIC_BASE_URL is required" && exit 1)

# Set as environment variables for the build
ENV BACKEND_URL=$BACKEND_URL
ENV NEXT_PUBLIC_BASE_URL=$NEXT_PUBLIC_BASE_URL

# Copy package files
COPY package.json pnpm-lock.yaml pnpm-workspace.yaml ./

# Install dependencies
RUN pnpm install --frozen-lockfile

# Copy application code
COPY . .

# Build the application
RUN pnpm run build

# Create public directory placeholder if it doesn't exist
RUN mkdir -p /app/public

# Nothing that ships may be group/world writable (the production stage copies
# these files as root, without --chown, so the runtime user cannot edit them).
RUN chmod -R go-w /app/.next/standalone /app/.next/static /app/public

# Production stage with standalone output
# Use Node.js slim image since standalone output requires Node.js runtime
FROM ${NODE_IMAGE} AS production

WORKDIR /app

# The compose health check runs every 30s. Using curl avoids spawning a full
# Node runtime (and its ~40 MB RSS) just to make one HTTP request.
RUN apt-get update \
    && apt-get install -y --no-install-recommends curl \
    && rm -rf /var/lib/apt/lists/*

# Copy standalone output (created by next build with output: 'standalone').
# Deliberately no --chown: server.js, node_modules, manifests, chunks and the
# static assets are root-owned and not writable by the runtime user `node`.
COPY --from=base /app/.next/standalone ./
COPY --from=base /app/.next/static ./.next/static
COPY --from=base /app/public ./public

# The only places Next.js writes at runtime (deploy/compose.prod.yml keeps the
# root filesystem writable for this): .next/cache (fetch data cache, optimized
# images) and .next/server/route-cache (regenerated ISR pages and route
# handlers, e.g. robots.txt). The prerendered output shipped in
# .next/server/app is only read. Verified by running the image: nothing else
# is written.
RUN mkdir -p .next/cache .next/server/route-cache \
    && chown node:node .next/cache .next/server/route-cache

USER node

# Expose port
EXPOSE 3000

# Run the standalone server
CMD ["node", "server.js"]

# Keep the per-commit revision out of RUN cache keys.
ARG VCS_REF=unknown
LABEL org.opencontainers.image.revision=$VCS_REF
