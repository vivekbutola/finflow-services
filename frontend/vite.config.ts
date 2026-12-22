import { defineConfig } from 'vite'
import react from '@vitejs/plugin-react'

const services = ['auth', 'user', 'wallet', 'transaction', 'payment', 'notification', 'reporting', 'audit']
export default defineConfig({
  plugins: [react()],
  server: {
    port: 3000, strictPort: true,
    proxy: Object.fromEntries(services.map((name, i) => [
      '^/gateway/' + name + '/api/v1/',
      { target: 'http://127.0.0.1:' + (8001 + i), rewrite: (path: string) => path.replace('/gateway/' + name, '') }
    ]))
  }
})
