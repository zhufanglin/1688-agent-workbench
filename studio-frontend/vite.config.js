import {defineConfig} from 'vite';
import react from '@vitejs/plugin-react';
// 并入工作台后：挂在 `/studio` 下（原来是独立部署、占 8142 端口、根路径）。
// `base` 决定资源与 `import.meta.env.BASE_URL`（api.js 用它拼接口地址）。
// 改挂载前缀只需要改这一行。
export default defineConfig({
  plugins:[react()],
  base:'/studio/',
  server:{proxy:{'/studio/api':'http://127.0.0.1:8131','/studio/examples':'http://127.0.0.1:8131'}},
  build:{sourcemap:false},
});
