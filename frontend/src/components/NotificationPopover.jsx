import React, { useRef, useEffect } from 'react';
import {
  Bell,
  CheckCheck,
  Trash2,
  X,
  Clock,
  Sparkles,
  AlertTriangle,
  FileText
} from 'lucide-react';

export default function NotificationPopover({
  notifications = [],
  onClose,
  onMarkRead,
  onMarkAllRead,
  onClearAll,
  onDelete,
  onGenerateDigest,
  onSelectJob
}) {
  const popoverRef = useRef(null);
  const unreadCount = notifications.filter(n => !n.read).length;

  useEffect(() => {
    const handleKeyDown = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    const handleClickOutside = (e) => {
      if (popoverRef.current && !popoverRef.current.contains(e.target)) {
        if (e.target.closest('.notif-btn')) return;
        onClose?.();
      }
    };
    document.addEventListener('keydown', handleKeyDown);
    document.addEventListener('mousedown', handleClickOutside);
    return () => {
      document.removeEventListener('keydown', handleKeyDown);
      document.removeEventListener('mousedown', handleClickOutside);
    };
  }, [onClose]);

  const getTypeBadge = (type) => {
    switch (type) {
      case 'match':
        return { icon: Sparkles, color: '#10b981', label: 'Match' };
      case 'overdue':
        return { icon: AlertTriangle, color: '#ef4444', label: 'Overdue' };
      case 'followup':
        return { icon: Clock, color: '#f59e0b', label: 'Follow-up' };
      case 'digest':
        return { icon: FileText, color: '#8b5cf6', label: 'Digest' };
      default:
        return { icon: Bell, color: '#38bdf8', label: 'System' };
    }
  };

  return (
    <div className="notif-popover" ref={popoverRef}>
      {/* Header */}
      <div className="notif-popover-header">
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', minWidth: 0 }}>
          <Bell size={16} color="var(--accent-primary)" style={{ flexShrink: 0 }} />
          <span style={{ fontWeight: 700, color: '#fff', fontSize: '13.5px', whiteSpace: 'nowrap' }}>Notifications</span>
          {unreadCount > 0 ? (
            <span className="tag-badge" style={{ background: 'rgba(239, 68, 68, 0.25)', color: '#f87171', padding: '1px 6px', fontSize: '10px', whiteSpace: 'nowrap' }}>
              {unreadCount} unread
            </span>
          ) : (
            <span className="tag-badge" style={{ background: 'rgba(99, 102, 241, 0.15)', color: '#a5b4fc', padding: '1px 6px', fontSize: '10px', whiteSpace: 'nowrap' }}>
              All read
            </span>
          )}
        </div>

        {/* Anchored Close Button securely positioned inside widget top-right */}
        <button 
          type="button"
          className="notif-close-btn"
          onClick={onClose}
          title="Close notifications (Esc)"
          aria-label="Close notifications"
        >
          <X size={15} />
        </button>
      </div>

      {/* Action Strip (Mark All Read / Clear All) when notifications exist */}
      {notifications.length > 0 && (
        <div className="notif-action-strip">
          <span>{notifications.length} total alert{notifications.length > 1 ? 's' : ''}</span>
          <div style={{ display: 'flex', alignItems: 'center', gap: '6px' }}>
            {unreadCount > 0 && (
              <button 
                type="button"
                className="btn btn-outline btn-small" 
                style={{ padding: '2px 8px', fontSize: '11px', display: 'flex', alignItems: 'center', gap: '4px' }}
                onClick={onMarkAllRead}
                title="Mark all as read"
              >
                <CheckCheck size={12} />
                <span>Mark read</span>
              </button>
            )}
            <button 
              type="button"
              className="btn btn-outline btn-small" 
              style={{ padding: '2px 8px', fontSize: '11px', color: '#f87171', borderColor: 'rgba(239, 68, 68, 0.3)', display: 'flex', alignItems: 'center', gap: '4px' }}
              onClick={onClearAll}
              title="Clear all notifications"
            >
              <Trash2 size={12} />
              <span>Clear all</span>
            </button>
          </div>
        </div>
      )}

      {/* Body */}
      <div className="notif-popover-body">
        {notifications.length === 0 ? (
          <div style={{ textAlign: 'center', padding: '36px 16px', color: 'var(--text-dim)' }}>
            <Bell size={28} style={{ margin: '0 auto 8px', opacity: 0.5 }} />
            <div style={{ fontSize: '13px', fontWeight: 600, color: 'var(--text-muted)' }}>No Notifications Yet</div>
            <div style={{ fontSize: '11px', margin: '4px 0 14px' }}>
              Background scheduler and daily digest alerts will appear here.
            </div>
            <button className="btn btn-secondary btn-small" onClick={onGenerateDigest}>
              <Sparkles size={12} />
              <span>Generate Daily Digest</span>
            </button>
          </div>
        ) : (
          notifications.map((n) => {
            const typeInfo = getTypeBadge(n.type);
            const TypeIcon = typeInfo.icon;

            return (
              <div 
                key={n.id} 
                className={`notif-item ${!n.read ? 'unread' : ''}`}
                onClick={() => {
                  if (!n.read && onMarkRead) onMarkRead(n.id);
                  if (n.job_id && onSelectJob) onSelectJob(n.job_id);
                }}
                style={{ cursor: n.job_id ? 'pointer' : 'default' }}
              >
                <div className="notif-item-title">
                  <div style={{ display: 'flex', alignItems: 'center', gap: '6px', overflow: 'hidden' }}>
                    <TypeIcon size={13} color={typeInfo.color} style={{ flexShrink: 0 }} />
                    <span style={{ overflow: 'hidden', textOverflow: 'ellipsis', whiteSpace: 'nowrap' }}>
                      {n.title}
                    </span>
                  </div>
                  {!n.read && (
                    <span style={{ width: '6px', height: '6px', borderRadius: '50%', background: '#6366f1', flexShrink: 0 }} />
                  )}
                </div>

                <div className="notif-item-msg">
                  {n.message}
                </div>

                <div className="notif-item-footer" onClick={e => e.stopPropagation()}>
                  <span>{n.created_at ? n.created_at.substring(0, 16).replace('T', ' ') : 'Recently'}</span>
                  <div style={{ display: 'flex', gap: '6px' }}>
                    {!n.read && (
                      <button 
                        style={{ background: 'none', border: 'none', color: '#818cf8', cursor: 'pointer', fontSize: '11px', display: 'flex', alignItems: 'center', gap: '2px' }}
                        onClick={() => onMarkRead(n.id)}
                      >
                        <CheckCheck size={11} />
                        <span>Read</span>
                      </button>
                    )}
                    <button 
                      style={{ background: 'none', border: 'none', color: 'var(--text-dim)', cursor: 'pointer', padding: '2px' }}
                      onClick={() => onDelete(n.id)}
                      title="Delete notification"
                    >
                      <Trash2 size={11} />
                    </button>
                  </div>
                </div>
              </div>
            );
          })
        )}
      </div>
    </div>
  );
}
