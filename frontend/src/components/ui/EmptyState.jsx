import React from 'react';

export default function EmptyState({
  icon: Icon,
  title,
  description,
  action,
  secondaryAction,
  tone = 'neutral',
}) {
  const toneStyles = {
    neutral: { bg: 'rgba(148, 163, 184, 0.1)', color: 'var(--text-dim)' },
    accent: { bg: 'rgba(99, 102, 241, 0.12)', color: '#818cf8' },
    success: { bg: 'var(--success-bg)', color: 'var(--success)' },
    danger: { bg: 'var(--danger-bg)', color: 'var(--danger)' },
  };
  const palette = toneStyles[tone] || toneStyles.neutral;

  return (
    <div className="empty-state-card">
      {Icon && (
        <div className="empty-state-icon" style={{ background: palette.bg, color: palette.color }}>
          <Icon size={22} />
        </div>
      )}
      <h3 className="empty-state-title">{title}</h3>
      {description && <p className="empty-state-desc">{description}</p>}
      {(action || secondaryAction) && (
        <div className="empty-state-actions">
          {action}
          {secondaryAction}
        </div>
      )}
    </div>
  );
}
