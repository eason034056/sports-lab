import type { NextConfig } from "next";

const nextConfig: NextConfig = {
  output: "export",
  images: { unoptimized: true },
  trailingSlash: true,
  reactStrictMode: true,
  // Next inlines only defined variables. An undefined flag would stay a runtime
  // check, and the sample fixtures would ship in the production bundle.
  env: { NEXT_PUBLIC_SAMPLE_DATA: process.env.NEXT_PUBLIC_SAMPLE_DATA ?? "" },
};

export default nextConfig;
