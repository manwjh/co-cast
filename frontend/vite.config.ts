import { fileURLToPath, URL } from 'node:url'
import vue from '@vitejs/plugin-vue'
import { defineConfig } from 'vite'

// 三页 MPA：studio.html、console.html、observe.html（由后端 server.py 按路由提供；
// 仓库没有 index.html，dev 根路径 / 是 404，请直接开 /studio.html）。
// 开发代理：把后端专属前缀打到 127.0.0.1:8765（aiohttp 单进程），
// 前端静态资源仍由 Vite 自己服务。
export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      '@': fileURLToPath(new URL('./src', import.meta.url)),
    },
  },
  build: {
    rolldownOptions: {
      input: {
        console: fileURLToPath(new URL('./console.html', import.meta.url)),
        observe: fileURLToPath(new URL('./observe.html', import.meta.url)),
        studio: fileURLToPath(new URL('./studio.html', import.meta.url)),
      },
      output: {
        codeSplitting: {
          groups: [
            { name: 'three', test: /node_modules[\\/]three/, maxSize: 420_000 },
          ],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      // 语音 WebSocket 通道
      '/ws': { target: 'ws://127.0.0.1:8765', ws: true },
      // 后端 API 统一以 __ 开头（/__state /__events /__prep ...）
      '/__': 'http://127.0.0.1:8765',
      // 上传 / 媒体文件
      '/media': 'http://127.0.0.1:8765',
      // 后端静态资源
      '/static': 'http://127.0.0.1:8765',
    },
  },
})
