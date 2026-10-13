# Final Step8 supplemental review diff

Later snapshot-to-current diffs below supersede the corresponding earlier sections. Review current files for final integration. No commits; user dirty changes preserved.

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/App.jsx
```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/App.jsx', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/App.jsx"
index 6e5575e..75f53a6 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/App.jsx"
@@ -1,7 +1,7 @@
 import {useEffect, useRef, useState} from 'react';
 import {applyReferenceCopy} from './referenceCopy';
 import {expandReferenceNavigation} from './referenceNavigation';
-import {normalizeRoute} from './pageRoutes';
+import {normalizeRoute,legacyRouteTarget} from './pageRoutes';
 import {applyProductPages} from './productPages';
 import {createAttachmentManager} from './attachmentPreview';
 import {createDefaultCreationParameters} from './creationParameters';
@@ -15,7 +15,7 @@ const readRoute=()=>normalizeRoute(location.hash);
 function PreparedFrame({frameRef,page,initialize}){
   const [result,setResult]=useState({ready:false});
   return <div className="page-frame" aria-busy={isPagePreparing(result)}>
-    <iframe ref={frameRef} allow="microphone" title="电商创作静态预览" src={'/pages/'+page+'.html'} data-ready={result.ready} aria-hidden={!result.ready} tabIndex={result.ready?0:-1} onLoad={event=>setResult(prepareFrame(event.currentTarget,[applyReferenceCopy,initialize,expandReferenceNavigation]))} sandbox="allow-same-origin allow-scripts allow-downloads allow-popups"/>
+    <iframe ref={frameRef} allow="microphone" title="电商创作工作台" src={'/pages/'+page+'.html'} data-ready={result.ready} aria-hidden={!result.ready} tabIndex={result.ready?0:-1} onLoad={event=>setResult(prepareFrame(event.currentTarget,[applyReferenceCopy,initialize,expandReferenceNavigation]))} sandbox="allow-same-origin allow-scripts allow-downloads allow-popups"/>
     {!result.ready&&<PageLoading message={result.message}/>}
   </div>;
 }
@@ -41,7 +41,7 @@ export function App(){
   const frameRef=useRef(null);
   useEffect(()=>{
     const disposeFrame=()=>{frameRef.current?.__disposeCreationControls?.();frameRef.current?.__disposeComposer?.();frameRef.current?.__disposeLibrary?.();frameRef.current?.__disposeProductPages?.()};
-    const update=()=>{const next=readRoute();disposeFrame();if(location.hash!=='#'+next)history.replaceState(null,'','#'+next);setRoute(next)};
+    const update=()=>{const legacy=legacyRouteTarget(location.hash);if(legacy){location.replace(legacy);return}const next=readRoute();disposeFrame();if(location.hash!=='#'+next)history.replaceState(null,'','#'+next);setRoute(next)};
     const resize=()=>{const next=innerWidth<=640;if(next===mobileRef.current)return;disposeFrame();mobileRef.current=next;setMobile(next)};
     const receive=e=>{if(e.origin!==location.origin)return;if(e.data?.type==='navigate'&&typeof e.data.route==='string')location.hash=normalizeRoute(e.data.route)};
     const unload=()=>attachments.current?.dispose();
@@ -49,6 +49,11 @@ export function App(){
     addEventListener('hashchange',update);addEventListener('resize',resize);addEventListener('message',receive);addEventListener('pagehide',unload);
     return()=>{disposeFrame();releaseCreationSession(attachments.current);removeEventListener('hashchange',update);removeEventListener('resize',resize);removeEventListener('message',receive);removeEventListener('pagehide',unload)};
   },[]);
-  const page=route+(mobile&&['apps','generator','workspace','account','console'].includes(route)?'-mobile':'');
-  return <PreparedFrame key={page} frameRef={frameRef} page={page} initialize={frame=>applyProductPages(frame,{draft,mode,selectedExample,pendingCreationFocus,sourceTarget,parameters,realChat:realChat.current,attachments:attachments.current,librarySession:librarySession.current,navigate:value=>{location.hash=normalizeRoute(value)}})}/>;
+  const [routePage,query='']=route.split('?');
+  const page=routePage+(mobile&&['apps','generator','workspace','account','console'].includes(routePage)?'-mobile':'');
+  const conversationId=routePage==='generator'?new URLSearchParams(query).get('conversation'):null;
+  return <PreparedFrame key={page+'?'+query} frameRef={frameRef} page={page} initialize={frame=>{
+    if(conversationId){mode.current='0';sourceTarget.current=new URLSearchParams(query).get('message')}
+    return applyProductPages(frame,{draft,mode,selectedExample,pendingCreationFocus,sourceTarget,conversationId,parameters,realChat:realChat.current,attachments:attachments.current,librarySession:librarySession.current,navigate:value=>{location.hash=normalizeRoute(value)}});
+  }}/>;
 }

```

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/pageRoutes.js
```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/pageRoutes.js', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/pageRoutes.js', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/pageRoutes.js "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/pageRoutes.js"
index b41ac97..5b5acae 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/pageRoutes.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/pageRoutes.js"
@@ -3,8 +3,21 @@ export const primaryNavigation = [
   ['电商工具', 'apps'], ['素材库', 'workspace'],
 ];
 const pages = new Set(['explore','generator','apps','workspace','account','models','console']);
+const legacyPages = new Set(['tasks','confirmations','create','manufacturing','listing','sourcing','files','connections','audit','usage','templates','detail-pages']);
+export function legacyRouteTarget(value=''){
+  const [page,query='']=String(value).replace(/^#?\/?/,'').split('?');
+  if(!legacyPages.has(page))return null;
+  const id=new URLSearchParams(query).get('id');
+  return '/legacy/#/'+page+(id&&/^[\w-]{1,200}$/.test(id)?'?id='+encodeURIComponent(id):'');
+}
 export function normalizeRoute(value = '') {
-  const route = value.replace(/^#?\/?/, '');
+  const [raw,query=''] = String(value).replace(/^#?\/?/, '').split('?');
+  const route = raw==='agent'?'generator':raw==='dashboard'?'console':raw;
+  if(route==='generator'){
+    const params=new URLSearchParams(query),id=params.get('conversation'),message=params.get('message');
+    const valid=value=>typeof value==='string'&&/^[\w-]{1,200}$/.test(value);
+    return 'generator'+(valid(id)?'?conversation='+encodeURIComponent(id)+(valid(message)?'&message='+encodeURIComponent(message):''):'');
+  }
   if (pages.has(route)) return route;
   if (route === 'workflow' || route === 'post' || route.startsWith('detail')) return 'apps';
   if (route.startsWith('account-published')) return 'workspace';

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/services/detail_chat.py
```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/detail_chat.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/services/detail_chat.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/detail_chat.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/services/detail_chat.py"
index 57814d7..f67a154 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/detail_chat.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/services/detail_chat.py"
@@ -17,10 +17,18 @@ def wants_product_asset_workflow(text):
     """Yield whole product-asset planning to the main Agent orchestrator."""
     assets=bool(re.search(r'素材|套图|图组',text))
     planning=bool(re.search(r'规划|策划|素材(?:计划|方案)',text))
