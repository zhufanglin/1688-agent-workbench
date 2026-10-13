# Step8 review package (pre-task snapshots, not dirty HEAD)

BASE/HEAD 89552c96efd1b02893426c75383b9366e6d603e9 unchanged. Includes 8A/B/launcher/acceptance; routing report/package to follow. No commits.

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/App.jsx

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/App.jsx', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/App.jsx"
index 6e5575e..a78a94d 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/App.jsx
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/App.jsx"
@@ -15,7 +15,7 @@ const readRoute=()=>normalizeRoute(location.hash);
 function PreparedFrame({frameRef,page,initialize}){
   const [result,setResult]=useState({ready:false});
   return <div className="page-frame" aria-busy={isPagePreparing(result)}>
-    <iframe ref={frameRef} allow="microphone" title="电商创作静态预览" src={'/pages/'+page+'.html'} data-ready={result.ready} aria-hidden={!result.ready} tabIndex={result.ready?0:-1} onLoad={event=>setResult(prepareFrame(event.currentTarget,[applyReferenceCopy,initialize,expandReferenceNavigation]))} sandbox="allow-same-origin allow-scripts allow-downloads allow-popups"/>
+    <iframe ref={frameRef} allow="microphone" title="电商创作工作台" src={'/pages/'+page+'.html'} data-ready={result.ready} aria-hidden={!result.ready} tabIndex={result.ready?0:-1} onLoad={event=>setResult(prepareFrame(event.currentTarget,[applyReferenceCopy,initialize,expandReferenceNavigation]))} sandbox="allow-same-origin allow-scripts allow-downloads allow-popups"/>
     {!result.ready&&<PageLoading message={result.message}/>}
   </div>;
 }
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
index b41ac97..f3eb96d 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/pageRoutes.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/pageRoutes.js"
@@ -4,7 +4,13 @@ export const primaryNavigation = [
 ];
 const pages = new Set(['explore','generator','apps','workspace','account','models','console']);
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

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/realChatState.js

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChatState.js', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/realChatState.js', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChatState.js "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/realChatState.js"
index 10d641d..1cb0624 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChatState.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/realChatState.js"
@@ -47,8 +47,9 @@ export function createChatSession({api,persistence={read:()=>({}),write:()=>{}}}
       patch({phase:'ready',checked:true});return true;
     }catch(nextError){if(token!==epoch||nextError.name==='AbortError')return false;error(nextError);if(nextError.status!==401)patch({phase:'error'});return false}
   }
