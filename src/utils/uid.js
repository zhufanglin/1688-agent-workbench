/**
 * 生成一个唯一 id。
 *
 * **不要直接用 `crypto.randomUUID()`。** 它只在**安全上下文**里存在
 * （`https:`、`http://localhost`、`file:`）。而演示/交付走的是
 * `http://<公网IP>:8080` —— 那**不是**安全上下文，`crypto.randomUUID` 是
 * `undefined`，调用当场抛 `TypeError`。
 *
 * 为什么这个错特别难查：抛点常常在 `async` 函数里、又没有 catch，
 * 于是变成一个没人接的 Promise 拒绝 —— **界面上一个字都不显示**，
 * 表现成"点了按钮一点反应都没有"。
 * 2026-09-16 就是在 01「选择照片」上栽的：点完选图，缩略图不出现、
 * 连错误提示都没有，服务器上连一条上传请求都收不到。
 *
 * 本机开发时用的是 `http://127.0.0.1:8131`，而 localhost **算**安全上下文，
 * 所以这个问题在本机永远复现不出来 —— 只在上线后炸。
 */
export function newId() {
  const uuid = globalThis.crypto?.randomUUID?.();
  if (uuid) return uuid;
  return `id-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 10)}`;
}