-    singular=bool(re.search(r'(?<![\d第])(?:一|1)\s*张',text))
     whole_set=bool(re.search(r'全套|整套|套图|图组|成套|(?:[2-9]|[1-9]\d+)\s*张|[二三四五六七八九十百两]+\s*张',text))
     creation=bool(re.search(r'做|制作|生成|设计',text))
-    return assets and ((planning and not singular) or (whole_set and creation))
+    visual=bool(re.search(r'主图|商品图|详情图|素材|海报|套图|图组',text))
+    explicit_price=bool(re.search(r'价格|产品价格|价格信息|单价|price',text,re.I))
+    return (assets and (planning or (whole_set and creation))) or (
+        creation and visual and explicit_price
+    )
+
+
+def is_multi_image_request(text):
+    return bool(re.search(r'全套|整套|套图|多角度|[二三四五六七八九十]+\s*张',text)
+                or any(int(n)>1 for n in re.findall(r'(\d+)\s*张',text)))
 
 
 def route(request,session,repository,conversation_id,user_message,content,files):
@@ -31,11 +39,14 @@ def route(request,session,repository,conversation_id,user_message,content,files)
     if (previous.get('detail_image_request') or previous.get('template_selection_request') or previous.get('reference_role_request')) and re.search(r'不用做|不要做|取消|先别做|不做了',content):
         return {'type':'chat','text':'已取消这次详情长图制作。'}
     if re.search(r'不要|不用|不做|先别|怎么|如何|有哪些',content):return None
