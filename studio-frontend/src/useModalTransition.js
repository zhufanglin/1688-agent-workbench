import {useEffect,useRef,useState} from 'react';

// Match the main project's 200ms modal transition, including removal.
export function useModalTransition(){
  const [modal,setCurrent]=useState(null);
  const [closing,setClosing]=useState(false);
  const timer=useRef(null),opener=useRef(null);
  const finish=()=>{setCurrent(null);setClosing(false);requestAnimationFrame(()=>{if(opener.current?.isConnected)opener.current.focus();});};
  useEffect(()=>()=>clearTimeout(timer.current),[]);
  const setModal=next=>{
    clearTimeout(timer.current);
    if(next!==null){if(!modal)opener.current=document.activeElement;setClosing(false);setCurrent(next);return;}
    if(window.matchMedia('(prefers-reduced-motion: reduce)').matches){finish();return;}
    setClosing(true);
    timer.current=setTimeout(finish,200);
  };
  return [modal,setModal,closing];
}
