import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// dev server forwards /api to Django
export default defineConfig({
  plugins: [react()],
  build: {
    rollupOptions: {
      output: { manualChunks: { graph: ["react-force-graph-2d"], markdown: ["react-markdown", "remark-gfm"] } },
    },
  },
  server: {
    port: 5173,
    proxy: { "/api": { target: process.env.VITE_API_PROXY || "http://localhost:8000", changeOrigin: true } },
  },
});
