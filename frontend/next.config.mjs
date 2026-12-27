import dotenv from 'dotenv';
import { dirname, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';
import withBundleAnalyzer from '@next/bundle-analyzer';
import { buildApiRewrites } from './api-rewrites.mjs';
import { authRouteHeaders } from './auth-headers.mjs';

const frontendRoot = dirname(fileURLToPath(import.meta.url));
dotenv.config({ path: resolve(frontendRoot, '../.env') });

const allowedDevOrigins = (process.env.ALLOWED_DEV_ORIGINS || '')
  .split(',')
  .map((origin) => origin.trim())
  .filter(Boolean);

/** @type {import('next').NextConfig} */
const nextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  output: 'standalone',
  // Cloudflare's edge compresses responses. Next's own gzip streams produced
  // the repeated `MaxListenersExceededWarning: 11 drain listeners added to
  // [Gzip]` on large responses (companies directory, sitemap chunks). Letting
  // the edge compress removes that CPU/memory churn; direct localhost access
  // simply serves uncompressed responses.
  compress: false,
  ...(allowedDevOrigins.length > 0 ? { allowedDevOrigins } : {}),
  experimental: {
    // Resume uploads are server actions (backend accepts 10 MB). The default
    // 1 MB limit returns 413 before the action runs; leave room for multipart
    // overhead.
    serverActions: { bodySizeLimit: '11mb' },
    // proxy.ts runs on every page path, including the POSTs server actions
    // make, and Next buffers those bodies up to this limit (default 10 MiB),
    // silently truncating anything larger. Keep it at the action limit.
    proxyClientMaxBodySize: '11mb',
  },
  turbopack: {
    root: frontendRoot,
  },

  async headers() {
    return authRouteHeaders;
  },

  async rewrites() {
    return {
      // `app/sitemap.ts` uses `generateSitemaps()`, so Next reserves
      // `/sitemap.xml` and serves chunks under `/sitemap/{id}.xml`. Rewrite
      // the conventional root path before filesystem routing so crawlers and
      // agents probing `/sitemap.xml` directly receive the sitemap index.
      beforeFiles: [
        {
          source: '/sitemap.xml',
          destination: '/sitemap-index.xml',
        },
      ],
      afterFiles: buildApiRewrites(process.env.BACKEND_URL),
      fallback: [],
    };
  },
};

export default process.env.ANALYZE === 'true'
  ? withBundleAnalyzer({ enabled: true, openAnalyzer: false })(nextConfig)
  : nextConfig;
