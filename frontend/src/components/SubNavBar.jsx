import React from 'react';

/**
 * SubNavBar — Unified secondary navigation for sub-views inside a workspace.
 * Supports both canonical (`tabs`, `activeTab`, `onSelectTab`) and legacy
 * (`items`, `activeId`, `onChange`) prop names so no view can silently render empty.
 */
export default function SubNavBar({
  tabs,
  items,
  activeTab,
  activeId,
  onSelectTab,
  onChange,
  extraContent = null,
}) {
  const resolvedTabs = tabs || items || [];
  const resolvedActive = activeTab ?? activeId;
  const handleSelect = onSelectTab || onChange;

  return (
    <div className="subnav-container">
      <div className="subnav-tabs-group" role="tablist">
        {resolvedTabs.map((tab) => {
          const Icon = tab.icon;
          const isActive = resolvedActive === tab.id;
          return (
            <button
              key={tab.id}
              type="button"
              role="tab"
              aria-selected={isActive}
              className={`subnav-tab-btn ${isActive ? 'active' : ''}`}
              onClick={() => handleSelect?.(tab.id)}
              title={tab.description || tab.label}
            >
              {Icon && <Icon size={15} className="subnav-icon" />}
              <span className="subnav-label">{tab.label}</span>
              {typeof tab.badge !== 'undefined' && tab.badge !== null && tab.badge !== '' && (
                <span className={`subnav-badge ${isActive ? 'active-badge' : ''} ${tab.badgeVariant || ''}`}>
                  {tab.badge}
                </span>
              )}
            </button>
          );
        })}
      </div>
      {extraContent && <div className="subnav-extra">{extraContent}</div>}
    </div>
  );
}
