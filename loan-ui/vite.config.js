import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The UI always calls /api/*; Vite forwards it to origination-svc.
// ORIGINATION_URL lets docker-compose point at the service container instead of localhost.
const target = process.env.ORIGINATION_URL || 'http://localhost:8000';
const proxy = { '/api': { target, changeOrigin: true, rewrite: (p) => p.replace(/^\/api/, '') } };

export default defineConfig({
  plugins: [react()],
  server: { port: 5173, strictPort: true, proxy },
  preview: { port: 4173, strictPort: true, proxy },
});
