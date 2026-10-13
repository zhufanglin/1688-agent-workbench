import test from 'node:test';
import assert from 'node:assert/strict';
import { webcrypto } from 'node:crypto';
import { newId } from '../src/utils/uid.js';

/** 把 globalThis.crypto 换掉跑一段，跑完原样还回去。
 *  注意：Node 里 globalThis.crypto 是 accessor 属性（只有 getter），
 *  所以要用描述符整体存取，不能去读 `.value`。 */
function withCrypto(replacement, body) {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'crypto');
  Object.defineProperty(globalThis, 'crypto', {
    value: replacement, configurable: true, writable: true,
  });
  try {
    return body();
  } finally {
    Object.defineProperty(globalThis, 'crypto', original);
  }
}

/** 「非安全上下文」的 crypto：有 getRandomValues，但**没有** randomUUID。
 *  这正是 http://<公网IP>:8080 上浏览器的真实状态。 */
const insecureCrypto = () => ({
  getRandomValues: (array) => webcrypto.getRandomValues(array),
});

// 2026-09-16：线上 01「选择照片」点了没反应，服务器上 POST /api/files 计数为 0。
// 根因是无防护地调用 crypto.randomUUID() —— 它只在安全上下文里存在
// （https / http://localhost / file），而交付走的是 http://<公网IP>:8080。
// 本机开发用 http://127.0.0.1 属于安全上下文，所以这个问题在本机永远复现不出来。
// 这几条用例把行为钉死，防止再退化。
test('newId 在 crypto.randomUUID 缺失时（非安全上下文）仍然可用', () => {
  const id = withCrypto(insecureCrypto(), () => newId());
  assert.equal(typeof id, 'string');
  assert.ok(id.length > 0);
  assert.doesNotMatch(id, /undefined|NaN/);
});

test('非安全上下文下连续生成的 id 不重复', () => {
  const ids = withCrypto(insecureCrypto(), () => Array.from({ length: 200 }, () => newId()));
  assert.equal(new Set(ids).size, ids.length);
});

test('安全上下文下直接用平台的 randomUUID', () => {
  const uuid = '11111111-2222-4333-8444-555555555555';
  const id = withCrypto(
    { randomUUID: () => uuid, getRandomValues: (array) => webcrypto.getRandomValues(array) },
    () => newId(),
  );
  assert.equal(id, uuid);
});

test('crypto 整个不存在时也不许抛（老浏览器 / 被裁掉的运行时）', () => {
  const id = withCrypto(undefined, () => newId());
  assert.equal(typeof id, 'string');
  assert.ok(id.length > 0);
});
