/// <reference types="vitest/config" />
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [react()],
  server: {
    port: 5174,
    // Dev-only proxy so application code never hardcodes the backend's
    // origin (see src/api/client.ts, which only ever calls the relative
    // "/api" path) -- matches backend/run.py's own fixed dev port
    // (10010). A real deployment maps /api via its own reverse proxy.
    proxy: {
      "/api": {
        target: "http://127.0.0.1:10010",
        changeOrigin: true,
      },
    },
  },
  test: {
    globals: true,
    environment: "jsdom",
    setupFiles: "./src/setupTests.ts",
  },
});