-    if wants_product_asset_workflow(content):return None
     from app.services.template_selection import select_template,selection_message
+    selected=select_template(content)
+    if '分屏' not in content and selected is not None and is_multi_image_request(content):
+        return {'type':'chat','text':'当前这些入口只接通单张预览，完整套图流程尚未接通。我没有将你的多张要求改成单张任务。可以先明确要求一张预览，或保留整套需求等待接入。'}
     pending=previous.get('template_selection_request') or previous.get('reference_role_request')
     explicit=bool(re.search(r'模板\s*[:：]',content))
-    matched_request=bool(re.search(r'做|制作|生成|设计|来一|换背景',content) and select_template(content))
+    if wants_product_asset_workflow(content) and not explicit:return None
+    matched_request=bool(re.search(r'做|制作|生成|设计|来一|换背景',content) and selected)
     visual_request=bool(re.search(r'做|制作|生成|设计|来一|换背景',content) and re.search(r'主图|商品图|模特图|场景图|二创|A\+|换背景',content,re.I))
     if not wants_detail(content) and not explicit and not matched_request and not visual_request and not pending and not (incoming and previous.get('detail_image_request')):return None
     if pending or (incoming and previous.get('detail_image_request')):
@@ -43,7 +54,7 @@ def route(request,session,repository,conversation_id,user_message,content,files)
     selected=select_template(content)
     if '分屏' not in content and selected is None:
         return {'type':'chat','text':selection_message(),'template_selection_request':True,'detail_request':content}
-    if '分屏' not in content and (re.search(r'全套|整套|套图|多角度|[二三四五六七八九十]+张',content) or any(int(n)>1 for n in re.findall(r'(\d+)\s*张',content))):
+    if '分屏' not in content and is_multi_image_request(content):
         return {'type':'chat','text':'当前这些入口只接通单张预览，完整套图流程尚未接通。我没有将你的多张要求改成单张任务。可以先明确要求一张预览，或保留整套需求等待接入。'}
     images=incoming
     if previous.get('reference_role_request'):

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/api/agent.py
```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/agent.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/api/agent.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/agent.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/api/agent.py"
index 147214d..11ed655 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/agent.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/api/agent.py"
@@ -451,7 +451,9 @@ def send_agent_message(
         session.commit()
 
         from app.services.detail_chat import route as route_detail_chat
-        detail_answer = route_detail_chat(request,session,repository,conversation_id,user_message,payload.content,files)
+        detail_answer = None if source_task_id else route_detail_chat(
+            request, session, repository, conversation_id, user_message, payload.content, files
+        )
         if detail_answer is not None:
             assistant_message=repository.append_message(conversation_id,MessageRole.ASSISTANT,detail_answer)
             session.commit()

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_skill_entries.py
```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/test_skill_entries.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_skill_entries.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/test_skill_entries.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/tests/test_skill_entries.py"
index a72ad83..e2e4002 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-routing-ab98844a30db46a5bc5f8846d9bf0097/test_skill_entries.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/tests/test_skill_entries.py"
@@ -84,8 +84,12 @@ def test_missing_style_can_be_uploaded_in_next_turn(setup):
     answer=client.post(url,json={'content':'商品图：1，风格图：2','model_mode':'manual-luna','file_ids':[style['id']]}).json()['assistant']['content']
     assert answer['native_job_id'] and not calls
 
-def test_full_suite_request_is_not_silently_reduced_to_preview(setup):
+@pytest.mark.parametrize('request_text', [
+    '生成21张亚马逊A+整套图',
+    '制作整套亚马逊A+套图',
+])
+def test_full_suite_request_is_not_silently_reduced_to_preview(setup, request_text):
     client,calls,file,app=setup
     cid=client.post('/api/conversations',json={'title':'全套','model_mode':'manual-luna'}).json()['id']
-    answer=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':'生成21张亚马逊A+整套图','model_mode':'manual-luna','file_ids':[file['id']]}).json()['assistant']['content']
+    answer=client.post(f'/api/conversations/{cid}/agent/messages',json={'content':request_text,'model_mode':'manual-luna','file_ids':[file['id']]}).json()['assistant']['content']
     assert '尚未接通' in answer['text'] and not answer.get('native_job_id') and not calls

