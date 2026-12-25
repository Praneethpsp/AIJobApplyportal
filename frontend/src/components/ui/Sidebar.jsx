import React, { useEffect } from 'react';
import {
  PanelLeftClose,
  PanelLeftOpen,
  X,
  Menu,
  Upload,
  Link2,
} from 'lucide-react';
import { NAV_GROUPS, MOBILE_QUICK_TABS, getNavItem } from '../../constants/navigation';

function getInitials(name) {
  if (!name) return 'U';
  return name
    .trim()
    .split(/\s+/)
    .map((part) => part[0])
    .join('')
    .slice(0, 2)
    .toUpperCase();
}

export default function Sidebar({
  currentTab,
  onSelectTab,
  collapsed,
  onToggleCollapse,
  mobileOpen,
  onCloseMobile,
  onOpenMobile,
  badges = {},
  candidate,
  onOpenUserModal,
  onUploadClick,
  onImportClick,
}) {
  useEffect(() => {
    if (!mobileOpen) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape') onCloseMobile?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [mobileOpen, onCloseMobile]);

  const handleNavClick = (tabId) => {
    onSelectTab(tabId);
    onCloseMobile?.();
  };

  const renderBadge = (item) => {
    if (!item.badgeKey) return null;
    const val = badges[item.badgeKey];
    if (typeof val !== 'number' || val <= 0) return null;
    const display = val > 999 ? '999+' : val;
    return (
      <span className={`sidebar-badge sidebar-badge-${item.badgeTone || 'muted'}`}>
        {display}
      </span>
    );
  };

  const navContent = (isMobileDrawer = false) => (
    <>
      <div className="sidebar-brand-row">
        <button
          type="button"
          className="sidebar-brand"
          onClick={() => handleNavClick('dashboard')}
          title="PSP JobTal — Back to Overview"
        >
          <span className="sidebar-logo" aria-hidden="true">JT</span>
          {(!collapsed || isMobileDrawer) && (
            <span className="sidebar-brand-text">
              <span className="sidebar-brand-name">PSP JobTal</span>
              <span className="sidebar-brand-sub">Job Search Workspace</span>
            </span>
          )}
        </button>

        {isMobileDrawer ? (
          <button
            type="button"
            className="sidebar-icon-btn"
            onClick={onCloseMobile}
            aria-label="Close navigation menu"
          >
            <X size={18} />
          </button>
        ) : (
          <button
            type="button"
            className="sidebar-icon-btn sidebar-collapse-btn"
            onClick={onToggleCollapse}
            aria-label={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
            title={collapsed ? 'Expand sidebar' : 'Collapse sidebar'}
          >
            {collapsed ? <PanelLeftOpen size={16} /> : <PanelLeftClose size={16} />}
          </button>
        )}
      </div>

      {/* Quick Actions */}
      {(!collapsed || isMobileDrawer) && (
        <div className="sidebar-quick-actions">
          <button type="button" className="sidebar-quick-btn" onClick={() => { onImportClick?.(); onCloseMobile?.(); }}>
            <Link2 size={14} />
            <span>Analyze Link</span>
          </button>
          <button type="button" className="sidebar-quick-btn" onClick={() => { onUploadClick?.(); onCloseMobile?.(); }}>
            <Upload size={14} />
            <span>Resume</span>
          </button>
        </div>
      )}

      {/* Navigation Groups */}
      <nav className="sidebar-nav" aria-label="Primary navigation">
        {NAV_GROUPS.map((group) => (
          <div key={group.id} className="sidebar-group">
            {(!collapsed || isMobileDrawer) && (
              <div className="sidebar-group-label">{group.label}</div>
            )}
            <div className="sidebar-group-items">
              {group.items.map((item) => {
                const Icon = item.icon;
                const isActive = currentTab === item.id;
                return (
                  <button
                    key={item.id}
                    type="button"
                    className={`sidebar-nav-item ${isActive ? 'active' : ''}`}
                    onClick={() => handleNavClick(item.id)}
                    title={collapsed && !isMobileDrawer ? item.label : item.pageSubtitle}
                    aria-current={isActive ? 'page' : undefined}
                  >
                    <Icon size={17} className="sidebar-nav-icon" />
                    {(!collapsed || isMobileDrawer) && (
                      <>
                        <span className="sidebar-nav-label">{item.label}</span>
                        {renderBadge(item)}
                      </>
                    )}
                    {collapsed && !isMobileDrawer && item.badgeKey === 'overdue' && badges.overdue > 0 && (
                      <span className="sidebar-collapsed-dot" aria-label={`${badges.overdue} overdue follow-ups`} />
                    )}
                  </button>
                );
              })}
            </div>
          </div>
        ))}
      </nav>

      {/* Bottom Profile Card */}
      <div className="sidebar-footer">
        <button
          type="button"
          className="sidebar-profile-btn"
          onClick={() => { onOpenUserModal?.(); onCloseMobile?.(); }}
          title="Switch or manage candidate profiles"
        >
          <span className="sidebar-avatar">{getInitials(candidate?.name)}</span>
          {(!collapsed || isMobileDrawer) && (
            <span className="sidebar-profile-meta">
              <span className="sidebar-profile-name">{candidate?.name || 'Add Profile'}</span>
              <span className="sidebar-profile-sub">
                {candidate ? `${candidate.total_experience ?? 0} yrs exp · Switch` : 'Upload resume to start'}
              </span>
            </span>
          )}
        </button>
      </div>
    </>
  );

  return (
    <>
      {/* Desktop Collapsible Sidebar */}
      <aside className={`app-sidebar ${collapsed ? 'collapsed' : ''}`} aria-label="Workspace sidebar">
        {navContent(false)}
      </aside>

      {/* Mobile Drawer */}
      {mobileOpen && (
        <div className="mobile-drawer-backdrop" onClick={onCloseMobile} role="presentation">
          <aside
            className="mobile-drawer-panel"
            onClick={(e) => e.stopPropagation()}
            role="dialog"
            aria-modal="true"
            aria-label="Mobile navigation menu"
          >
            {navContent(true)}
          </aside>
        </div>
      )}

      {/* Mobile Bottom Quick Nav */}
      <nav className="mobile-bottom-nav" aria-label="Quick mobile navigation">
        {MOBILE_QUICK_TABS.map((id) => {
          const item = getNavItem(id);
          const Icon = item.icon;
          const isActive = currentTab === item.id;
          return (
            <button
              key={id}
              type="button"
              className={`mobile-bottom-btn ${isActive ? 'active' : ''}`}
              onClick={() => handleNavClick(id)}
              aria-current={isActive ? 'page' : undefined}
            >
              <Icon size={18} />
              <span>{item.label}</span>
            </button>
          );
        })}
        <button
          type="button"
          className={`mobile-bottom-btn ${!MOBILE_QUICK_TABS.includes(currentTab) ? 'active' : ''}`}
          onClick={onOpenMobile}
          aria-label="Open more navigation options"
        >
          <Menu size={18} />
          <span>More</span>
        </button>
      </nav>
    </>
  );
}
