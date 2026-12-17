const nextConfig = {
  reactStrictMode: true,
  compress: true,
  poweredByHeader: false,
  images: {
    unoptimized: true,
  },
  experimental: {
    optimizePackageImports: ['react-window', '@reduxjs/toolkit', 'react-redux'],
  },
};

module.exports = nextConfig;
