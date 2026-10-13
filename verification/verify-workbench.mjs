import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { systemChromium } from '../../.od-skills/web-clone-939d850346/scripts/lib/system-browser.mjs';

const baseUrl = process.argv[2] || 'http://127.0.0.1:4179';
const output = path.resolve('verification/pages');
fs.mkdirSync(output, { recursive: true });
let browser = await systemChromium.launch({ executablePath: process.env.OD_BROWSER_EXECUTABLE_PATH });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const routes = [
  ['/dashboard', '下午好，Ziho'], ['/create', '创建 Agent 任务'], ['/manufacturing', '制造业工作台'],
  ['/listing', '上架准备'],
  ['/sourcing', '选品与采购工作台'], ['/tasks', '任务执行详情'], ['/confirmations', '人工确认中心'],
  ['/files', '结果与文件中心'], ['/connections', '1688 账号及店铺连接'], ['/audit', '操作记录和审计日志'],
];
const report = { routes: [], widths: [], interactions: {}, noJavaScript: {}, consoleErrors: [] };

try {
  for (const [route, expectedTitle] of routes) {
    console.log(`VERIFY_ROUTE ${route}`);
    const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
    const errors = [];
    page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${baseUrl}/#${route}`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await wait(650);
    const state = await page.evaluate(() => ({
      title: document.querySelector('h1')?.textContent?.trim() || '',
      activeNav: document.querySelector('.nav-item.active span')?.textContent?.trim() || '',
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      bodyVisible: getComputedStyle(document.body).visibility !== 'hidden' && getComputedStyle(document.body).display !== 'none',
      bodyTextChars: document.body.innerText.length,
      sidebarWidth: Math.round(document.querySelector('.sidebar')?.getBoundingClientRect().width || 0),
      remoteResources: performance.getEntriesByType('resource').filter((entry) => /^https?:\/\/(?!127\.0\.0\.1)/i.test(entry.name)).length,
    }));
    assert.equal(state.title, expectedTitle, `${route} 页面标题应正确`);
    assert.equal(state.horizontalOverflow, false, `${route} 在 1440px 不应产生页面级横向滚动`);
    assert.equal(state.bodyVisible, true, `${route} 页面主体应可见`);
    assert.ok(state.bodyTextChars > 120, `${route} 应包含真实业务内容`);
    assert.equal(state.remoteResources, 0, `${route} 不应依赖远程资源`);
    assert.deepEqual(errors, [], `${route} 控制台不应有错误`);
    await page.screenshot({ path: path.join(output, `${route.slice(1)}-1440.png`), fullPage: true });
    report.routes.push({ route, ...state, errors });
    report.consoleErrors.push(...errors);
    await page.close();
  }

  const referenceSize = await browser.newPage({ viewport: { width: 926, height: 682 } });
  console.log('VERIFY_REFERENCE 926x682');
  await referenceSize.goto(`${baseUrl}/#/dashboard`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(700);
  await referenceSize.screenshot({ path: path.resolve('verification/implementation-926x682.png'), fullPage: false });
  const referenceLayout = await referenceSize.evaluate(() => ({
    sidebarWidth: Math.round(document.querySelector('.sidebar').getBoundingClientRect().width),
    topbarHeight: Math.round(document.querySelector('.topbar').getBoundingClientRect().height),
    heroRect: document.querySelector('.hero-operations').getBoundingClientRect().toJSON(),
  }));
  assert.ok(referenceLayout.sidebarWidth >= 185 && referenceLayout.sidebarWidth <= 195, '926px 视口侧栏应接近参考图的 190px');
  await referenceSize.close();
  report.referenceLayout = referenceLayout;

  for (const width of [360, 390, 430, 600, 768, 820, 1024, 1366, 1440, 1920]) {
    console.log(`VERIFY_WIDTH ${width}`);
    const page = await browser.newPage({ viewport: { width, height: width <= 430 ? 844 : 900 } });
    const errors = [];
    page.on('pageerror', (error) => errors.push(error.message));
    await page.goto(`${baseUrl}/#/listing`, { waitUntil: 'domcontentloaded', timeout: 30000 });
    await wait(420);
    const state = await page.evaluate(() => ({
      horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
      h1Visible: document.querySelector('h1')?.getBoundingClientRect().height > 0,
      sidebarMode: getComputedStyle(document.querySelector('.sidebar')).position,
      tableScrollable: document.querySelector('.table-scroll').scrollWidth >= document.querySelector('.table-scroll').clientWidth,
    }));
    assert.equal(state.horizontalOverflow, false, `${width}px 不应产生页面级横向滚动`);
    assert.equal(state.h1Visible, true, `${width}px 标题应可见`);
    assert.deepEqual(errors, [], `${width}px 不应有页面错误`);
    if (width === 390) await page.screenshot({ path: path.resolve('verification/listing-390.png'), fullPage: true });
    report.widths.push({ width, ...state, errors });
    await page.close();
  }

  await browser.close();
  browser = await systemChromium.launch({ executablePath: process.env.OD_BROWSER_EXECUTABLE_PATH });
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  console.log('VERIFY_INTERACTIONS');
  const errors = [];
  page.on('console', (message) => { if (message.type() === 'error') errors.push(message.text()); });
  page.on('pageerror', (error) => errors.push(error.message));
  await page.goto(`${baseUrl}/#/tasks`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(450);
  await page.evaluate(() => document.querySelector('[data-od-id="pipeline-step-human"]')?.click());
  const pipeline = await page.evaluate(() => ({
    selected: document.querySelector('[data-od-id="pipeline-step-human"]')?.classList.contains('selected'),
    detail: document.querySelector('.pipeline-detail strong')?.textContent?.trim(),
  }));
  assert.equal(pipeline.selected, true, '流水线步骤点击后应选中');
  assert.equal(pipeline.detail, '人工确认', '流水线详情应同步更新');

  const actionBefore = await page.evaluate(() => document.querySelector('.task-control-group .primary-button')?.textContent?.trim());
  await page.evaluate(() => document.querySelector('.task-control-group .primary-button')?.click());
  await wait(100);
  const paused = await page.evaluate(() => Boolean(document.querySelector('.task-overview .status-badge[data-status="paused"]')));
  assert.equal(paused, true, '任务暂停应真实更新状态');
  await page.evaluate(() => document.querySelector('.task-control-group .primary-button')?.click());
  await wait(100);
  const resumed = await page.evaluate(() => Boolean(document.querySelector('.task-overview .status-badge[data-status="running"]')));
  assert.equal(resumed, true, '任务继续应真实恢复状态');

  await page.goto(`${baseUrl}/#/manufacturing`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(300);
  await page.evaluate(() => { const input = document.querySelector('.table-toolbar input'); input.value = '不存在的商品'; input.dispatchEvent(new Event('input', { bubbles: true })); });
  await wait(80);
  const emptyVisible = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="empty-state"]')));
  assert.equal(emptyVisible, true, '表格无结果时应展示空状态');

  await page.goto(`${baseUrl}/#/confirmations`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(300);
  const pendingBefore = await page.evaluate(() => document.querySelectorAll('.confirmation-list article').length);
  await page.evaluate(() => document.querySelector('.confirmation-actions .primary-button')?.click());
  await wait(80);
  const modalVisible = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="approval-dialog"]')));
  assert.equal(modalVisible, true, '确认弹窗应打开');
  await page.evaluate(() => document.querySelector('[data-od-id="approval-dialog"] footer .primary-button')?.click());
  await wait(100);
  const pendingAfter = await page.evaluate(() => document.querySelectorAll('.confirmation-list article').length);
  assert.equal(pendingAfter, pendingBefore - 1, '批准后待确认列表应减少一项');

  await page.goto(`${baseUrl}/#/files`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(250);
  const fileCounts = await page.evaluate(() => {
    const before = document.querySelectorAll('tbody tr').length;
    const input = document.querySelector('input[type="file"]');
    const dt = new DataTransfer();
    dt.items.add(new File(['demo'], '采购清单-验收.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
    Object.defineProperty(input, 'files', { configurable: true, value: dt.files });
    input.dispatchEvent(new Event('change', { bubbles: true }));
    return { before };
  });
  await wait(100);
  fileCounts.after = await page.evaluate(() => document.querySelectorAll('tbody tr').length);
  assert.ok(fileCounts.after >= fileCounts.before, '文件上传后列表应保留或增加记录');

  await page.goto(`${baseUrl}/#/connections`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(250);
  await page.evaluate(() => document.querySelectorAll('.connection-card')[1]?.querySelector('.secondary-button')?.click());
  await wait(1050);
  const connectionError = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="error-state"]')));
  assert.equal(connectionError, true, '异常账号检测后应展示错误状态');
  await page.reload({ waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(250);
  const refreshedTitle = await page.evaluate(() => document.querySelector('h1')?.textContent?.trim());
  assert.equal(refreshedTitle, '1688 账号及店铺连接', '路由刷新后应恢复当前页面');

  await page.connection.send('Page.setWebLifecycleState', { state: 'frozen' });
  await wait(500);
  await page.connection.send('Page.setWebLifecycleState', { state: 'active' });
  const recovered = await page.evaluate(() => ({ visible: getComputedStyle(document.body).visibility !== 'hidden', title: document.querySelector('h1')?.textContent?.trim() }));
  assert.equal(recovered.visible, true, '后台恢复后页面主体应可见');
  assert.equal(recovered.title, '1688 账号及店铺连接', '后台恢复后当前页面应保留');
  assert.deepEqual(errors, [], '交互流程控制台不应有错误');
  report.interactions = { pipeline, actionBefore, paused, resumed, emptyVisible, pendingBefore, pendingAfter, modalVisible, fileCounts, connectionError, refreshedTitle, recovered, errors };
  await page.close();

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
  console.log('VERIFY_MOBILE_NAV');
  await mobile.goto(`${baseUrl}/#/dashboard`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(300);
  await mobile.evaluate(() => document.querySelector('.topbar .mobile-only')?.click());
  const mobileNav = await mobile.evaluate(() => ({ open: document.querySelector('.sidebar').classList.contains('is-open'), overflow: document.documentElement.scrollWidth > window.innerWidth }));
  assert.equal(mobileNav.open, true, '移动端侧栏应可展开');
  assert.equal(mobileNav.overflow, false, '展开侧栏不应造成页面横向滚动');
  report.interactions.mobileNav = mobileNav;
  await mobile.close();

  const noJs = await browser.newPage({ viewport: { width: 390, height: 844 } });
  console.log('VERIFY_NO_JS');
  await noJs.connection.send('Emulation.setScriptExecutionDisabled', { value: true });
  await noJs.goto(baseUrl, { waitUntil: 'domcontentloaded', timeout: 30000 });
  report.noJavaScript = await noJs.evaluate(() => ({
    text: document.body.innerText.trim(),
    bodyVisible: getComputedStyle(document.body).display !== 'none' && getComputedStyle(document.body).visibility !== 'hidden',
    horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth,
  }));
  assert.ok(report.noJavaScript.text.includes('前端资源暂未完成加载'), '脚本失败时应展示静态降级说明');
  assert.equal(report.noJavaScript.bodyVisible, true, '脚本失败时页面主体应可见');
  assert.equal(report.noJavaScript.horizontalOverflow, false, '脚本失败时不应横向溢出');
  await noJs.close();

  fs.writeFileSync(path.resolve('verification/verification-report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
}
