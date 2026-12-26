import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  experimental: { proxyClientMaxBodySize: "1001mb", proxyTimeout: 600000 },
  async rewrites() {
    const apiBase = process.env.NEXT_PUBLIC_API_BASE_URL;
    if (!apiBase || !/^https?:\/\//.test(apiBase)) return [];
    return [{ source: "/api/wizard/:path*", destination: `${apiBase.replace(/\/$/, "")}/wizard/:path*` }];
  },
  async redirects() {
    return [
      {
        source: "/create_video",
        destination: "/post-wizard",
        permanent: false,
      },
      {
        source: "/voice_cloner",
        destination: "/voice-cloner",
        permanent: false,
      },
    ];
  },
};

export default nextConfig;
