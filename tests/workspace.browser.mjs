import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
 for (const width of [1280, 390]) {
  const page = await browser.newPage({viewport: {width, height: 850}});
  const errors = []; page.on('pageerror', e => errors.push(e.message));
  await page.route('**/api/**', route => {
   const path = new URL(route.request().url()).pathname;
   const data = path === '/api/session' ? {authenticated:true,user:{id:'test'}} : path === '/api/conversations' ? [{id:'c1',title:'测试保温杯'}] : path === '/api/conversations/c1' ? {id:'c1',title:'测试保温杯',messages:Array.from({length:8},(_,i)=>({id:String(i),role:i%2?'assistant':'user',content:{type:'chat',text:'长消息布局测试。'.repeat(20)}}))} : [];
   return route.fulfill({json:data});
  });
  await page.goto('http://127.0.0.1:8131/#/agent');
  await page.getByRole('textbox',{name:'给 Agent 发送消息'}).waitFor();
  assert.equal(await page.locator('[data-od-id="primary-sidebar"]').count(),0);
  if(width<720) await page.getByRole('button',{name:'打开菜单',exact:true}).click();
  await page.getByRole('button',{name:'搜索聊天',exact:true}).click();
  await page.getByRole('textbox',{name:'搜索你的聊天'}).fill('不存在');
  await page.getByText('没有找到匹配的聊天').waitFor();
  await page.keyboard.press('Escape');
  await page.getByRole('button',{name:'图像',exact:true}).click();
  await page.getByRole('heading',{name:'图像',exact:true}).waitFor();
  assert.equal(await page.locator('.agent-timeline').count(),0);
  await page.getByRole('button',{name:'返回对话查看审批'}).click();
  await page.getByRole('textbox',{name:'给 Agent 发送消息'}).fill('待发送资料');
  await page.getByRole('button',{name:'添加资料',exact:true}).click();
  await page.getByRole('button',{name:'上传文件',exact:true}).waitFor();
  await page.keyboard.press('Escape');
  assert.equal(await page.locator('.ai-add-menu').count(),0);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth));
  const box = await page.locator('.agent-composer').boundingBox();
  assert.ok(box.y + box.height <= 850);
  await page.screenshot({path:`C:/Users/30290/Desktop/电商部署/1688-agent-workbench/workspace-${width}.png`});
  assert.deepEqual(errors,[]); await page.close();
 }
 console.log('Workspace desktop/mobile navigation, search, menu and layout passed (mock API only)');
} finally {await browser.close();}
