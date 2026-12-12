import react from '@vitejs/plugin-react'
import { defineConfig } from 'vite'

// 构建产物 web/dist 由 QuantMan 的控制面托管（config.yaml 的 server.frontend_dist 指向这里）。
// 开发期：vite dev 5173 → 控制面 8793（SSE 不缓冲）。
export default defineConfig({
  plugins: [react()],
  server: {
    proxy: {
      '/api': {
        target: 'http://127.0.0.1:8793',
        changeOrigin: true,
        configure: (proxy) => {
          proxy.on('proxyRes', (proxyRes) => {
            if (proxyRes.headers['content-type']?.includes('text/event-stream')) {
              proxyRes.headers['cache-control'] = 'no-cache'
              proxyRes.headers['x-accel-buffering'] = 'no'
            }
          })
        },
      },
    },
  },
})
