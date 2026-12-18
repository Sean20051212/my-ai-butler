import { resolve } from 'node:path';
import { defineConfig, loadEnv, type Plugin } from 'vite';
import react from '@vitejs/plugin-react';

// Content-Security-Policy for the built app (not the dev server, whose hot
// reload needs inline scripts). Only our own files may run or load, images
// can't come from the web, and the only network peer is the local backend.
function csp(apiBase: string): Plugin {
  const api = new URL(apiBase);
  const ws = `${api.protocol === 'https:' ? 'wss' : 'ws'}://${api.host}`;
  const policy = [
    "default-src 'self'",
    "script-src 'self'",
    "style-src 'self' 'unsafe-inline'",
    // blob: only for files the app itself fetched with the token (persona
    // pictures, Live2D model files: the engine reads those with XHR / fetch)
    "img-src 'self' data: blob:",
    "font-src 'self' data:",
    // blob: only for speech the app fetched with the token (POST /tts)
    "media-src blob:",
    `connect-src ${api.origin} ${ws} blob:`,
    "object-src 'none'",
    "base-uri 'none'",
    "form-action 'none'",
    "frame-src 'none'",
  ].join('; ');
  return {
    name: 'butler-csp',
    apply: 'build',
    transformIndexHtml: (html) =>
      html.replace('<head>', `<head>\n    <meta http-equiv="Content-Security-Policy" content="${policy}" />`),
  };
}

// The chat app is loaded by Electron: from the dev server during development,
// from ui/dist/index.html (file://) in production — hence relative asset paths.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, __dirname, 'VITE_');
  return {
    root: __dirname,
    base: './',
    // vendor/ is served as is: the Live2D runtime (vendor/live2d/, shared with the old pet window).
    publicDir: resolve(__dirname, '../vendor'),
    plugins: [react(), csp(env.VITE_API_BASE || 'http://127.0.0.1:8000')],
    server: { port: 5173, strictPort: true },
    build: { outDir: 'dist', emptyOutDir: true },
  };
});
