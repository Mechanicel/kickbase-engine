import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

// In dev, forward /api to a locally running `kb api`.
export default defineConfig({
  plugins: [react()],
  server: { proxy: { "/api": "http://localhost:8000" } },
});
