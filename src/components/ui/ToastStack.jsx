import React from 'react';
import { AlertTriangle, CheckCircle2, XCircle } from 'lucide-react';
import { useApp } from '../../state/AppState';

export function ToastStack() {
  const { toasts } = useApp();
  return (
    <div className="toast-stack" aria-live="polite" aria-atomic="true">
      {toasts.map((toast) => {
        const Icon = toast.tone === 'error' ? XCircle : toast.tone === 'warning' ? AlertTriangle : CheckCircle2;
        return <div className={`toast toast-${toast.tone}`} key={toast.id}><Icon size={19} /><span>{toast.message}</span></div>;
      })}
    </div>
  );
}
