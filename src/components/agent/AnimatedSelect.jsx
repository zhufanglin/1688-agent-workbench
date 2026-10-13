import React, { useEffect, useMemo, useRef, useState } from 'react';
import { Check, ChevronDown } from 'lucide-react';
import { nextMenuIndex } from '../../utils/selectMenu';

export function AnimatedSelect({ value, options, onChange, ariaLabel, leading = null, className = '', odId }) {
  const [open, setOpen] = useState(false);
  const selectedIndex = Math.max(0, options.findIndex((option) => option.value === value));
  const [activeIndex, setActiveIndex] = useState(selectedIndex);
  const rootRef = useRef(null);
  const triggerRef = useRef(null);
  const optionRefs = useRef([]);
  const selected = useMemo(() => options[selectedIndex] || options[0], [options, selectedIndex]);

  useEffect(() => setActiveIndex(selectedIndex), [selectedIndex]);
  useEffect(() => {
    if (!open) return undefined;
    const onPointerDown = (event) => {
      if (!rootRef.current?.contains(event.target)) setOpen(false);
    };
    const onEscape = (event) => {
      if (event.key === 'Escape') {
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    document.addEventListener('pointerdown', onPointerDown);
    document.addEventListener('keydown', onEscape);
    return () => {
      document.removeEventListener('pointerdown', onPointerDown);
      document.removeEventListener('keydown', onEscape);
    };
  }, [open]);

  const focusOption = (index) => {
    setActiveIndex(index);
    window.requestAnimationFrame(() => optionRefs.current[index]?.focus());
  };
  const choose = (option) => {
    onChange(option.value);
    setOpen(false);
    triggerRef.current?.focus();
  };
  const onTriggerKeyDown = (event) => {
    if (!['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    const next = nextMenuIndex(selectedIndex, event.key, options.length);
    setOpen(true);
    focusOption(next);
  };
  const onOptionKeyDown = (event, index) => {
    if (['ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) {
      event.preventDefault();
      focusOption(nextMenuIndex(index, event.key, options.length));
      return;
    }
    if (event.key === 'Enter' || event.key === ' ') {
      event.preventDefault();
      choose(options[index]);
    }
    if (event.key === 'Tab') setOpen(false);
  };

  return (
    <div ref={rootRef} className={`agent-select-menu ${className}${open ? ' is-open' : ''}`}>
      <button
        ref={triggerRef}
        type="button"
        className="agent-select-trigger"
        aria-label={ariaLabel}
        aria-haspopup="listbox"
        aria-expanded={open}
        data-od-id={odId}
        onClick={() => setOpen((current) => !current)}
        onKeyDown={onTriggerKeyDown}
      >
        {leading}<span>{selected?.label}</span><ChevronDown size={14} />
      </button>
      <div className="agent-select-popover" role="listbox" aria-label={`${ariaLabel}选项`} aria-hidden={!open}>
        {options.map((option, index) => (
          <button
            key={option.value}
            ref={(element) => { optionRefs.current[index] = element; }}
            type="button"
            role="option"
            aria-selected={option.value === value}
            tabIndex={open && index === activeIndex ? 0 : -1}
            className={index === activeIndex ? 'is-active' : ''}
            onMouseEnter={() => setActiveIndex(index)}
            onClick={() => choose(option)}
            onKeyDown={(event) => onOptionKeyDown(event, index)}
          >
            <span><strong>{option.label}</strong>{option.detail ? <small>{option.detail}</small> : null}</span>
            {option.value === value ? <Check size={15} /> : null}
          </button>
        ))}
      </div>
    </div>
  );
}
