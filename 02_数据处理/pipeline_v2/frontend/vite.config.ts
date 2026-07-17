import { defineConfig } from 'vite'
import vue from '@vitejs/plugin-vue'

// https://vite.dev/config/
export default defineConfig({
  plugins: [vue()],
  server: {
    port: 5173,
    strictPort: true, // 端口固定，跟后端 CORS allow_origins 里写死的 5173 对齐
  },
})
