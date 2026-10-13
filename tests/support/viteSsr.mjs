/**
 * 测试里共用**一个** Vite SSR 服务。
 *
 * ★ 为什么需要这个（2026-09-18 实测，不是猜的）：
 *   `createServer()` 本身只要 ~1 秒，但**第一次 `ssrLoadModule()` 要 ~50 秒**
 *   （就是组件图的首次转换：实测 46~59 秒，与 `optimizeDeps` 怎么配无关 ——
 *   加上 `noDiscovery` 反而更慢）。而**同一个服务的第二次加载是 0ms**。
 *
 *   于是"每个测试各建一个服务"的写法要付 N × 50 秒：
 *   `agentMessageRendering.test.mjs` 有 9 个服务 → 光这一项就要 8 分钟，
 *   这就是 `npm run test:frontend` 跑一个小时也不结束的原因。
 *
 * ★ 做法：把各测试文件里的 `import { createServer } from 'vite'` 换成这里，
 *   **调用点一行都不用改**。`close()` 被做成空操作 —— 服务是共用的，
 *   任何一个测试关掉它都会让后面的测试拿到一个已关闭的服务。
 *
 * ⚠️ 代价：服务不再被关闭，所以进程要靠 `node --test --test-force-exit` 退出。
 *   这条已经写进 `package.json` 的 `test:frontend`。
 */
import { createServer as viteCreateServer } from 'vite';

let shared = null;

/** ★ **无视调用方传进来的配置，一律用这一套。**
 *
 * 为什么必须统一：各文件原来传的配置**有两套**（2 个文件多给了 `optimizeDeps.noDiscovery`），
 * 而 Vite 的依赖缓存目录（`node_modules/.vite/deps`）是**按配置哈希分家**的 ——
 * 配置一变它就重新优化，重新优化就要 `rm -rf` 那个目录。
 * 在本机这会被 safe-delete 钩子拦下（`SAFE_DELETE_BULK_CONFIRM_REQUIRED`，60 项 > 阈值 50），
 * 而抛出的错会**记在某个不相干的测试头上**，看起来像那个测试坏了。
 *
 * 统一成一套之后，缓存只需要优化一次，之后每个文件都直接命中。
 * （顺带：`noDiscovery` 实测更慢 —— 59s → 87s，所以不带它。）
 */
const CANONICAL = {
  server: { middlewareMode: true, hmr: false, watch: null },
  appType: 'custom',
};

export async function createServer(options) {
  if (!shared) shared = await viteCreateServer(CANONICAL);
  return new Proxy(shared, {
    get(target, prop, receiver) {
      // 共用服务不许被单个测试关掉 —— 不然它会连累后面所有测试
      if (prop === 'close') return async () => {};
      const value = Reflect.get(target, prop, receiver);
      return typeof value === 'function' ? value.bind(target) : value;
    },
  });
}
