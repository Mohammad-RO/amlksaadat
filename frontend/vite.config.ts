import { fileURLToPath } from "node:url";
import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

const frontend = fileURLToPath(new URL(".", import.meta.url));

export default defineConfig(({ mode }) => {
  const management = mode === "management";
  const proxy = management
    ? { "/api/superadmin": { target: "http://127.0.0.1:8001", changeOrigin: false } }
    : { "/api": "http://127.0.0.1:8000" };

  return {
    root: management ? fileURLToPath(new URL("./management", import.meta.url)) : frontend,
    plugins: [react(), tailwindcss()],
    server: management
      ? { host: "127.0.0.1", port: 5174, strictPort: true, fs: { allow: [frontend] }, proxy }
      : { port: 5173, proxy },
    build: management
      ? { outDir: fileURLToPath(new URL("./dist-management", import.meta.url)), emptyOutDir: true }
      : {},
  };
});
