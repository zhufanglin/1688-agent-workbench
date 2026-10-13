import React, {useEffect, useRef, useState} from 'react';

const storageKey = 'workbench-assistant-position';
const clamp = (point) => ({
  x: Math.max(8, Math.min(point.x, window.innerWidth - 72)),
  y: Math.max(8, Math.min(point.y, window.innerHeight - 84)),
});
const remember = point => { try { localStorage.setItem(storageKey, JSON.stringify(point)); } catch {} };
const initialPosition = () => {
  try {
    const saved = JSON.parse(localStorage.getItem(storageKey));
    if (Number.isFinite(saved?.x) && Number.isFinite(saved?.y)) return clamp(saved);
  } catch {}
  return clamp({x: window.innerWidth - 86, y: window.innerHeight - 98});
};
const phrases = ['需要帮忙时，点我就好。', '商品信息或图片，都可以发给我。', '我在这里，按你的节奏来。'];

export function AssistantAvatar({open, onToggle}) {
  const [position, setPosition] = useState(initialPosition);
  const [face, setFace] = useState(0);
  const [bubble, setBubble] = useState('');
  const [dragging, setDragging] = useState(false);
  const drag = useRef(null);
  const suppressClick = useRef(false);
  const lastActivity = useRef(Date.now());
  const phraseIndex = useRef(0);
  useEffect(() => {
    const resize = () => setPosition(previous => { const next = clamp(previous); remember(next); return next; });
    window.addEventListener('resize', resize);
    return () => window.removeEventListener('resize', resize);
  }, []);
  useEffect(() => {
    const activity = () => { lastActivity.current = Date.now(); setBubble(''); };
    window.addEventListener('keydown', activity);
    window.addEventListener('pointerdown', activity);
    window.addEventListener('wheel', activity, {passive: true});
    const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)');
    const timer = window.setInterval(() => {
      if (document.hidden || open || drag.current || reducedMotion.matches) return;
      setFace(previous => (previous + 1) % 4);
      if (Date.now() - lastActivity.current > 90000) {
        setBubble(phrases[phraseIndex.current++ % phrases.length]);
        lastActivity.current = Date.now();
      }
    }, 7000);
    return () => {
      clearInterval(timer);
      window.removeEventListener('keydown', activity);
      window.removeEventListener('pointerdown', activity);
      window.removeEventListener('wheel', activity);
    };
  }, [open]);
  useEffect(() => {
    if (!bubble) return;
    const timer = setTimeout(() => setBubble(''), 4000);
    return () => clearTimeout(timer);
  }, [bubble]);
  const finishDrag = (event) => {
    if (!drag.current || drag.current.id !== event.pointerId) return;
    suppressClick.current = drag.current.moved;
    drag.current = null;
    setDragging(false);
    remember(position);
  };
  return <>
    {bubble && !open && !dragging && <div className="assistant-small-talk" style={{left: Math.max(8, Math.min(position.x - 150, window.innerWidth - 228)), top: position.y > 70 ? position.y - 54 : position.y + 82}}>{bubble}</div>}
    <button className={`global-assistant-avatar${dragging ? ' is-dragging' : ''}`} style={{left:position.x, top:position.y, right:'auto', bottom:'auto'}}
      aria-label={open ? '收起项目助手' : '打开项目助手'} aria-expanded={open} title="点击对话 · 拖动调整位置 · 方向键移动"
      onPointerDown={event => {
        if (event.button !== 0 || drag.current) return;
        suppressClick.current = false;
        drag.current = {id:event.pointerId, x:event.clientX, y:event.clientY, origin:position, moved:false};
        event.currentTarget.setPointerCapture(event.pointerId);
      }}
      onPointerMove={event => {
        const current = drag.current;
        if (!current || current.id !== event.pointerId) return;
        const dx = event.clientX - current.x, dy = event.clientY - current.y;
        if (!current.moved && Math.hypot(dx, dy) < 5) return;
        current.moved = true;
        setDragging(true);
        setBubble('');
        setPosition(clamp({x:current.origin.x + dx, y:current.origin.y + dy}));
      }} onPointerUp={finishDrag} onPointerCancel={finishDrag} onLostPointerCapture={finishDrag}
      onClick={() => { if (suppressClick.current) { suppressClick.current = false; return; } setBubble(''); onToggle(); }}
      onKeyDown={event => {
        const directions = {ArrowLeft:[-16,0], ArrowRight:[16,0], ArrowUp:[0,-16], ArrowDown:[0,16]};
        if (!directions[event.key]) return;
        event.preventDefault();
        const [dx,dy] = directions[event.key];
        const next = clamp({x:position.x + dx, y:position.y + dy});
        setPosition(next); remember(next);
      }}>
      <svg width="32" height="32" viewBox="0 0 32 32" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" aria-hidden="true">
        <path d="M16 8V4m-3 0h3M5 16H3m26 0h-2M11 27v2m10-2v2"/>
        <rect x="6" y="8" width="20" height="18" rx="5"/>
        {face === 1 ? <path d="m10 16 2-2 2 2m4 0 2-2 2 2"/> : face === 2 ? <><path d="M11 14v3m8-1h3"/></> : face === 3 ? <path d="M10 16h4m4 0h4"/> : <path d="M12 14v3m8-3v3"/>}
        <path d={face === 1 || face === 2 ? 'M13 21q3 3 6 0' : 'M14 22h4'}/>
      </svg>
      <span>助手</span>
    </button>
  </>;
}
