import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
import tailwindcss from "@tailwindcss/vite";

export default defineConfig({
  plugins: [react(), tailwindcss()],
  build: {
    outDir: "../abogen/adapters/http/static",
    emptyOutDir: true,
    chunkSizeWarningLimit: 1200,
    rollupOptions: {
      output: {
        manualChunks(id) {
          if (/node_modules[\\/](epubjs|jszip)[\\/]/.test(id)) {
            return "reader-epub";
          }
          if (
            /node_modules[\\/](react|react-dom|react-router|react-router-dom|scheduler|@tanstack)[\\/]/.test(
              id,
            )
          ) {
            return "react-vendor";
          }
          if (/node_modules[\\/]lucide-react[\\/]/.test(id)) {
            return "icons";
          }
          return undefined;
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8808",
        changeOrigin: true,
      },
    },
  },
});
