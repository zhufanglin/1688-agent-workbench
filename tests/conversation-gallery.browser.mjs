import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await page.route('**/api/**', route => {
    const path = new URL(route.request().url()).pathname;
    if (path.endsWith('/content')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="100" height="200"><rect width="100" height="200" fill="silver"/></svg>' });
    const file = (id, origin, conversation) => ({ id, original_name: `${id}.png`, mime_type: 'image/png', origin_kind: origin, source_conversations: [{ id: conversation, title: conversation }], created_at: '2026-09-13T10:00:00Z' });
    const json = path === '/api/session' ? { authenticated: true, user: { id: 'test' } }
      : path === '/api/conversations' ? [{ id: 'c1', title: '测试相册一' }, { id: 'c2', title: '测试相册二' }]
      : path === '/api/conversations/c1' || path === '/api/conversations/c2' ? { id: path.split('/').at(-1), title: '测试相册', messages: [] }
      : path === '/api/files' ? [file('generated-one', 'generated_image', 'c1'), file('generated-two', 'generated_image', 'c2'), file('reference', 'uploaded', 'c1')]
      : [];
    return route.fulfill({ json });
  });
  await page.goto('http://127.0.0.1:8131/#/agent');
  for (const [title, wanted, excluded] of [['测试相册一', 'generated-one.png', 'generated-two.png'], ['测试相册二', 'generated-two.png', 'generated-one.png']]) {
    await page.locator('.ai-history-row').filter({ has: page.getByRole('button', { name: `查看“${title}”的图像`, exact: true }) }).hover();
    await page.getByRole('button', { name: `查看“${title}”的图像`, exact: true }).click();
    await page.getByRole('button', { name: `查看原图 ${wanted}`, exact: true }).waitFor({ timeout: 5000 });
    assert.equal(await page.locator('.file-gallery-card').count(), 1);
    assert.equal(await page.getByRole('button', { name: `查看原图 ${excluded}`, exact: true }).count(), 0);
    assert.equal(await page.getByRole('button', { name: '查看原图 reference.png', exact: true }).count(), 0);
  }
  console.log('Conversation gallery shows new generated images, isolates conversations and excludes uploads');
} finally { await browser.close(); }
