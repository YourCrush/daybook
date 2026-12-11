import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// The built UI goes into the Python package, so the app runs without Node.
// For development: start the backend with `uv run daybook --browser --port 8765`
// (with DAYBOOK_DEV_TOKEN=dev set), then `npm run dev` here.
export default defineConfig({
  plugins: [react(), tailwindcss()],
  base: "/",
  build: {
    outDir: "../src/daybook/web",
    emptyOutDir: true,
  },
  server: {
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8765",
        headers: { host: "127.0.0.1:8765" },
      },
    },
  },
});
