import test from 'node:test';
import assert from 'node:assert/strict';
import { readFile } from 'node:fs/promises';

const htmlPath = new URL('../../index.html', import.meta.url);

test('桌面介绍页提供真实登录并提交到本机后端', async () => {
  const html = await readFile(htmlPath, 'utf8');
  assert.match(html, /<form[^>]+action="http:\/\/127\.0\.0\.1:8131\/api\/session\/browser-login"[^>]+method="post"/);
  // 登录方式已经从"只填内部访问口令"改成**账号 + 密码**
  // （run_workbench.py 用的是 login_username/login_password）。
  // 这条断言原来是 access_token，页面早就换了，于是它一直在报假失败。
  assert.match(html, /<input[^>]+name="username"[^>]+type="text"/);
  assert.match(html, /<input[^>]+name="password"[^>]+type="password"/);
  assert.match(html, /登录并进入工作台/);
});

test('桌面登录页不包含真实访问口令', async () => {
  const html = await readFile(htmlPath, 'utf8');
  assert.doesNotMatch(html, /INTERNAL_ACCESS_TOKEN\s*=/);
  assert.doesNotMatch(html, /internal-secret-token/);
});
