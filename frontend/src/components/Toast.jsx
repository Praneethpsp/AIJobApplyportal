import React from 'react';
import { CheckCircle2, AlertCircle, Info, X } from 'lucide-react';

export default function Toast({ toast, onClose }) {
  if (!toast) return null;

  const iconMap = {
    success: <CheckCircle2 size={16} color="var(--success)" />,
    error: <AlertCircle size={16} color="var(--danger)" />,
    info: <Info size={16} color="var(--accent-primary)" />
  };

  const borderColors = {
    success: 'var(--success)',
    error: 'var(--danger)',
    info: 'var(--accent-primary)'
  };

  return (
    <div 
      className="toast-notice"
      style={{ borderLeftColor: borderColors[toast.type || 'info'] }}
    >
      {iconMap[toast.type || 'info']}
      <span style={{ flex: 1 }}>{toast.message}</span>
      {toast.actionText && toast.onAction && (
        <button
          onClick={() => {
            toast.onAction();
            onClose();
          }}
          style={{
            background: 'rgba(255, 255, 255, 0.15)',
            border: '1px solid rgba(255, 255, 255, 0.25)',
            color: '#fff',
            borderRadius: '4px',
            padding: '2px 8px',
            fontSize: '12px',
            fontWeight: 700,
            cursor: 'pointer',
            marginLeft: '6px',
            marginRight: '4px',
            lineHeight: 1.4
          }}
        >
          {toast.actionText}
        </button>
      )}
      <button 
        onClick={onClose}
        style={{ 
          background: 'transparent', 
          border: 0, 
          color: 'var(--text-muted)', 
          cursor: 'pointer',
          padding: '2px',
          display: 'flex'
        }}
      >
        <X size={14} />
      </button>
    </div>
  );
}