-  async function start(){
+  async function start({conversationId}={}){
     if(locked)return false;
+    if(typeof conversationId==='string'&&/^[\w-]{1,200}$/.test(conversationId))selected=conversationId;
     const {token,options}=begin();patch({phase:'checking',error:'',messages:[],files:[],filesError:'',conversation:null,task:null,confirmation:null});
     try{
       const userId=await identity();const [history,catalog]=await Promise.all([api.listConversations(options),api.listModels(options)]);if(token!==epoch)return false;

```

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/realChat.js

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChat.js', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/realChat.js', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChat.js "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/realChat.js"
index 15a30bc..c045d8b 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/realChat.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/realChat.js"
@@ -10,7 +10,7 @@ const icons={copy:'<rect x="8" y="8" width="12" height="12" rx="2"/><path d="M16
 const actionIcon=(label,action,id,disabled)=>`<button type="button" title="${label}" aria-label="${label}" data-rc-action="${action}" data-rc-id="${esc(id)}"${disabled?' disabled':''}><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5" aria-hidden="true">${icons[action]}</svg></button>`;
 const blankFiles=['file_ids','reference_file_ids'];
 
-export function installRealChat(doc,{chat,getDraft,setDraft,getAttachments,navigate,openLegacy=()=>{},sourceTarget}){
+export function installRealChat(doc,{chat,getDraft,setDraft,getAttachments,navigate,openLegacy=()=>{},sourceTarget,conversationId}){
   const win=doc.defaultView,roots=[...doc.querySelectorAll('.qc-create-agent-input')];
   const style=doc.createElement('style');style.textContent=css;doc.head.append(style);
   const surfaces=roots.map(root=>{const surface=doc.createElement('div');surface.className='rc-agent-surface';surface.style.display=root.style.display;root.style.display='';root.replaceWith(surface);surface.append(root);return surface});
@@ -105,7 +105,7 @@ export function installRealChat(doc,{chat,getDraft,setDraft,getAttachments,navig
     if(action==='assets'){navigate('workspace');return}
     if(action==='legacy'){openLegacy(chat.snapshot().conversation?.id);return}
     if(action==='refresh'){await chat.refresh();return}
-    if(action==='new'){if(chat.newChat())setDraft('');return}
+    if(action==='new'){if(chat.newChat()){setDraft('');navigate('generator')}return}
     if(action==='acknowledge'){chat.acknowledge();return}
     if(action==='model-menu'){menuOpen=!menuOpen;renderModels();return}
     if(action==='model'){modelMode=id;menuOpen=false;renderModels();pickers.find(p=>p.contains(el))?.querySelector('button')?.focus();return}
@@ -142,7 +142,7 @@ export function installRealChat(doc,{chat,getDraft,setDraft,getAttachments,navig
   const unsubscribe=chat.subscribe(render);
   win.addEventListener('click',click,true);win.addEventListener('keydown',key,true);
   win.addEventListener('resize',scheduleLayout);win.addEventListener('input',scheduleLayout);win.visualViewport?.addEventListener('resize',scheduleLayout);
-  void chat.start().then(()=>{started=true;focusSource()});
+  void chat.start({conversationId}).then(()=>{started=true;focusSource()});
   timer=win.setInterval(async()=>{if(polling||disposed||(!current.busy&&!['queued','running'].includes(current.task?.status)))return;polling=true;try{await chat.poll()}finally{polling=false}},1500);
   return ()=>{disposed=true;win.clearInterval(timer);win.cancelAnimationFrame?.(layoutFrame);unsubscribe();chat.suspend();close();hosts.forEach(h=>h.remove());pickers.forEach(h=>h.remove());surfaces.forEach((surface,index)=>{roots[index].style.display=surface.style.display;surface.replaceWith(roots[index])});style.remove();win.removeEventListener('click',click,true);win.removeEventListener('keydown',key,true);win.removeEventListener('resize',scheduleLayout);win.removeEventListener('input',scheduleLayout);win.visualViewport?.removeEventListener('resize',scheduleLayout)};
 }

```

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/productPages.js

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/productPages.js', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/productPages.js', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/productPages.js "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/productPages.js"
index 27670a1..f38a80e 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/productPages.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/productPages.js"
@@ -30,7 +30,7 @@ const gallery = list => `<div class="ia-gallery">${list.map(item=>`<article clas
 const templateGallery = list => `<div class="ia-template-grid">${list.map(item=>`<article class="ia-template-card"><div><span class="ia-status">${escape(item.validationStatus)}</span><h3>${escape(item.title)}</h3><small>${escape(item.category)} · ${escape(item.productTypes)}</small></div><p>${escape(item.description)}</p><p class="ia-spec">${escape(item.recommendedSize)}</p>${button('查看详情与准备清单','template-preview',item.id)}</article>`).join('')}</div>`;
 const tabs = (labels, action, current) => `<div class="ia-tabs">${labels.map(label=>`<button type="button" data-ia-action="${action}" data-ia-value="${label}" aria-pressed="${label===current}">${label}</button>`).join('')}</div>`;
 
-export function applyProductPages(frame, {draft, mode, selectedExample, pendingCreationFocus, parameters, attachments, librarySession, realChat, navigate,sourceTarget={current:null}}) {
+export function applyProductPages(frame, {draft, mode, selectedExample, pendingCreationFocus, parameters, attachments, librarySession, realChat, navigate,sourceTarget={current:null},conversationId}) {
   const doc=frame.contentDocument, win=doc.defaultView;
   const $=selector=>doc.querySelector(selector), $$=selector=>[...doc.querySelectorAll(selector)];
   const page=doc.body.dataset.page.replace(/-mobile$/,'');
@@ -44,7 +44,7 @@ export function applyProductPages(frame, {draft, mode, selectedExample, pendingC
   frame.__disposeProductPages=()=>{disposeBusiness();disposeImagePreparation();close()};
   const businessOptions={api:backendConnection,navigate:route=>{disposeBusiness();navigate(route)},
     openSource:async id=>{disposeBusiness();return openAssetSource({chat:realChat,setMode:v=>{mode.current=v},setTarget:v=>{sourceTarget.current=v},navigate},id)},
-    openLegacy:id=>frame.ownerDocument.defaultView.open('http://127.0.0.1:8131/#/tasks?id='+encodeURIComponent(id),'_blank','noopener'),
+    openLegacy:id=>frame.ownerDocument.defaultView.open('/legacy/#/tasks?id='+encodeURIComponent(id),'_blank','noopener'),
     openImages:anchor=>{disposeBusiness();disposeImagePreparation();disposeImagePreparation=openImagePreparation(doc,{api:backendConnection,draft:draft.current,parameters:parameters.current,attachments:attachments.getItems(),anchor,openAssets:()=>navigate('workspace')})},
     openListing:anchor=>{disposeBusiness();disposeBusiness=openOfflineListing(doc,{api:backendConnection,navigate},anchor)}};
   const note=message=>{let region=$('.clone-toast');if(!region){region=doc.createElement('div');region.className='clone-toast';region.setAttribute('role','status');doc.body.append(region)}region.textContent=message};
@@ -142,7 +142,7 @@ export function applyProductPages(frame, {draft, mode, selectedExample, pendingC
   if(page==='console'){main('<h1>任务与经营数据</h1><div data-business-center></div>');frame.__disposeLibrary=mountBusinessCenter($('[data-business-center]'),businessOptions)}
   if(page==='workspace'){
     const assetStyle=doc.createElement('style');assetStyle.textContent=libraryCss+'\n'+assetCss;doc.head.append(assetStyle);
-    const disposeAssets=installAssetLibrary(doc,{api:backendConnection,navigate,openSource:(id,messageId)=>openAssetSource({chat:realChat,setMode:value=>{mode.current=value},setTarget:value=>{sourceTarget.current=value},navigate},id,messageId),openLegacy:()=>frame.ownerDocument.defaultView.open('http://127.0.0.1:8131/#/files','_blank','noopener')});
+    const disposeAssets=installAssetLibrary(doc,{api:backendConnection,navigate,openSource:(id,messageId)=>openAssetSource({chat:realChat,setMode:value=>{mode.current=value},setTarget:value=>{sourceTarget.current=value},navigate},id,messageId),openLegacy:()=>frame.ownerDocument.defaultView.open('/legacy/#/files','_blank','noopener')});
     frame.__disposeLibrary=()=>{disposeAssets();assetStyle.remove()};
   }
   if(page==='account') {
@@ -169,8 +169,8 @@ export function applyProductPages(frame, {draft, mode, selectedExample, pendingC
     selectMode(mode.current);
     frame.__disposeCreationControls?.();
     creationControls=installCreationControls(doc,{parameters,attachments,getDraft:()=>{const input=visibleInput();if(input)creation.setDraft(readCreationDraft(input));return draft.current},note});
-    const disposeAgentPreview=installAgentPreview(doc,{navigate,onMemory:anchor=>{disposeBusiness();disposeBusiness=openBusinessCenter(doc,{...businessOptions,kind:'memory'},anchor)},onContinue:realChat?async id=>{selectMode('0');const ok=await realChat.select(id);if(!ok)note(realChat.snapshot().busy?'请等待当前请求结束后切换对话。':'读取对话失败，请刷新记录。')}:undefined});
-    const disposeRealChat=realChat?installRealChat(doc,{chat:realChat,navigate,sourceTarget,openLegacy:id=>frame.ownerDocument.defaultView.open('http://127.0.0.1:8131/#/agent'+(id?'?conversation='+encodeURIComponent(id):''),'_blank','noopener'),getDraft:()=>draft.current,getAttachments:()=>attachments.getItems(),setDraft:text=>{creation.setDraft(text);writeDraftToVisibleInput({focus:true})}}):()=>{};
+    const disposeAgentPreview=installAgentPreview(doc,{navigate,onMemory:anchor=>{disposeBusiness();disposeBusiness=openBusinessCenter(doc,{...businessOptions,kind:'memory'},anchor)},onContinue:realChat?async id=>{selectMode('0');const ok=await realChat.select(id);if(ok)navigate('generator?conversation='+encodeURIComponent(id));else note(realChat.snapshot().busy?'请等待当前请求结束后切换对话。':'读取对话失败，请刷新记录。')}:undefined});
+    const disposeRealChat=realChat?installRealChat(doc,{chat:realChat,navigate,sourceTarget,conversationId,openLegacy:id=>frame.ownerDocument.defaultView.open('/legacy/#/agent'+(id?'?conversation='+encodeURIComponent(id):''),'_blank','noopener'),getDraft:()=>draft.current,getAttachments:()=>attachments.getItems(),setDraft:text=>{creation.setDraft(text);writeDraftToVisibleInput({focus:true})}}):()=>{};
     frame.__disposeCreationControls=()=>{disposeImagePreparation();disposeRealChat();disposeAgentPreview();creationControls?.dispose();creationControls=null};
     renderSelectedExampleCards();
     revealSelectedExample();
@@ -255,7 +255,7 @@ export function applyProductPages(frame, {draft, mode, selectedExample, pendingC
       const result=validateCreationPreparation({draft:draft.current,attachments:attachments.getItems()});
       note(result.valid?'仅已准备本地需求，未创建任务。':result.message);
     }
-    if(action==='new-draft'){if(realChat&&!realChat.newChat()){note('当前请求正在处理，请稍后新建。');return}resetCreationSession({creation,parameters,attachments});$$('[contenteditable=true]').forEach(input=>{input.textContent='';input.classList.add('prompt-editable-empty');input.dispatchEvent(new win.Event('input',{bubbles:true}))});renderSelectedExampleCards();creationControls?.renderAttachments();creationControls?.updateParameterTriggers();writeDraftToVisibleInput({focus:true});note('已清空草稿；历史对话和任务仍保留。')}
+    if(action==='new-draft'){if(realChat&&!realChat.newChat()){note('当前请求正在处理，请稍后新建。');return}resetCreationSession({creation,parameters,attachments});$$('[contenteditable=true]').forEach(input=>{input.textContent='';input.classList.add('prompt-editable-empty');input.dispatchEvent(new win.Event('input',{bubbles:true}))});renderSelectedExampleCards();creationControls?.renderAttachments();creationControls?.updateParameterTriggers();writeDraftToVisibleInput({focus:true});sourceTarget.current=null;note('已清空草稿；历史对话和任务仍保留。');navigate('generator')}
     if(action==='mode'){
       selectMode(value);
     }

```

## C:/Users/30290/Desktop/电商部署/runninghub-clone/src/assetSource.js

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/assetSource.js', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/src/assetSource.js', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/assetSource.js "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/assetSource.js"
index 74e2723..272ed6d 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/assetSource.js
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/src/assetSource.js"
@@ -1,5 +1,5 @@
 export async function openAssetSource({chat,setMode,setTarget,navigate},conversationId,messageId=null){
   if(!chat||chat.snapshot().busy)return false;
   if(!await chat.select(conversationId))return false;
-  setMode('0');setTarget(messageId);navigate('generator');return true;
+  setMode('0');setTarget(messageId);navigate('generator?conversation='+encodeURIComponent(conversationId)+(messageId?'&message='+encodeURIComponent(messageId):''));return true;
 }

```

## C:/Users/30290/Desktop/电商部署/runninghub-clone/vite.config.mjs

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/vite.config.mjs', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/runninghub-clone/vite.config.mjs', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/vite.config.mjs "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/vite.config.mjs"
index ca2cb23..f209a56 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/vite.config.mjs
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/runninghub-clone/vite.config.mjs"
@@ -3,7 +3,7 @@ import react from "@vitejs/plugin-react";
 
 // Same-origin browser requests; credentials stay in the existing backend's
 // HttpOnly session cookie. The legacy UI at :8131 is kept during migration.
-const proxy={"/api":{target:"http://127.0.0.1:8131",changeOrigin:false}};
+const proxy={"/api":{target:"http://127.0.0.1:8131",changeOrigin:false},"/legacy":{target:"http://127.0.0.1:8131",changeOrigin:false}};
 
 export default defineConfig({
   build: {

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/start-agent-pilot.bat

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/start-agent-pilot.bat', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/start-agent-pilot.bat', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/start-agent-pilot.bat "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/start-agent-pilot.bat"
index 3e89152..6afebcd 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-frontend-e69b8cbb-df26-4333-b9fd-ba330fa5f33e/start-agent-pilot.bat
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/start-agent-pilot.bat"
@@ -24,20 +24,24 @@ if not exist "backend\.env" (
   exit /b 1
 )
 
-if not exist node_modules (
-  echo 正在安装前端依赖...
-  call npm.cmd ci
-  if errorlevel 1 exit /b 1
+if /I "%~1"=="--legacy" goto start_server
+if not exist "..\runninghub-clone\node_modules" (
+  echo 未找到新前端依赖，请在 runninghub-clone 中运行 npm ci。
+  pause
+  exit /b 1
 )
-
-echo 正在构建前端...
+echo 正在构建新前端，旧版 dist 保留...
+pushd "..\runninghub-clone"
 call npm.cmd run build
-if errorlevel 1 exit /b 1
+set BUILD_EXIT=%ERRORLEVEL%
+popd
+if not "%BUILD_EXIT%"=="0" exit /b %BUILD_EXIT%
 
+:start_server
 echo 正在启动 1688 Agent 试用版：http://127.0.0.1:8131
 pushd backend
 set PYTHONUTF8=1
-call .venv\Scripts\python.exe -m uvicorn app.main:create_app --factory --host 127.0.0.1 --port 8131
+call .venv\Scripts\python.exe run_workbench.py %*
 set SERVER_EXIT=%ERRORLEVEL%
 popd
 exit /b %SERVER_EXIT%

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/config.py

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/config.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/config.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/config.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/config.py"
index 00c702a..5ab90dd 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/config.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/config.py"
@@ -16,6 +16,7 @@ class Settings(BaseSettings):
     database_url: str = "sqlite:///./data/agent-pilot.db"
     storage_dir: Path = Path("./data/storage")
     frontend_dist_dir: Path = Path("../dist")
+    frontend_next_dist_dir: Path | None = None
     ark_api_key: SecretStr | None = None
     ark_base_url: str = "https://ark.cn-beijing.volces.com/api/v3"
     openai_api_key: SecretStr | None = None

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/main.py

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/main.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/main.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/main.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/main.py"
index 3b09737..0d2f7f1 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/main.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/main.py"
@@ -4,8 +4,7 @@ from contextlib import asynccontextmanager
 from typing import Callable
 
 from fastapi import FastAPI, HTTPException, Request
-from fastapi.responses import FileResponse, JSONResponse
-from fastapi.staticfiles import StaticFiles
+from fastapi.responses import JSONResponse
 
 from app.api.health import router as health_router
 from app.api.conversations import router as conversations_router
@@ -29,6 +28,7 @@ from app.config import Settings
 from app.database import create_engine_and_session
 from app.domain.models import Base, User
 from app.errors import register_error_handlers
+from app.frontend_hosting import register_frontend_routes
 from app.repositories.usage import UsageRepository
 from app.services.model_gateway import ModelGateway
 from app.services.usage_recorder import UsageRecorder
@@ -139,38 +139,7 @@ def create_app(
     app.include_router(session_router, prefix="/api/session")
     app.include_router(audit_router, prefix="/api/audit")
 
-    frontend_dir = resolved_settings.frontend_dist_dir.resolve()
-    frontend_index = frontend_dir / "index.html"
-    frontend_assets = frontend_dir / "assets"
-
-    if frontend_index.is_file():
-        if frontend_assets.is_dir():
-            app.mount("/assets", StaticFiles(directory=frontend_assets), name="assets")
-
-        @app.get("/{frontend_path:path}", include_in_schema=False)
-        def frontend(frontend_path: str):
-            if frontend_path == "api" or frontend_path.startswith("api/"):
-                raise HTTPException(status_code=404, detail="Not Found")
-
-            requested = (frontend_dir / frontend_path).resolve()
-            if requested.is_relative_to(frontend_dir) and requested.is_file():
-                return FileResponse(requested)
-            return FileResponse(frontend_index)
-
-    else:
-        @app.get("/", include_in_schema=False)
-        def frontend_not_built():
-            return JSONResponse(
-                status_code=503,
-                content={
-                    "error": {
-                        "code": "frontend_not_built",
-                        "message": "Frontend build is missing; run npm run build",
-                        "retryable": False,
-                        "details": {},
-                    }
-                },
-            )
+    register_frontend_routes(app, resolved_settings)
 
     register_error_handlers(app)
     return app

```

## C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/api/session.py

```diff
warning: in the working copy of 'C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/session.py', LF will be replaced by CRLF the next time Git touches it
warning: in the working copy of 'C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/api/session.py', LF will be replaced by CRLF the next time Git touches it
diff --git a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/session.py "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/api/session.py"
index e2d99ac..bc13218 100644
--- a/C:/Users/30290/AppData/Local/Temp/step8-backend-9849461c5c0f456b8edd14f11f1b3fba/session.py
+++ "b/C:/Users/30290/Desktop/\347\224\265\345\225\206\351\203\250\347\275\262/1688-agent-workbench/backend/app/api/session.py"
@@ -62,7 +62,8 @@ def browser_login(
         user = session.get(User, "pilot")
         if user is None:
             return HTMLResponse(status_code=503, content="试用用户未初始化")
-        response = RedirectResponse(url="/#/dashboard", status_code=status.HTTP_303_SEE_OTHER)
+        login_target = "/#generator" if settings.frontend_next_dist_dir is not None else "/#/dashboard"
+        response = RedirectResponse(url=login_target, status_code=status.HTTP_303_SEE_OTHER)
         response.set_cookie(
             COOKIE_NAME,
             create_session_cookie(settings, user.id),

```

## NEW C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/app/frontend_hosting.py

```
from __future__ import annotations

from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse

from app.config import Settings


HTML_CACHE_CONTROL = "no-store"
ASSET_CACHE_CONTROL = "public, max-age=0, must-revalidate"
STATIC_PREFIXES = {"assets", "pages"}


def register_frontend_routes(app: FastAPI, settings: Settings) -> None:
    legacy_dir = settings.frontend_dist_dir.resolve()
    selected_dir = (
        settings.frontend_next_dist_dir.resolve()
        if settings.frontend_next_dist_dir is not None
        else legacy_dir
    )

    @app.get("/legacy", include_in_schema=False)
    def legacy_redirect() -> RedirectResponse:
        return RedirectResponse(url="/legacy/", status_code=307)

    @app.get("/legacy/{legacy_path:path}", include_in_schema=False)
    def legacy_frontend(legacy_path: str):
        return _serve_frontend_path(legacy_dir, legacy_path)

    @app.get("/{frontend_path:path}", include_in_schema=False)
    def selected_frontend(frontend_path: str):
        if frontend_path == "api" or frontend_path.startswith("api/"):
            raise HTTPException(status_code=404, detail="Not Found")
        return _serve_frontend_path(selected_dir, frontend_path)


def _serve_frontend_path(frontend_dir: Path, relative_path: str):
    if not _is_safe_relative_path(relative_path):
        raise HTTPException(status_code=404, detail="Not Found")

    requested = (frontend_dir / relative_path).resolve()
    if not requested.is_relative_to(frontend_dir) or _has_hidden_resolved_part(
        frontend_dir, requested
    ):
        raise HTTPException(status_code=404, detail="Not Found")

    if relative_path and requested.is_file():
        return _file_response(requested)

    if _looks_like_static_resource(relative_path):
        raise HTTPException(status_code=404, detail="Not Found")

    index = frontend_dir / "index.html"
    if not index.is_file():
        return _frontend_not_built()
    return _file_response(index)


def _is_safe_relative_path(relative_path: str) -> bool:
    if "\x00" in relative_path:
        return False
    normalized = relative_path.replace("\\", "/")
    parts = [part for part in normalized.split("/") if part]
    return not any(part == ".." or part.startswith(".") for part in parts)


def _has_hidden_resolved_part(frontend_dir: Path, requested: Path) -> bool:
    try:
        relative_parts = requested.relative_to(frontend_dir).parts
    except ValueError:
        return True
    return any(part.startswith(".") for part in relative_parts)


def _looks_like_static_resource(relative_path: str) -> bool:
    normalized = relative_path.replace("\\", "/").strip("/")
    if not normalized:
        return False
    parts = normalized.split("/")
    return parts[0] in STATIC_PREFIXES or bool(Path(parts[-1]).suffix)


def _file_response(path: Path) -> FileResponse:
    cache_control = HTML_CACHE_CONTROL if path.suffix.lower() == ".html" else ASSET_CACHE_CONTROL
    return FileResponse(path, headers={"Cache-Control": cache_control})


def _frontend_not_built() -> JSONResponse:
    return JSONResponse(
        status_code=503,
        content={
            "error": {
                "code": "frontend_not_built",
                "message": "Frontend build is missing; run npm run build",
                "retryable": False,
                "details": {},
            }
        },
    )


```

## NEW C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/run_workbench.py

```
"""Local single-process launcher. New UI by default; --legacy preserves rollback."""
import argparse
import json
import os
from pathlib import Path


def main():
    parser = argparse.ArgumentParser(description='Start the local 1688 workbench; never publishes externally.')
    parser.add_argument('--legacy', action='store_true', help='Use the preserved old frontend as the root page')
    parser.add_argument('--check', action='store_true', help='Check build paths only; no config, database or server is loaded')
    args = parser.parse_args()
    backend = Path(__file__).resolve().parent
    legacy = backend.parent / 'dist'
    next_ui = backend.parent.parent / 'runninghub-clone' / 'dist' / 'client'
    selected = legacy if args.legacy else next_ui
    if not (selected/'index.html').is_file():
        parser.exit(2, f'Frontend build missing: {selected}. Build it first; no automatic fallback.\n')
    if args.check:
        print(json.dumps({'frontend': str(selected), 'legacy': str(legacy), 'url': 'http://127.0.0.1:8131'}, ensure_ascii=True))
        return
    os.chdir(backend)
    from app.config import Settings
    from app.main import create_app
    import uvicorn
    settings = Settings(frontend_dist_dir=legacy, frontend_next_dist_dir=None if args.legacy else next_ui)
    uvicorn.run(create_app(settings), host='127.0.0.1', port=8131)


if __name__ == '__main__':
    main()


```

## NEW C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_frontend_hosting.py

```
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient


def make_settings(
    tmp_path: Path,
    *,
    legacy_dist: Path,
    next_dist: Path | None = None,
    access_token: str = "step8-isolated-access-token",
):
    from app.config import Settings

    return Settings(
        _env_file=None,
        database_url=f"sqlite:///{tmp_path / 'pilot.db'}",
        storage_dir=tmp_path / "storage",
        frontend_dist_dir=legacy_dist,
        frontend_next_dist_dir=next_dist,
        internal_access_token=access_token,
        safety_hash_secret="step8-isolated-safety-secret",
        session_required=False,
    )


def write_dist(
    directory: Path,
    *,
    shell: str,
    asset_name: str = "app-reference.js",
    asset_body: str = "window.step8 = true",
) -> None:
    (directory / "assets").mkdir(parents=True)
    (directory / "index.html").write_text(shell, encoding="utf-8")
    (directory / "assets" / asset_name).write_text(asset_body, encoding="utf-8")


def test_opted_in_next_dist_owns_root_and_serves_pages_and_root_assets(tmp_path: Path) -> None:
    """Ignoring frontend_next_dist_dir would expose the legacy shell at root."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell='<script src="./assets/app-reference.js"></script>legacy')
    write_dist(
        next_dist,
        shell='<script src="/assets/app-A1b2C3d4.js"></script>next',
        asset_name="app-A1b2C3d4.js",
        asset_body="window.nextShell = true",
    )
    (next_dist / "pages").mkdir()
    (next_dist / "pages" / "generator.html").write_text(
        "<main>generator iframe page</main>", encoding="utf-8"
    )
    app = create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))

    with TestClient(app) as client:
        root = client.get("/")
        page = client.get("/pages/generator.html")
        asset = client.get("/assets/app-A1b2C3d4.js")

    assert root.status_code == 200
    assert root.text.endswith("next")
    assert page.status_code == 200
    assert page.text == "<main>generator iframe page</main>"
    assert asset.status_code == 200
    assert asset.text == "window.nextShell = true"


def test_legacy_redirect_index_relative_asset_and_api_isolation(tmp_path: Path) -> None:
    """Routing legacy files through the root SPA would return HTML instead of its asset."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell='<script src="./assets/app-reference.js"></script>legacy')
    write_dist(next_dist, shell="<main>next</main>")
    app = create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))

    with TestClient(app) as client:
        redirect = client.get("/legacy", follow_redirects=False)
        index = client.get("/legacy/")
        asset = client.get("/legacy/assets/app-reference.js")
        legacy_hash_shell = client.get("/legacy/", params={"route": "#/dashboard"})
        missing_api = client.get("/api/step8-does-not-exist")

    assert redirect.status_code in {307, 308}
    assert redirect.headers["location"] == "/legacy/"
    assert index.status_code == 200
    assert index.text.endswith("legacy")
    assert asset.status_code == 200
    assert asset.text == "window.step8 = true"
    assert legacy_hash_shell.text.endswith("legacy")
    assert missing_api.status_code == 404
    assert missing_api.json()["error"]["code"] == "route_not_found"


def test_explicit_missing_next_dist_fails_closed_instead_of_serving_legacy(tmp_path: Path) -> None:
    """Falling back to legacy after an explicit next opt-in would hide a broken deployment."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    write_dist(legacy, shell="<main>legacy must not leak</main>")
    settings = make_settings(
        tmp_path,
        legacy_dist=legacy,
        next_dist=tmp_path / "missing-next-dist",
    )

    with TestClient(create_app(settings)) as client:
        response = client.get("/")

    assert response.status_code == 503
    assert response.json()["error"]["code"] == "frontend_not_built"
    assert "legacy must not leak" not in response.text


@pytest.mark.parametrize(
    "url",
    [
        "/assets/missing.js",
        "/pages/missing.html",
        "/missing.css",
        "/legacy/assets/missing.js",
        "/legacy/missing.png",
    ],
)
def test_missing_static_resources_return_404_not_spa_html(tmp_path: Path, url: str) -> None:
    """A missing resource must not receive a successful HTML shell response."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy shell</main>")
    write_dist(next_dist, shell="<main>next shell</main>")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        response = client.get(url)

    assert response.status_code == 404
    assert "shell" not in response.text


def test_html_is_no_store_and_assets_require_revalidation(tmp_path: Path) -> None:
    """Without explicit cache policy, browsers can retain stale application shells."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    (next_dist / "pages").mkdir()
    (next_dist / "pages" / "frame.html").write_text("<main>frame</main>", encoding="utf-8")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        root = client.get("/")
        frame = client.get("/pages/frame.html")
        legacy_index = client.get("/legacy/")
        next_asset = client.get("/assets/app-reference.js")
        legacy_asset = client.get("/legacy/assets/app-reference.js")

    assert root.headers["cache-control"] == "no-store"
    assert frame.headers["cache-control"] == "no-store"
    assert legacy_index.headers["cache-control"] == "no-store"
    for response in (next_asset, legacy_asset):
        assert response.headers["cache-control"] == "public, max-age=0, must-revalidate"
        assert "immutable" not in response.headers["cache-control"]


@pytest.mark.parametrize(
    "url",
    [
        "/.env",
        "/assets/.private.js",
        "/legacy/.secret",
        "/legacy/assets/.private.js",
        "/%2e%2e/outside-secret.txt",
        "/legacy/%2e%2e/outside-secret.txt",
        "/assets/bad%00.js",
    ],
)
def test_traversal_and_dotfiles_are_not_exposed(tmp_path: Path, url: str) -> None:
    """Removing path containment or hidden-segment checks would expose controlled secrets."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    (legacy / ".secret").write_text("legacy-secret", encoding="utf-8")
    (legacy / "assets" / ".private.js").write_text("legacy-private", encoding="utf-8")
    (next_dist / ".env").write_text("next-secret", encoding="utf-8")
    (next_dist / "assets" / ".private.js").write_text("next-private", encoding="utf-8")
    (tmp_path / "outside-secret.txt").write_text("outside-secret", encoding="utf-8")

    with TestClient(
        create_app(make_settings(tmp_path, legacy_dist=legacy, next_dist=next_dist))
    ) as client:
        response = client.get(url)

    assert response.status_code == 404
    assert "secret" not in response.text
    assert "private" not in response.text


@pytest.mark.parametrize(
    ("next_enabled", "expected_location"),
    [(False, "/#/dashboard"), (True, "/#generator")],
)
def test_browser_login_uses_shell_specific_fixed_target(
    tmp_path: Path,
    next_enabled: bool,
    expected_location: str,
) -> None:
    """Selecting the new shell must change only the fixed post-login landing target."""
    from app.main import create_app

    legacy = tmp_path / "legacy-dist"
    next_dist = tmp_path / "next-dist"
    write_dist(legacy, shell="<main>legacy</main>")
    write_dist(next_dist, shell="<main>next</main>")
    token = "step8-browser-login-token"
    settings = make_settings(
        tmp_path,
        legacy_dist=legacy,
        next_dist=next_dist if next_enabled else None,
        access_token=token,
    )

    with TestClient(create_app(settings)) as client:
        response = client.post(
            "/api/session/browser-login",
            data={"access_token": token, "redirect": "https://attacker.invalid/leak"},
            follow_redirects=False,
        )

    assert response.status_code == 303
    assert response.headers["location"] == expected_location
    assert token not in response.text
    assert token not in response.headers["location"]
    assert "attacker.invalid" not in response.headers["location"]


```

## NEW C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_frontend_http_acceptance.py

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
    settings = Settings(_env_file=None, database_url=f'sqlite:///{tmp_path}/test.db', storage_dir=tmp_path/'storage', frontend_dist_dir=tmp_path/'old-dist', frontend_next_dist_dir=frontend/'dist/client', internal_access_token='isolated-step8-only', safety_hash_secret='isolated-step8-secret', ecommerce_generation_enabled=True, ecommerce_image_key='fake-only', ecommerce_vision_key='fake-only')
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

## NEW C:/Users/30290/Desktop/电商部署/1688-agent-workbench/backend/tests/test_local_launcher.py

```
"""Run launcher preflight from another cwd without a real server or credentials."""
from pathlib import Path
import json
import shutil
import subprocess
import sys


def test_launcher_default_and_explicit_rollback_do_not_depend_on_cwd(tmp_path):
    source = Path(__file__).resolve().parents[1] / 'run_workbench.py'
    backend = tmp_path / 'deployment' / '1688-agent-workbench' / 'backend'
    backend.mkdir(parents=True)
    assert source.is_file(), 'local launcher is missing'
    shutil.copyfile(source, backend / source.name)
    old = backend.parent / 'dist'
    new = backend.parent.parent / 'runninghub-clone' / 'dist' / 'client'
    for folder in (old, new):
        folder.mkdir(parents=True)
        (folder/'index.html').write_text('<main>test shell</main>')

    def check(*args):
        return subprocess.run([sys.executable, str(backend/source.name), '--check', *args], cwd=tmp_path, capture_output=True, text=True)

    result = check()
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(result.stdout)['frontend']) == new
    result = check('--legacy')
    assert result.returncode == 0, result.stderr
    assert Path(json.loads(result.stdout)['frontend']) == old
    (new/'index.html').unlink()
    assert check().returncode != 0, 'must not silently boot the legacy shell'
    assert check('--legacy').returncode == 0


```

## NEW C:/Users/30290/Desktop/电商部署/runninghub-clone/tests/support/frontend-http-acceptance.mjs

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