```

## CURRENT C:/Users/30290/Desktop/电商部署/runninghub-clone/tests/page-routes.test.mjs
```
import test from 'node:test';
import assert from 'node:assert/strict';
import {normalizeRoute,primaryNavigation} from '../src/pageRoutes.js';
import * as routeHelpers from '../src/pageRoutes.js';
import {examples,toolsCatalog} from '../src/productCatalog.js';
import {existsSync} from 'node:fs';

test('legacy bookmarks reach a relevant consolidated page',()=>{
  for(const [oldPage,newPage] of Object.entries({home:'explore',workflow:'apps',post:'apps','detail-results':'apps','account-published-posts':'workspace','account-favorites-workflows':'explore','workspace-models':'models','console-logs':'console'})) {
    assert.equal(normalizeRoute('#'+oldPage),newPage);
    assert.equal(normalizeRoute('#/'+oldPage),newPage);
  }
  assert.equal(normalizeRoute('#unknown'),'explore');
  primaryNavigation.forEach(([,route])=>assert.equal(normalizeRoute(route),route));
});

test('conversation deep links preserve only validated navigation identifiers',()=>{
  assert.equal(normalizeRoute('#/agent?conversation=chat-123&message=msg-4'),'generator?conversation=chat-123&message=msg-4');
  assert.equal(normalizeRoute('#generator?conversation=chat-123&token=secret&redirect=https://evil.test'),'generator?conversation=chat-123');
  assert.equal(normalizeRoute('#generator?conversation=%3Cscript%3E&message=m1'),'generator');
  assert.equal(normalizeRoute('#generator?message=m1'),'generator');
  assert.equal(normalizeRoute('#workspace?token=secret'),'workspace');
  assert.equal(normalizeRoute('#/dashboard'),'console');
});

test('old task bookmarks preserve task identity in the explicit legacy workbench',()=>{
  assert.equal(typeof routeHelpers.legacyRouteTarget,'function');
  assert.equal(routeHelpers.legacyRouteTarget('#/tasks?id=task-123&token=secret'),'/legacy/#/tasks?id=task-123');
  assert.equal(routeHelpers.legacyRouteTarget('#/confirmations'),'/legacy/#/confirmations');
  assert.equal(routeHelpers.legacyRouteTarget('#generator?conversation=c'),null);
  assert.equal(routeHelpers.legacyRouteTarget('#/agent?conversation=c'),null);
  assert.equal(routeHelpers.legacyRouteTarget('#https://evil.test'),null);
});
test('shared examples use existing local reference assets with unique identities',()=>{
  assert.equal(new Set(examples.map(item=>item.id)).size,examples.length);
  for(const example of examples)assert.ok(existsSync(new URL('../public'+example.image,import.meta.url)),example.image);
  assert.equal(new Set(toolsCatalog.map(item=>item.id)).size,toolsCatalog.length);
});


