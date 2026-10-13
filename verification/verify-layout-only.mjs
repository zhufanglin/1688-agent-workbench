import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { systemChromium } from '../../.od-skills/web-clone-939d850346/scripts/lib/system-browser.mjs';

const baseUrl = process.argv[2] || 'http://127.0.0.1:4179';
const browser = await systemChromium.launch({ executablePath: process.env.OD_BROWSER_EXECUTABLE_PATH });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const routes = [
  ['/dashboard', '下午好，Ziho'], ['/create', '创建 Agent 任务'], ['/manufacturing', '制造业工作台'],
  ['/listing', '上架准备'],
  ['/sourcing', '选品与采购工作台'], ['/tasks', '任务执行详情'], ['/confirmations', '人工确认中心'],
  ['/files', '结果与文件中心'], ['/connections', '1688 账号及店铺连接'], ['/audit', '操作记录和审计日志'],
];
const report = { routes: [], widths: [], referenceSize: {}, reducedMotion: {}, errors: [] };
const pagesDir = path.resolve('verification/pages');
fs.mkdirSync(pagesDir, { recursive: true });

try {
  for (const [route, expectedTitle] of routes) {
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${baseUrl}/#${route}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await wait(520);
    const state = await page.evaluate(() => ({
      title: document.querySelector('h1')?.textContent?.trim() || '',
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      bodyVisible: getComputedStyle(document.body).display !== 'none' && getComputedStyle(document.body).visibility !== 'hidden',
      bodyTextChars: document.body.innerText.length,
      remoteResources: performance.getEntriesByType('resource').filter((entry) => /^https?:\/\/(?!127\.0\.0\.1)/i.test(entry.name)).length,
    }));
    assert.equal(state.title, expectedTitle);
    assert.equal(state.horizontalOverflow, false);
    assert.equal(state.bodyVisible, true);
    assert.ok(state.bodyTextChars > 120);
    assert.equal(state.remoteResources, 0);
    assert.deepEqual(errors, []);
    await page.screenshot({ path: path.join(pagesDir, `${route.slice(1)}-1440.png`), fullPage: true });
    report.routes.push({ route, ...state, errors });
    report.errors.push(...errors);
    await page.close();
  }

  const reference = await browser.newPage({ viewport: { width: 926, height: 682 } });
  await reference.goto(`${baseUrl}/#/dashboard`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(600);
  report.referenceSize = await reference.evaluate(() => ({
    sidebarWidth: Math.round(document.querySelector('.sidebar').getBoundingClientRect().width),
    topbarHeight: Math.round(document.querySelector('.topbar').getBoundingClientRect().height),
    horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
    heroWidth: Math.round(document.querySelector('.hero-operations').getBoundingClientRect().width),
  }));
  assert.ok(report.referenceSize.sidebarWidth >= 185 && report.referenceSize.sidebarWidth <= 195);
  assert.equal(report.referenceSize.horizontalOverflow, false);
  await reference.screenshot({ path: path.resolve('verification/implementation-926x682.png'), fullPage: false });
  await reference.close();

  for (const width of [360, 390, 430, 600, 768, 820, 1024, 1366, 1440, 1920]) {
    const page = await browser.newPage({ viewport: { width, height: width <= 430 ? 844 : 900 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${baseUrl}/#/listing`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await wait(320);
    const state = await page.evaluate(() => ({
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      titleVisible: document.querySelector('h1')?.getBoundingClientRect().height > 0,
      tableContainerOverflow: document.querySelector('.table-scroll').scrollWidth > document.querySelector('.table-scroll').clientWidth + 1,
    }));
    assert.equal(state.horizontalOverflow, false);
    assert.equal(state.titleVisible, true);
    assert.deepEqual(errors, []);
    if (width === 390) await page.screenshot({ path: path.resolve('verification/listing-390.png'), fullPage: true });
    report.widths.push({ width, ...state, errors });
    await page.close();
  }

  const reduced = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  await reduced.connection.send('Emulation.setEmulatedMedia', { media: 'screen', features: [{ name: 'prefers-reduced-motion', value: 'reduce' }] });
  await reduced.goto(`${baseUrl}/#/tasks`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(250);
  report.reducedMotion = await reduced.evaluate(() => ({
    pageAnimationDuration: getComputedStyle(document.querySelector('.page-enter')).animationDuration,
    pipelineAnimationDuration: getComputedStyle(document.querySelector('.pipeline-viewport button.current > span')).animationDuration,
    bodyVisible: getComputedStyle(document.body).visibility !== 'hidden',
  }));
  assert.equal(report.reducedMotion.bodyVisible, true);
  assert.ok(parseFloat(report.reducedMotion.pageAnimationDuration) <= 0.001);
  await reduced.close();

  fs.writeFileSync(path.resolve('verification/layout-report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
}
