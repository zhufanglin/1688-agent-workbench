import assert from 'node:assert/strict';
import {createRequire} from 'node:module';
const {chromium}=createRequire(import.meta.url)(process.env.PLAYWRIGHT_MODULE||'playwright');
const browser=await chromium.launch({channel:'msedge',headless:true});
try {
 const page=await browser.newPage({viewport:{width:1440,height:900}});
 const models=[['configured-default','当前默认模型',['1024x1024']],['seedream-5-lite','Seedream 5.0 Lite',['2048x2048']],['seedream-4-5','Seedream 4.5',['2048x2048']],['seedream-4-0','Seedream 4.0',['1024x1024','2048x2048']]].map(([id,label,main])=>({id,label,ready:true,sizes:{main,detail:['1440x3120']}}));
 await page.route('**/api/**',route=>{
  const path=new URL(route.request().url()).pathname;
  return route.fulfill({json:path==='/api/session'?{authenticated:true,user:{id:'test'}}:path==='/api/ecommerce-jobs/configuration'?{ready:true,image_model:'当前默认模型',image_models:models}:[]});
 });
 await page.goto('http://127.0.0.1:8131/#/agent');
 await page.getByRole('button',{name:'商品主图',exact:true}).click();
 const picker=page.getByRole('button',{name:'选择生图模型',exact:true});
 await picker.waitFor();
 assert.match(await picker.innerText(),/当前默认模型/);
 await picker.click();
 await page.getByRole('option',{name:'Seedream 5.0 Lite',exact:true}).click();
 await page.getByText('所选模型不支持当前尺寸，请重新选择尺寸。',{exact:true}).waitFor();
 await page.getByRole('button',{name:'选择生成尺寸',exact:true}).click();
 await page.getByRole('option',{name:'2048x2048',exact:true}).click();
 assert.match(await page.getByRole('button',{name:'选择生成尺寸',exact:true}).innerText(),/2048x2048/);
 assert.equal(await page.getByText('所选模型不支持当前尺寸，请重新选择尺寸。',{exact:true}).count(),0);
 await picker.click();
 assert.equal(await page.getByRole('option').count(),4);
 await page.keyboard.press('Escape');
 console.log('Model options preserve default and require explicit supported size');
}finally{await browser.close();}
