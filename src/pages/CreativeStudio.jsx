import React, { useEffect, useState } from 'react';

/**
 * 电商创作台 —— 独立 UI 以同源 iframe 嵌入（样式隔离：它的全局 CSS 不会污染工作台）。
 * 阶段3 起收进工作台外壳：侧栏与顶栏常在，iframe 占满内容区；仍是同源 /studio/（共享登录）。
 * 它自带 39KB 全局 CSS（:root/body/button 等选择器），直接并入会污染整个工作台，
 * iframe 是刻意的隔离手段，不是临时方案；彻底拆除需先做样式 scoped 化（路线图阶段4）。
 */
export default function CreativeStudio() {
  // 交接编号：原来工作台是把它拼到 8142 的地址上，现在拼到同源地址上，行为不变。
  // 阶段2页面保活：本页不再随导航重挂载，handoff 改为跟随 hash 变化（Agent 里发起交接时同步）。
  const readHandoff = () => new URLSearchParams(window.location.hash.split('?')[1] || '').get('handoff') || '';
  const [handoff, setHandoff] = useState(readHandoff);
  useEffect(() => {
    const onHash = () => setHandoff(readHandoff());
    window.addEventListener('hashchange', onHash);
    return () => window.removeEventListener('hashchange', onHash);
  }, []);
  const src = handoff ? `/studio/?handoff=${encodeURIComponent(handoff)}` : '/studio/';

  // 嵌入式外观（阶段4「去壳」）：创作台是独立 app（自带 39KB 全局 CSS，样式必须隔离），
  // 但它是**同源** iframe —— 外壳在它加载后注入一小段样式，把自己的「返回主界面」藏掉
  // （主壳侧栏已有导航，重复的返回条正是"页面套页面"观感的另一半），顶栏融入外壳底色。
  // 不动 studio-frontend 的构建：那段全局 CSS 的 scoped 化在路线图阶段 4。
  const applyEmbeddedChrome = (event) => {
    try {
      const doc = event.target.contentDocument;
      if (!doc || doc.getElementById('embedded-chrome')) return;
      const style = doc.createElement('style');
      style.id = 'embedded-chrome';
      style.textContent = [
        '.topbar{background:transparent;border-bottom:1px solid rgba(0,0,0,.06);}',
        '.topbar .brand{display:none;}',
        '.app-shell{background:transparent;}',
      ].join('');
      doc.head.appendChild(style);
    } catch { /* 万一跨源就拿不到 doc，保持原样即可 */ }
  };

  return (
    <iframe
      title="电商创作台"
      src={src}
      onLoad={applyEmbeddedChrome}
      data-od-id="creative-studio-frame"
      style={{
        // 阶段3：已收进工作台外壳，占满内容区（侧栏/顶栏由外壳提供），不再是铺满视口的浮层。
        width: '100%', height: '100%',
        border: 0, display: 'block', background: '#f3f4f7',
      }}
    />
  );
}
