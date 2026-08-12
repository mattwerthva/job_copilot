import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

// https://vite.dev/config/
export default defineConfig({
  plugins: [react(), tailwindcss()],
  server: {
    // Non-standard ports so job_copilot coexists with the sibling stacks:
    // property_maintenance (5173/:8000) and job_copilot (5174/:8001).
    port: 5175,
    strictPort: true,
    proxy: {
      // Dev proxy: the browser only ever talks to :5175, so there are no CORS
      // preflights in development. Backend runs on :8002.
      "/api": {
        target: "http://localhost:8002",
        changeOrigin: true,
      },
    },
  },
});
