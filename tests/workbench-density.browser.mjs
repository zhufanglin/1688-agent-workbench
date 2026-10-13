import assert from 'node:assert/strict';
import { createRequire } from 'node:module';
const { chromium } = createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
  for (const width of [1440, 1024, 390]) {
    const page = await browser.newPage({ viewport: { width, height: 900 } });
    const errors = [];
    page.on('pageerror', e => errors.push(e.message));
    await page.route('**/api/**', route => {
      const path = new URL(route.request().url()).pathname;
      if (path.endsWith('/content')) return route.fulfill({ contentType: 'image/svg+xml', body: '<svg xmlns="http://www.w3.org/2000/svg" width="120" height="240"><rect width="120" height="240" fill="#ddd"/></svg>' });
      const data = path === '/api/session' ? { authenticated: true, user: { id: 'test' } }
        : path === '/api/files' ? [{ id: 'reference', original_name: '用户参考图.png', mime_type: 'image/png', origin_kind: 'uploaded' }, ...Array.from({ length: 12 }, (_, i) => ({
          id: `file-${i}`, original_name: `商品素材-${i}.png`, mime_type: 'image/png',
          size_bytes: 1024, created_at: '2026-09-13T10:00:00Z', available: true, source_conversations: [], origin_kind: 'generated_image',
        }))] : [];
      return route.fulfill({ json: data });
    });
    await page.goto('http://127.0.0.1:8131/#/files');
    await page.locator('.file-gallery-card').first().waitFor();
    assert.equal(await page.locator('.file-gallery-card').count(), 12);
    assert.equal(await page.getByRole('button', { name: '查看原图 用户参考图.png' }).count(), 0);
    assert.equal(await page.locator('input[type=file]').count(), 0);
    if (width > 860) {
      const metrics = await page.evaluate(() => ({
        header: document.querySelector('.topbar').getBoundingClientRect().height,
        title: parseFloat(getComputedStyle(document.querySelector('.page-header h1')).fontSize),
        columns: getComputedStyle(document.querySelector('.file-gallery')).gridTemplateColumns.split(' ').length,
      }));
      console.log(width, metrics);
      assert.ok(metrics.header <= 56, 'desktop topbar must free vertical space');
      assert.ok(metrics.title <= 22, 'desktop title must stay compact');
      assert.ok(metrics.columns >= 3, 'desktop gallery must show multiple columns');
    } else {
      await page.getByRole('button', { name: '打开导航', exact: true }).click();
      await page.locator('[data-od-id="nav-tasks"]').waitFor({ state: 'visible' });
      await page.getByRole('button', { name: '关闭导航', exact: true }).click();
    }
    assert.ok(await page.evaluate(() => document.documentElement.scrollWidth <= innerWidth + 1));
    await page.getByPlaceholder('搜索文件名或类型').fill('商品素材-11');
    await page.waitForFunction(() => document.querySelectorAll('.file-gallery-card').length === 1);
    assert.equal(await page.locator('.file-gallery-preview img').evaluate(el => getComputedStyle(el).objectFit), 'contain');
    await page.getByRole('button', { name: '查看原图 商品素材-11.png', exact: true }).click();
    await page.locator('.file-gallery-original').waitFor({ state: 'visible' });
    await page.keyboard.press('Escape');
    await page.locator('.file-gallery-original').waitFor({ state: 'hidden' });
    assert.deepEqual(errors, []);
    await page.screenshot({ path: `${process.env.TEMP}/workbench-density-${width}.png` });
    await page.close();
  }
  const chat = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await chat.route('**/api/**', route => route.fulfill({ json: new URL(route.request().url()).pathname === '/api/session' ? { authenticated: true, user: { id: 'test' } } : [] }));
  await chat.goto('http://127.0.0.1:8131/#/agent');
  await chat.locator('.agent-composer textarea').waitFor();
  const chatMetrics = await chat.evaluate(() => ({
    sidebar: document.querySelector('.ai-sidebar').getBoundingClientRect().width,
    topbar: document.querySelector('.ai-topbar').getBoundingClientRect().height,
    input: getComputedStyle(document.querySelector('.agent-composer textarea')).fontSize,
    gap: getComputedStyle(document.querySelector('.agent-timeline')).gap,
    composerBottom: document.querySelector('.agent-composer').getBoundingClientRect().bottom,
  }));
  console.log('Agent', chatMetrics);
  assert.ok(chatMetrics.sidebar <= 220);
  assert.equal(chatMetrics.topbar, 42);
  assert.equal(chatMetrics.input, '14px');
  assert.equal(chatMetrics.gap, '16px');
  assert.ok(chatMetrics.composerBottom <= 900);
  await chat.screenshot({ path: `${process.env.TEMP}/agent-density-1440.png` });
  await chat.close();
  console.log('Desktop density, Agent composer, mobile navigation, search and overflow checks passed');
} finally { await browser.close(); }
