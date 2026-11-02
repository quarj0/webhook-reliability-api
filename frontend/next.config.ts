import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  reactStrictMode: true,
  poweredByHeader: false,
  ...(process.env.HOOKSTRIDE_E2E_MODE === "1"
    ? { allowedDevOrigins: ["127.0.0.1"] } : {}),
};

export default nextConfig;
