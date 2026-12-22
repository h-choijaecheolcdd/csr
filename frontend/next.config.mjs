export default {
  output: 'standalone',
  agentRules: false,
  experimental: {agentUpgrade: false},
  poweredByHeader: false,
  async rewrites() {
    if (process.env.NODE_ENV !== 'development') return []
    const backend = new URL(process.env.CSR_API_URL || 'http://127.0.0.1:8001')
    return [{source: '/api/:path*', destination: backend.origin + '/api/:path*'}]
  },
}
