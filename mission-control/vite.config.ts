import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The NightShift service serves dist/ itself (same origin as the API, so no CORS).
// `npm run dev` proxies /v2 and /auth to a running service on 8766 for development.
export default defineConfig({
  plugins: [react()],
  base: '/',
  build: { outDir: 'dist', sourcemap: false, chunkSizeWarningLimit: 800 },
  server: { port: 5174, proxy: { '/v2': 'http://127.0.0.1:8766', '/auth': 'http://127.0.0.1:8766' } },
});
