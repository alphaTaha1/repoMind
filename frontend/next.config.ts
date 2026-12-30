import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  // Prevents Next.js from guessing the root from lockfiles in parent folders.
  turbopack: { root: import.meta.dirname },
};

export default nextConfig;