```

## CURRENT C:/Users/30290/Desktop/电商部署/runninghub-clone/tests/support/frontend-http-acceptance.mjs
```
// Run only against the isolated pytest server, never the user's live account.
import assert from 'node:assert/strict';
import {createBackendClient} from '../../src/backendClient.js';
import {createChatSession} from '../../src/realChatState.js';
const base=process.argv[2];
assert.equal(new URL(base).hostname,'127.0.0.1');
const probe=await fetch(base+'/api/health');
assert.equal(probe.headers.get('x-isolated-acceptance'),'step8-no-paid-provider');
let cookie='';
async function transport(path,options={}){
  const response=await fetch(base+path,{...options,headers:{...options.headers,...(cookie?{cookie}:{})}});
  assert.equal(response.headers.get('x-isolated-acceptance'),'step8-no-paid-provider');
  const next=response.headers.getSetCookie();if(next.length)cookie=next.map(v=>v.split(';')[0]).join('; ');
  return response;
}
const api=createBackendClient(transport);
const shell=await transport('/');
assert.equal(shell.status,200);assert.equal(shell.headers.get('cache-control'),'no-store');
const shellText=await shell.text();
const entry=shellText.match(/src="(\/assets\/[^" ]+\.js)"/);
assert.ok(entry,'built new UI shell must reference its actual JavaScript');
assert.equal((await transport(entry[1])).status,200);
const frame=await transport('/pages/generator.html');
assert.equal(frame.status,200);assert.equal(frame.headers.get('cache-control'),'no-store');
assert.equal((await transport('/assets/not-a-real-build.js')).status,404);
const legacy=await transport('/legacy/');assert.equal(legacy.status,200);
assert.match(await legacy.text(),/1688/);
await assert.rejects(api.getSession(),e=>e.status===401);
await api.login('isolated-step8-only');
assert.equal((await api.getSession()).user.id,'pilot');
const c=await api.createConversation({title:'隔离端到端验收：不是实际商品',model_mode:'manual-luna'});
const memory=await api.createMemory({scope:'shop',subject:'隔离店铺偏好',source:'隔离验收手动输入',fields:{style:'白底简洁'}});
assert.equal(memory.status,'pending');
const confirmed=await api.confirmMemory(memory.id,{version:memory.version});
assert.equal(confirmed.status,'confirmed');
await assert.rejects(api.confirmMemory(memory.id,{version:memory.version}),e=>e.status===409);
const imageBytes=await (await transport('/isolated-source.png')).arrayBuffer();
const source=await api.uploadImage(new File([imageBytes],'isolated-source.png',{type:'image/png'}));
const cap=await api.getImageCapabilities();
const ready=await api.prepareImage({brief:'隔离验收主图',image_type:'main',size:'1024x1024',references:[{file_id:source.id,role:'product'}]});
assert.equal(ready.valid,true);
const job=await api.createImageJob({request_id:'step8-http',conversation_id:c.id,reference_file_id:source.id,brief:'隔离验收主图',image_type:'main',size:'1024x1024',max_iterations:0,configuration_revision:cap.model.configuration_revision});
assert.equal(job.status,'waiting_confirmation');
assert.equal((await api.getImageJob(job.id)).attempts.length,0);
// Explicit approval belongs only to this disposable test account and fake provider.
await api.approveImageJob(job.id,{version:job.approval.version});
let result;
for(let i=0;i<100;i++){
  result=await api.getImageJob(job.id);
  if(['completed','needs_review','failed_or_uncertain'].includes(result.status))break;
  await new Promise(r=>setTimeout(r,30));
}
assert.equal(result.status,'completed');assert.equal(result.attempts.length,1);
const id=result.attempts[0].file_id;
assert.equal(result.accepted_file_id,null);
const reviewed=await api.reviewImageCandidate(job.id,id,{version:result.review_revision,decision:'accepted'});
assert.equal(reviewed.accepted_file_id,id);
const files=await api.listFiles({conversationId:c.id});
const saved=files.find(f=>f.id===id);
assert.ok(saved?.file_available);assert.equal(saved.source_conversations[0].id,c.id);
const chat=createChatSession({api});await chat.start({conversationId:c.id});
assert.ok(chat.snapshot().files.some(f=>f.id===id));
const download=await transport('/api/files/'+id+'/content');
assert.equal(download.status,200);assert.match(download.headers.get('content-type'),/image\/png/);
assert.ok((await download.arrayBuffer()).byteLength>50);
const bundle=await api.createOfflineBundle({file_ids:[id]});
const media=bundle.media[0];
const product={schema_version:'listing.local.v1',platform:'1688',test_data:true,product_id:'step8-cup',store_name:'隔离测试店',category:'杯具',title:'隔离测试杯',description:'不是真实商品',attributes:{材质:'陶瓷'},minimum_order:1,logistics:{shipping_template:'隔离模板',dispatch_from:'浙江',lead_time:'3天'},media:[{id:'main-image',path:media.path,role:'main',sha256:media.sha256}],skus:[{id:'sku-one',specs:{颜色:'白色'},price:'19.90',stock:10,image_id:'main-image'}]};
const body={material_bundle_id:bundle.id,product};
assert.equal((await api.validateOffline(body)).valid,true);
const offline=await api.createOfflineTask(body);
assert.equal(offline.published,false);assert.equal(offline.browser_executed,false);
assert.equal((await transport(offline.preview_url)).status,200);
assert.ok((await api.listOfflineTasks()).some(t=>t.task_id===offline.task_id));
const usage=await api.getUsage({start:'2020-01-01',end:'2099-01-01'});
assert.equal(typeof usage.total_calls,'number');
await api.logout();
await assert.rejects(api.getSession(),e=>e.status===401);
await assert.rejects(api.listFiles(),e=>e.status===401);
console.log('PASS: actual frontend client → HTTP → isolated FastAPI/SQLite → fake provider → image file/source/review → offline preview → logout');


