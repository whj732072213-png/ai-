import { fileURLToPath, URL } from "node:url";

import vue from "@vitejs/plugin-vue";
import { defineConfig } from "vite";

export default defineConfig({
  plugins: [vue()],
  resolve: {
    alias: {
      "@": fileURLToPath(new URL("./src", import.meta.url)),
    },
  },
  build: {
    // 剩余超限仅剩 element-plus vendor 分包（948KB/gzip 306KB，本地单端口服务可接受；
    // 进一步缩小需按需引入组件，收益有限）
    chunkSizeWarningLimit: 1100,
    rollupOptions: {
      output: {
        // 分包：Vue 生态与 Element Plus 拆为独立 chunk，业务主包从 1.07MB 降至 ~7KB，
        // 改业务代码不再使 vendor 缓存失效
        manualChunks: {
          "vendor-vue": ["vue", "vue-router"],
          "vendor-element": ["element-plus", "@element-plus/icons-vue"],
        },
      },
    },
  },
  server: {
    port: 5173,
    proxy: {
      "/api": {
        target: "http://127.0.0.1:8000",
        changeOrigin: true,
      },
    },
  },
});
