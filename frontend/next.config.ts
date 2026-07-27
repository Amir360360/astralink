import type { NextConfig } from "next";

const config: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  // Standalone output bundles only the files the server actually needs, which takes the
  // production image from ~1 GB of node_modules to a few hundred megabytes.
  output: "standalone",
  compress: true,

  experimental: {
    // Import only the icons/components actually used rather than whole barrel files.
    optimizePackageImports: ["framer-motion", "@tanstack/react-query"],
  },

  images: {
    // Media is already transcoded to WebP with multiple renditions by the backend
    // pipeline, so Next's optimiser would be a second, redundant resize.
    unoptimized: true,
    remotePatterns: [
      { protocol: "http", hostname: "localhost" },
      { protocol: "https", hostname: "**" },
    ],
  },

  async headers() {
    return [
      {
        source: "/(.*)",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "X-Frame-Options", value: "DENY" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          {
            key: "Permissions-Policy",
            value: "camera=(self), microphone=(self), geolocation=(self), payment=()",
          },
        ],
      },
      {
        // The service worker must never be cached, or a stale one pins users to an old
        // build indefinitely.
        source: "/sw.js",
        headers: [{ key: "Cache-Control", value: "no-cache, no-store, must-revalidate" }],
      },
      {
        source: "/fonts/(.*)",
        headers: [{ key: "Cache-Control", value: "public, max-age=31536000, immutable" }],
      },
    ];
  },
};

export default config;