```

## CURRENT C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_frontend_http_acceptance.py
```
"""Actual JS frontend client against isolated HTTP; no real user data or providers."""
from io import BytesIO
from pathlib import Path
import shutil
import socket
import subprocess
from threading import Thread
import time

from PIL import Image
import uvicorn

from app.config import Settings
from app.main import create_app
from app.services.ecommerce_generation.contracts import Plan, Review


def test_frontend_client_to_real_http_image_and_offline_flow(tmp_path, monkeypatch):
    import app.api.ecommerce_jobs as api
    from app.services.ecommerce_generation.engine import Engine

    root = Path(__file__).resolve().parents[3]
    frontend = root / 'runninghub-clone'
    calls = []
    image = BytesIO()
    Image.new('RGB', (100, 100), 'white').save(image, format='PNG')
    raw = image.getvalue()

    class FakeProvider:
        def __init__(self, settings):
            pass

        def plan(self, directory, request, source):
            calls.append('plan')
            return Plan(category='home', identity=['隔离测试白色杯'], art_direction='隔离测试', copy=[{'id': 'title', 'text': 'TEST'}])

        def image(self, directory, prompt, refs, size):
            calls.append('image')
            directory.mkdir(parents=True)
            path = directory / 'isolated.png'
            path.write_bytes(raw)
            return path

        def review(self, directory, request, plan, original, path, rows):
            calls.append('review')
            return Review(product_status='consistent', layout_status='consistent', issues=[], text=[{'id': 'title', 'box': [0, .1, 1, .2], 'observed': 'TEST', 'legible': True, 'ocr_indices': [0]}])

        def close(self):
            pass

    # OCR and model HTTP are the only external replacements. Engine/store/file APIs stay real.
    def fake_ocr(path):
        return [{'box': [[0, 10], [100, 10], [100, 20], [0, 20]], 'text': 'TEST', 'confidence': .99}]

    monkeypatch.setattr(api, 'Providers', FakeProvider)
    monkeypatch.setattr(api, 'Engine', lambda store, provider, persist: Engine(store, provider, persist, ocr=fake_ocr))
    settings = Settings(_env_file=None, database_url=f'sqlite:///{tmp_path}/test.db', storage_dir=tmp_path/'storage', frontend_dist_dir=root/'1688-agent-workbench/dist', frontend_next_dist_dir=frontend/'dist/client', internal_access_token='isolated-step8-only', safety_hash_secret='isolated-step8-secret', ecommerce_generation_enabled=True, ecommerce_image_key='fake-only', ecommerce_vision_key='fake-only')
    app = create_app(settings, model_gateway_factory=lambda _: (_ for _ in ()).throw(AssertionError('unexpected model call')))

    @app.middleware('http')
    async def isolated_header(request, call_next):
        from fastapi.responses import Response
        if request.url.path == '/isolated-source.png':
            response = Response(raw, media_type='image/png')
        else:
            response = await call_next(request)
        response.headers['x-isolated-acceptance'] = 'step8-no-paid-provider'
        return response

    with socket.socket() as listener:
        listener.bind(('127.0.0.1', 0))
        listener.listen(16)
        port = listener.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, log_level='error'))
        thread = Thread(target=server.run, kwargs={'sockets': [listener]}, daemon=True)
        thread.start()
        try:
            for _ in range(100):
                if server.started:
                    break
                time.sleep(.03)
            assert server.started
            result = subprocess.run([shutil.which('node'), str(frontend/'tests/support/frontend-http-acceptance.mjs'), f'http://127.0.0.1:{port}'], capture_output=True, text=True, encoding='utf-8', timeout=35)
            assert result.returncode == 0, result.stdout + result.stderr
            assert 'PASS: actual frontend client' in result.stdout
            assert calls == ['plan', 'image', 'review']
        finally:
            server.should_exit = True
            thread.join(10)
            assert not thread.is_alive()


```

