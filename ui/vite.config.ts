import { defineConfig } from 'vite';
import react from '@vitejs/plugin-react';

// The chat app is loaded by Electron: from the dev server during development,
// from ui/dist/index.html (file://) in production — hence relative asset paths.
export default defineConfig({
  root: __dirname,
  base: './',
  plugins: [react()],
  server: { port: 5173, strictPort: true },
  build: { outDir: 'dist', emptyOutDir: true },
});
