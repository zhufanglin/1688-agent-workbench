import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage();
try{
 for(const width of [1440,1000,390]){
  await page.setViewportSize({width,height:700});await page.goto('http://127.0.0.1:8142');await page.locator('.generate-footer').waitFor();await page.waitForTimeout(300);
  const before=await page.locator('.generate-footer').boundingBox();await page.evaluate(()=>window.scrollTo(0,document.body.scrollHeight));await page.waitForTimeout(100);
  const after=await page.locator('.generate-footer').boundingBox();assert.ok(Math.abs(before.y-after.y)<1);assert.ok(Math.abs(after.y+after.height-700)<1);assert.ok(Math.abs(after.x+after.width-width)<1);
  assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 }
 console.log('Fixed generation footer remains at viewport bottom-right at 1440, 1000 and 390px while scrolling.');
}finally{await browser.close();}
