import {createRequire} from 'node:module';
import {readFile} from 'node:fs/promises';
import assert from 'node:assert/strict';
const require=createRequire(import.meta.url);
const {chromium}=require(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try{
 const page=await browser.newPage();
 const css=(await readFile(new URL('../src/components/agent/workspace.css',import.meta.url),'utf8'))+(await readFile(new URL('../src/components/agent/workspace-motion.css',import.meta.url),'utf8'));
 await page.setContent(`<style>${css}</style><div class="ai-workspace"><div class="ai-history"><div class="ai-history-row"><button>测试对话</button><button class="ai-conversation-images">图像</button></div></div></div>`);
 const entry=page.locator('.ai-conversation-images');
 assert.equal(await entry.evaluate(e=>getComputedStyle(e).opacity),'0');
 await page.locator('.ai-history-row').hover();
 await page.waitForTimeout(300);
 assert.equal(await entry.evaluate(e=>getComputedStyle(e).opacity),'1');
 await page.mouse.move(1000,700);await page.getByText('测试对话',{exact:true}).focus();await page.waitForTimeout(300);
 assert.equal(await entry.evaluate(e=>getComputedStyle(e).opacity),'1');
 await page.emulateMedia({reducedMotion:'reduce'});
 assert.equal(await entry.evaluate(e=>getComputedStyle(e).transitionDuration),'0s');
 console.log('Hover, keyboard focus, reduced motion passed');
}finally{await browser.close();}
