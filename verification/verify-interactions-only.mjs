import assert from 'node:assert/strict';
import fs from 'node:fs';
import path from 'node:path';
import { systemChromium } from '../../.od-skills/web-clone-939d850346/scripts/lib/system-browser.mjs';

const baseUrl = process.argv[2] || 'http://127.0.0.1:4179';
const browser = await systemChromium.launch({ executablePath: process.env.OD_BROWSER_EXECUTABLE_PATH });
const wait = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
const report = { errors: [] };

try {
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('console', (message) => { if (message.type() === 'error') report.errors.push(message.text()); });
  page.on('pageerror', (error) => report.errors.push(error.message));

  console.log('INTERACTION_TASKS');
  await page.goto(`${baseUrl}/#/tasks`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await page.evaluate(() => localStorage.clear());
  await page.goto(`${baseUrl}/?test=clean#/tasks`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(450);
  await page.evaluate(() => document.querySelector('[data-od-id="pipeline-step-human"]')?.click());
  report.pipeline = await page.evaluate(() => ({ selected: document.querySelector('[data-od-id="pipeline-step-human"]')?.classList.contains('selected'), detail: document.querySelector('.pipeline-detail strong')?.textContent?.trim() }));
  assert.equal(report.pipeline.selected, true);
  assert.equal(report.pipeline.detail, '人工确认');
  await page.evaluate(() => document.querySelector('.task-control-group .primary-button')?.click());
  await wait(120);
  report.paused = await page.evaluate(() => Boolean(document.querySelector('.task-overview .status-badge[data-status="paused"]')));
  assert.equal(report.paused, true);
  await page.evaluate(() => document.querySelector('.task-control-group .primary-button')?.click());
  await wait(120);
  report.resumed = await page.evaluate(() => Boolean(document.querySelector('.task-overview .status-badge[data-status="running"]')));
  assert.equal(report.resumed, true);

  await page.evaluate(() => document.querySelector('.topbar .desktop-only')?.click());
  await wait(260);
  report.sidebarCollapsed = await page.evaluate(() => document.querySelector('.app-shell').classList.contains('is-collapsed') && Math.round(document.querySelector('.sidebar').getBoundingClientRect().width) === 76);
  assert.equal(report.sidebarCollapsed, true);
  await page.evaluate(() => document.querySelector('.topbar .desktop-only')?.click());

  console.log('INTERACTION_CREATE');
  await page.evaluate(() => { window.location.hash = '/create'; });
  await wait(250);
  await page.evaluate(() => {
    const setValue = (element, value) => {
      const proto = element instanceof HTMLTextAreaElement ? HTMLTextAreaElement.prototype : HTMLInputElement.prototype;
      Object.getOwnPropertyDescriptor(proto, 'value').set.call(element, value);
      element.dispatchEvent(new Event('input', { bubbles: true }));
    };
    setValue(document.querySelector('input[placeholder*="秋季工装"]'), '验收用商品资料整理');
    setValue(document.querySelector('textarea[placeholder*="说明目标商品"]'), '整理 6 个 SKU 的规格、单位和必填属性，仅生成审核表，不写入店铺。');
    document.querySelector('.create-summary .primary-button').click();
  });
  await wait(850);
  report.taskCreated = await page.evaluate(() => window.location.hash.includes('/tasks') && document.body.innerText.includes('验收用商品资料整理'));
  assert.equal(report.taskCreated, true);

  console.log('INTERACTION_MANUFACTURING');
  await page.evaluate(() => { window.location.hash = '/manufacturing'; });
  await wait(300);
  const firstBeforeSort = await page.evaluate(() => document.querySelector('tbody tr .product-cell strong')?.textContent);
  await page.evaluate(() => document.querySelectorAll('.sort-button')[1]?.click());
  await wait(80);
  const firstAfterSort = await page.evaluate(() => document.querySelector('tbody tr .product-cell strong')?.textContent);
  report.sorted = firstBeforeSort !== firstAfterSort;
  assert.equal(report.sorted, true);
  await page.evaluate(() => document.querySelector('.pagination button:last-child')?.click());
  await wait(80);
  report.paginated = await page.evaluate(() => document.querySelector('.pagination span')?.textContent?.includes('2 / 2'));
  assert.equal(report.paginated, true);
  await page.evaluate(() => {
    const input = document.querySelector('.table-toolbar input');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, '不存在的商品');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await wait(100);
  report.emptyVisible = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="empty-state"]')));
  assert.equal(report.emptyVisible, true);

  console.log('INTERACTION_LISTING');
  await page.evaluate(() => { window.location.hash = '/listing'; });
  await wait(320);
  report.listingRoute = await page.evaluate(() => ({ title: document.querySelector('h1')?.textContent?.trim(), activeNav: document.querySelector('.nav-item.active span')?.textContent?.trim() }));
  assert.equal(report.listingRoute.title, '上架准备');
  assert.equal(report.listingRoute.activeNav, '上架准备');
  await page.evaluate(() => document.querySelector('[data-od-id="create-listing-batch"]')?.click());
  await wait(80);
  report.listingBatchModal = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="listing-batch-dialog"]')));
  assert.equal(report.listingBatchModal, true);
  await page.evaluate(() => {
    const fill = (selector, value) => {
      const input = document.querySelector(selector);
      const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
      setter.call(input, value);
      input.dispatchEvent(new Event('input', { bubbles: true }));
    };
    fill('[data-od-id="listing-batch-dialog"] input[placeholder*="工业防护"]', '验收测试工业防护手套');
    fill('[data-od-id="listing-batch-dialog"] input[placeholder*="FH-2026"]', 'FH-2026');
    fill('[data-od-id="listing-batch-dialog"] input[placeholder*="叶子类目"]', '手部防护');
    document.querySelector('[data-od-id="listing-batch-dialog"] footer .primary-button')?.click();
  });
  await wait(140);
  await page.evaluate(() => {
    const input = document.querySelector('.listing-table-panel .table-toolbar input');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, 'FH-2026');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await wait(100);
  report.listingBatchCreated = await page.evaluate(() => document.body.innerText.includes('验收测试工业防护手套'));
  assert.equal(report.listingBatchCreated, true);
  await page.evaluate(() => {
    const input = document.querySelector('.listing-table-panel .table-toolbar input');
    const setter = Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, 'value').set;
    setter.call(input, 'DZ-668');
    input.dispatchEvent(new Event('input', { bubbles: true }));
  });
  await wait(100);
  await page.evaluate(() => document.querySelector('.listing-table-panel tbody .text-button')?.click());
  await wait(80);
  report.listingDetail = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="listing-detail-dialog"]')));
  assert.equal(report.listingDetail, true);
  await page.evaluate(() => {
    const title = document.querySelector('[data-od-id="listing-detail-dialog"] textarea[aria-label="商品标题"]');
    const setter = Object.getOwnPropertyDescriptor(HTMLTextAreaElement.prototype, 'value').set;
    setter.call(title, `${title.value} 验收修改`);
    title.dispatchEvent(new Event('input', { bubbles: true }));
    document.querySelector('[data-od-id="listing-detail-dialog"] footer .primary-button')?.click();
  });
  await wait(80);
  report.listingImpactModal = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="listing-submit-dialog"]')) && document.body.innerText.includes('不会立即发布'));
  assert.equal(report.listingImpactModal, true);
  await page.evaluate(() => document.querySelector('[data-od-id="listing-submit-dialog"] footer .primary-button')?.click());
  await wait(120);
  report.listingSubmitted = await page.evaluate(() => document.body.innerText.includes('等待人工确认'));
  assert.equal(report.listingSubmitted, true);

  console.log('INTERACTION_CONFIRMATIONS');
  await page.evaluate(() => { window.location.hash = '/confirmations'; });
  await wait(300);
  report.pendingBefore = await page.evaluate(() => document.querySelectorAll('.confirmation-list article').length);
  await page.evaluate(() => document.querySelector('.confirmation-actions .primary-button')?.click());
  await wait(80);
  report.modalVisible = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="approval-dialog"]')));
  assert.equal(report.modalVisible, true);
  await page.evaluate(() => document.querySelector('[data-od-id="approval-dialog"] footer .primary-button')?.click());
  await wait(120);
  report.pendingAfter = await page.evaluate(() => document.querySelectorAll('.confirmation-list article').length);
  assert.equal(report.pendingAfter, report.pendingBefore - 1);

  console.log('INTERACTION_FILES');
  await page.evaluate(() => { window.location.hash = '/files'; });
  await wait(250);
  report.fileBefore = await page.evaluate(() => document.querySelectorAll('tbody tr').length);
  await page.evaluate(() => {
    const input = document.querySelector('input[type="file"]');
    const dt = new DataTransfer();
    dt.items.add(new File(['demo'], '采购清单-验收.xlsx', { type: 'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet' }));
    Object.defineProperty(input, 'files', { configurable: true, value: dt.files });
    input.dispatchEvent(new Event('change', { bubbles: true }));
  });
  await wait(120);
  report.fileAfter = await page.evaluate(() => document.querySelectorAll('tbody tr').length);
  report.uploadVisible = await page.evaluate(() => document.body.innerText.includes('采购清单-验收.xlsx'));
  assert.equal(report.uploadVisible, true);
  await page.evaluate(() => {
    const row = [...document.querySelectorAll('tbody tr')].find((item) => item.innerText.includes('采购清单-验收.xlsx'));
    row?.querySelector('.icon-button.danger')?.click();
  });
  await wait(80);
  report.deleteModal = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="delete-file-dialog"]')));
  assert.equal(report.deleteModal, true);
  await page.evaluate(() => document.querySelector('[data-od-id="delete-file-dialog"] footer .danger-button')?.click());
  await wait(100);
  report.fileDeleted = await page.evaluate(() => !document.body.innerText.includes('采购清单-验收.xlsx'));
  assert.equal(report.fileDeleted, true);

  console.log('INTERACTION_CONNECTIONS');
  await page.evaluate(() => { window.location.hash = '/connections'; });
  await wait(250);
  await page.evaluate(() => document.querySelectorAll('.connection-card')[1]?.querySelector('.secondary-button')?.click());
  await wait(1100);
  report.connectionError = await page.evaluate(() => Boolean(document.querySelector('[data-od-id="error-state"]')));
  assert.equal(report.connectionError, true);
  await page.goto(`${baseUrl}/?refresh=1#/connections`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(250);
  report.refreshedTitle = await page.evaluate(() => document.querySelector('h1')?.textContent?.trim());
  assert.equal(report.refreshedTitle, '1688 账号及店铺连接');
  await page.connection.send('Page.setWebLifecycleState', { state: 'frozen' });
  await wait(500);
  await page.connection.send('Page.setWebLifecycleState', { state: 'active' });
  report.recovered = await page.evaluate(() => ({ visible: getComputedStyle(document.body).visibility !== 'hidden', title: document.querySelector('h1')?.textContent?.trim() }));
  assert.equal(report.recovered.visible, true);
  assert.equal(report.recovered.title, '1688 账号及店铺连接');
  assert.deepEqual(report.errors, []);
  await page.close();

  const mobile = await browser.newPage({ viewport: { width: 390, height: 844 } });
  console.log('INTERACTION_MOBILE');
  await mobile.goto(`${baseUrl}/#/dashboard`, { waitUntil: 'domcontentloaded', timeout: 30000 });
  await wait(300);
  await mobile.evaluate(() => document.querySelector('.topbar .mobile-only')?.click());
  report.mobileNav = await mobile.evaluate(() => ({ open: document.querySelector('.sidebar').classList.contains('is-open'), overflow: document.documentElement.scrollWidth > window.innerWidth }));
  assert.equal(report.mobileNav.open, true);
  assert.equal(report.mobileNav.overflow, false);
  await mobile.close();

  const noJs = await browser.newPage({ viewport: { width: 390, height: 844 } });
  await noJs.connection.send('Emulation.setScriptExecutionDisabled', { value: true });
  console.log('INTERACTION_NOJS');
  await noJs.goto(baseUrl, { waitUntil: 'domcontentloaded', timeout: 30000 });
  report.noJavaScript = await noJs.evaluate(() => ({ text: document.body.innerText.trim(), bodyVisible: getComputedStyle(document.body).display !== 'none' && getComputedStyle(document.body).visibility !== 'hidden', horizontalOverflow: document.documentElement.scrollWidth > window.innerWidth }));
  assert.ok(report.noJavaScript.text.includes('前端资源暂未完成加载'));
  assert.equal(report.noJavaScript.bodyVisible, true);
  assert.equal(report.noJavaScript.horizontalOverflow, false);
  await noJs.close();

  fs.writeFileSync(path.resolve('verification/interactions-report.json'), JSON.stringify(report, null, 2));
  console.log(JSON.stringify(report, null, 2));
} finally {
  await browser.close();
}
