import React, { useEffect, useRef } from 'react';
import { X } from 'lucide-react';
import { getNextFocusIndex } from '../../utils/focusTrap';

export function Modal({ open, title, description, children, onClose, footer, size = 'normal', id = 'dialog' }) {
  const modalRef = useRef(null);
  useEffect(() => {
    if (!open) return undefined;
    const previouslyFocused = document.activeElement;
    const selector = 'button:not([disabled]), [href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])';
    const focusFirst = window.requestAnimationFrame(() => {
      const focusable = Array.from(modalRef.current?.querySelectorAll(selector) || []);
      (focusable[0] || modalRef.current)?.focus();
    });
    const onKey = (event) => {
      if (event.key === 'Escape') { event.preventDefault(); onClose(); return; }
      if (event.key !== 'Tab') return;
      const focusable = Array.from(modalRef.current?.querySelectorAll(selector) || []);
      if (!focusable.length) { event.preventDefault(); modalRef.current?.focus(); return; }
      const currentIndex = focusable.indexOf(document.activeElement);
      const nextIndex = getNextFocusIndex(currentIndex, focusable.length, event.shiftKey);
      if (currentIndex === -1 || nextIndex === 0 || nextIndex === focusable.length - 1) {
        event.preventDefault();
        focusable[nextIndex]?.focus();
      }
    };
    document.addEventListener('keydown', onKey);
    return () => {
      window.cancelAnimationFrame(focusFirst);
      document.removeEventListener('keydown', onKey);
      previouslyFocused?.focus?.();
    };
  }, [open, onClose]);
  if (!open) return null;
  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={(event) => { if (event.target === event.currentTarget) onClose(); }}>
      <section ref={modalRef} className={`modal modal-${size}`} role="dialog" aria-modal="true" aria-labelledby={`${id}-title`} tabIndex={-1} data-od-id={id}>
        <header><div><h2 id={`${id}-title`}>{title}</h2>{description ? <p>{description}</p> : null}</div><button className="icon-button" onClick={onClose} aria-label="关闭弹窗"><X size={20} /></button></header>
        <div className="modal-body">{children}</div>
        {footer ? <footer>{footer}</footer> : null}
      </section>
    </div>
  );
}
