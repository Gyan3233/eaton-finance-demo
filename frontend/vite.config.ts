import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import { viteSingleFile } from "vite-plugin-singlefile";

// Demo builds are a single self-contained index.html (plus snapshot.json in "fetch" mode).
export default defineConfig(() => ({
  base: "./",
  plugins: [react(), ...(process.env.VITE_DEMO ? [viteSingleFile()] : [])],
  server: { port: 5173, proxy: { "/api": process.env.VITE_PROXY_TARGET || "http://localhost:8000" } },
}));
