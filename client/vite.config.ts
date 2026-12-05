import path from "path"
import react from "@vitejs/plugin-react"
import { lingui } from "@lingui/vite-plugin"
import { defineConfig } from "vite"

const mode = process.env.ENV_FLAG;
const chatHost = process.env.CHAT_SERVICE_NAME || "chat-service";
const knowledgeHost = process.env.KNOWLEDGE_SERVICE_NAME || "knowledge-service";
const realtimeHost = process.env.REALTIME_SERVICE_NAME || "realtime-service";

let URL = "";
let CHAT_URL = "";
let KNOWLEDGE_URL = "";
let REALTIME_URL = "";

if (mode === 'docker') {
  CHAT_URL = 'http://' + chatHost + ':8000'
  URL = CHAT_URL
  KNOWLEDGE_URL = 'http://' + knowledgeHost + ':8000'
  REALTIME_URL = 'http://' + realtimeHost + ':8000'
}
else{
  CHAT_URL = 'http://127.0.0.1:8001'
  URL = CHAT_URL
  KNOWLEDGE_URL = 'http://127.0.0.1:8002'
  REALTIME_URL = 'http://127.0.0.1:8007'
}
 
export default defineConfig({
  plugins: [
    react({
      babel: {
        plugins: ["@lingui/babel-plugin-lingui-macro"],
      },
    }),
    lingui(),
  ],
  resolve: {
    alias: {
      "@": path.resolve(__dirname, "./src"),
    },
  },
  server: {
    allowedHosts: ["askme.local", "askme.local"],
    proxy: {
      '/api/general/v0/chats': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/general/v0/user_token': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/hitl': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/general/v0/settings': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/login': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/logout': {
        target: CHAT_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/general/v0/docs': {
        target: KNOWLEDGE_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api/general/v0/retrieve': {
        target: KNOWLEDGE_URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/api': {
        target: URL,
        changeOrigin: true,
        rewrite: (path) => path.replace(/^\/api/, '')
      },
      '/socket.io': {
        target: REALTIME_URL,
        changeOrigin: true,
        ws: true
      }
    }
  }
})
