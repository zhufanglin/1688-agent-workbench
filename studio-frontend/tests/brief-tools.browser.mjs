import {chromium} from '@playwright/test';
import assert from 'node:assert/strict';
const browser=await chromium.launch({headless:true,executablePath:'C:/Users/30290/AppData/Local/ms-playwright/chromium-1234/chrome-win64/chrome.exe'});
const page=await browser.newPage({viewport:{width:1440,height:1000}});
await page.addInitScript(()=>{
 window.AudioContext=class{createAnalyser(){return {}}createMediaStreamSource(){return {connect(){}}}close(){return Promise.resolve()}};
 navigator.mediaDevices.getUserMedia=async()=>({getTracks:()=>[{stop(){}}]});
 window.SpeechRecognition=class{start(){setTimeout(()=>{const result=[{transcript:'背景换成浅蓝色'}];result.isFinal=true;this.onresult({resultIndex:0,results:[result]});},20)}stop(){this.onend?.()}};
});
let calls=0;
await page.route('**/api/prompt/polish',route=>{calls++;return route.fulfill({json:{prompt:'保留商品外观，使用浅蓝背景和柔和自然光。'}})});
try{
 await page.goto('http://127.0.0.1:8142');await page.locator('#brief').fill('制作商品图');
 await page.getByRole('button',{name:'语音输入',exact:true}).click();
 await page.waitForFunction(()=>document.querySelector('#brief').value.includes('背景换成浅蓝色'));
 await page.getByRole('button',{name:'停止语音输入'}).click();
 const original=await page.locator('#brief').inputValue();
 await page.getByRole('button',{name:'提示词润色'}).click();await page.locator('.polish-suggestion').waitFor();
 assert.equal(await page.locator('#brief').inputValue(),original);
 await page.getByRole('button',{name:'应用到输入框'}).click();assert.equal(await page.locator('#brief').inputValue(),'保留商品外观，使用浅蓝背景和柔和自然光。');assert.equal(calls,1);
 await page.setViewportSize({width:390,height:844});assert.equal(await page.evaluate(()=>document.documentElement.scrollWidth>innerWidth),false);
 console.log('Voice append/stop, polish preview/apply, single request and mobile passed with mocks.');
}finally{await browser.close();}
