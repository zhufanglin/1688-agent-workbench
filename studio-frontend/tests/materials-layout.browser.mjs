import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage({viewport:{width:1440,height:1000}});
let count=0;const errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.route('**/api/files',route=>route.fulfill({json:{id:String(++count).padStart(32,'0'),url:'/examples/pig-cloud.png',name:'测试素材.jpg'}}));
try {
 await page.goto('http://127.0.0.1:8142/');
 await page.getByRole('heading',{name:'从一张商品图开始'}).waitFor();
 assert.equal(await page.getByRole('link',{name:'返回主界面',exact:true}).getAttribute('href'),'http://127.0.0.1:8131/#/dashboard');
 await page.locator('input[type=file]').setInputFiles(['public/examples/pig-cloud.png','public/examples/pig-infographic.png']);
 await page.locator('.drop-zone .reference').nth(1).waitFor();
 await page.getByLabel('参考图 1 角色').selectOption('style');
 await page.getByLabel('参考图 1 说明').fill('风格参考');
 for(const width of [1440,390]){
  await page.setViewportSize({width,height:1000});
  const bounds=await page.locator('.drop-zone').boundingBox();
  for(const card of await page.locator('.reference').all()){
   const b=await card.boundingBox();assert.ok(b.x>=bounds.x&&b.x+b.width<=bounds.x+bounds.width+1&&b.y>=bounds.y&&b.y+b.height<=bounds.y+bounds.height);
  }
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
  await page.screenshot({path:`verification/materials-${width}.png`,fullPage:true});
 }
 await page.getByLabel('移除参考图 2').click();assert.equal(await page.locator('.drop-zone .reference').count(),1);
 await page.getByLabel('移除参考图 1').click();assert.equal(await page.locator('.reference').count(),0);
 await page.getByText('点击或拖入商品图片',{exact:true}).waitFor();
 await page.getByRole('link',{name:'返回主界面',exact:true}).click();await page.waitForURL('http://127.0.0.1:8131/#/dashboard');
 assert.deepEqual(errors,[]);console.log('Return home, uploads inside target, roles, removal, mobile: passed. Upload API mocked; no model calls.');
}finally{await browser.close();}
