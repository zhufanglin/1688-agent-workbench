import { createRequire } from 'node:module';
import assert from 'node:assert/strict';
import { createServer } from 'vite';
const require = createRequire(import.meta.url);
const { chromium } = require(process.env.PLAYWRIGHT_MODULE || 'playwright');
const server = await createServer({ server: { port: 5199, strictPort: true } });
await server.listen();
const browser = await chromium.launch({ channel: 'msedge', headless: true });
try {
 for (const width of [390, 798, 1280]) {
  const page = await browser.newPage({ viewport: { width, height: 850 } });
  page.on('pageerror', e => console.log(e.message));
  await page.route('**/fixture', r => r.fulfill({ contentType: 'text/html', body: `<html><div id="root"></div><script type="module">
import RefreshRuntime from '/@react-refresh'; RefreshRuntime.injectIntoGlobalHook(window); window.$RefreshReg$=()=>{};window.$RefreshSig$=()=>t=>t;window.__vite_plugin_react_preamble_installed__=true;
const React = (await import('/node_modules/.vite/deps/react.js')).default;
const {createRoot}=(await import('/node_modules/.vite/deps/react-dom_client.js')).default;
const {ImageAssetBoard}=await import('/src/components/agent/ImageAssetBoard.jsx');
await import('/src/styles.css');
let item={image_call_id:'im1',slot_key:'main-1',version:1,status:'completed',review_status:'pending',file_available:true,file_url:'data:image/svg+xml,<svg xmlns="http://www.w3.org/2000/svg" width="100" height="100"/>',prompt:'商品说明'.repeat(100)};
window.calls=[];
const client={listImages:async()=>[{...item}],acceptImage:async id=>{window.calls.push(['accept',id]);item.accepted=true;item.review_status='accepted'},rejectImage:async id=>{window.calls.push(['reject',id]);item.accepted=false;item.review_status='rejected'}};
createRoot(document.getElementById('root')).render(React.createElement(ImageAssetBoard,{taskId:'t1',plan:{main_images:[{slot_key:'main-1',purpose:'主图',prompt_brief:'商品规划'}]},client}));
</script></html>` }));
  await page.goto('http://localhost:5199/fixture');
  const accept=page.getByRole('button',{name:'采用此版本'});
  await accept.waitFor();
  page.once('dialog', d=>d.dismiss()); await accept.click();
  assert.deepEqual(await page.evaluate(()=>window.calls),[]);
  page.once('dialog', d=>d.accept()); await accept.click();
  await page.getByText('已采用',{exact:true}).waitFor();
  assert.equal(await accept.isDisabled(),true);
  page.once('dialog', d=>d.accept()); await page.getByRole('button',{name:'拒绝此版本'}).click();
  await page.getByText('已放弃',{exact:true}).waitFor();
  assert.deepEqual(await page.evaluate(()=>window.calls),[['accept','im1'],['reject','im1']]);
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`overflow at ${width}`);
  await page.close();
 }
 console.log('Image review cancel/accept/reject and layout passed at 390/798/1280; fake client, no real writes.');
} finally { await browser.close(); await server.close(); }
