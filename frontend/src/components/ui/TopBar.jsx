import React, { useState, useRef, useEffect } from 'react';
import {
  Menu,
  Bell,
  ChevronDown,
  Users,
  UserPlus,
  Upload,
  Check,
  Link2,
} from 'lucide-react';
import NotificationPopover from '../NotificationPopover';
import { getNavItem } from '../../constants/navigation';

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

export default function TopBar({
  currentTab,
  onOpenMobileMenu,
  candidate,
  candidates = [],
  activeCandidateId,
  onSwitchCandidate,
  onOpenUserModal,
  onUploadClick,
  onImportClick,
  notifications = [],
  onMarkNotifRead,
  onMarkAllNotifsRead,
  onClearAllNotifs,
  onDeleteNotif,
  onGenerateDigest,
  onSelectJob,
  isSyncing = false,
}) {
  const [isNotifOpen, setIsNotifOpen] = useState(false);
  const [isUserMenuOpen, setIsUserMenuOpen] = useState(false);
  const userMenuRef = useRef(null);

  const navItem = getNavItem(currentTab);
  const unreadCount = notifications.filter((n) => !n.read).length;
  const activeCandidates = candidates.filter((c) => !c.is_deleted);

  useEffect(() => {
    if (!isUserMenuOpen) return undefined;
    const handleClickOutside = (event) => {
      if (userMenuRef.current && !userMenuRef.current.contains(event.target)) {
        setIsUserMenuOpen(false);
      }
    };
    const handleEsc = (event) => {
      if (event.key === 'Escape') setIsUserMenuOpen(false);
    };
    document.addEventListener('mousedown', handleClickOutside);
    document.addEventListener('keydown', handleEsc);
    return () => {
      document.removeEventListener('mousedown', handleClickOutside);
      document.removeEventListener('keydown', handleEsc);
    };
  }, [isUserMenuOpen]);

  return (
    <header className="app-topbar">
      <div className="topbar-left">
        <button
          type="button"
          className="topbar-menu-btn"
          onClick={onOpenMobileMenu}
          aria-label="Open navigation menu"
        >
          <Menu size={18} />
        </button>

        <div className="topbar-title-group">
          <div className="topbar-title-row">
            <h1 className="topbar-title">{navItem.pageTitle}</h1>
            {isSyncing && (
              <span className="topbar-sync-pill" role="status" aria-live="polite">
                Syncing…
              </span>
            )}
          </div>
          <p className="topbar-subtitle">{navItem.pageSubtitle}</p>
        </div>
      </div>

      <div className="topbar-right">
        <button
          type="button"
          className="btn btn-outline btn-small topbar-desktop-action"
          onClick={onImportClick}
          title="Analyze a job URL or paste listings"
        >
          <Link2 size={14} />
          <span>Import / Analyze</span>
        </button>

        {/* Notifications */}
        <div style={{ position: 'relative' }}>
          <button
            type="button"
            className="notif-btn"
            onClick={() => {
              setIsUserMenuOpen(false);
              setIsNotifOpen((prev) => !prev);
            }}
            title="Notifications & alerts"
            aria-label={`Notifications${unreadCount > 0 ? `, ${unreadCount} unread` : ''}`}
            aria-expanded={isNotifOpen}
          >
            <Bell size={17} />
            {unreadCount > 0 && (
              <span className="notif-badge">{unreadCount > 99 ? '99+' : unreadCount}</span>
            )}
          </button>

          {isNotifOpen && (
            <NotificationPopover
              notifications={notifications}
              onClose={() => setIsNotifOpen(false)}
              onMarkRead={onMarkNotifRead}
              onMarkAllRead={onMarkAllNotifsRead}
              onClearAll={onClearAllNotifs}
              onDelete={onDeleteNotif}
              onGenerateDigest={onGenerateDigest}
              onSelectJob={(jobId) => {
                setIsNotifOpen(false);
                onSelectJob?.(jobId);
              }}
            />
          )}
        </div>

        {/* Profile Switcher */}
        <div style={{ position: 'relative' }} ref={userMenuRef}>
          <button
            type="button"
            className={`topbar-profile-btn ${isUserMenuOpen ? 'open' : ''}`}
            onClick={() => {
              setIsNotifOpen(false);
              setIsUserMenuOpen((prev) => !prev);
            }}
            aria-expanded={isUserMenuOpen}
            aria-haspopup="menu"
            title="Switch profile or update resume"
          >
            <span className="topbar-avatar">{getInitials(candidate?.name)}</span>
            <span className="topbar-profile-name">{candidate?.name || 'Profile'}</span>
            {candidate && (
              <span className="topbar-exp-chip">{candidate.total_experience ?? 0}y</span>
            )}
            <ChevronDown size={14} className="topbar-chevron" />
          </button>

          {isUserMenuOpen && (
            <div className="user-menu-popover" role="menu">
              <div className="user-menu-header">
                <div className="user-menu-heading">
                  <Users size={13} />
                  <span>Profiles ({activeCandidates.length})</span>
                </div>
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  style={{ padding: '3px 9px', fontSize: '11px' }}
                  onClick={() => {
                    setIsUserMenuOpen(false);
                    onOpenUserModal?.();
                  }}
                >
                  Manage
                </button>
              </div>

              <div className="user-menu-list">
                {activeCandidates.length === 0 ? (
                  <div className="user-menu-empty">No profiles yet. Upload a resume to get started.</div>
                ) : (
                  activeCandidates.map((c) => {
                    const isActive = String(c.id) === String(activeCandidateId);
                    return (
                      <button
                        key={c.id}
                        type="button"
                        role="menuitem"
                        className={`user-menu-item ${isActive ? 'active' : ''}`}
                        onClick={() => {
                          if (!isActive) onSwitchCandidate?.(c.id);
                          setIsUserMenuOpen(false);
                        }}
                      >
                        <span className="user-menu-item-avatar">{getInitials(c.name)}</span>
                        <span className="user-menu-item-meta">
                          <span className="user-menu-item-name">{c.name || 'Candidate'}</span>
                          <span className="user-menu-item-sub">
                            {c.total_experience ?? 0}y exp{c.email ? ` · ${c.email}` : ''}
                          </span>
                        </span>
                        {isActive && <Check size={15} className="user-menu-check" />}
                      </button>
                    );
                  })
                )}
              </div>

              <div className="user-menu-footer">
                <button
                  type="button"
                  className="btn btn-secondary btn-small"
                  style={{ width: '100%' }}
                  onClick={() => {
                    setIsUserMenuOpen(false);
                    onOpenUserModal?.();
                  }}
                >
                  <UserPlus size={13} />
                  <span>Add New Profile</span>
                </button>
                <button
                  type="button"
                  className="btn btn-outline btn-small"
                  style={{ width: '100%' }}
                  onClick={() => {
                    setIsUserMenuOpen(false);
                    onUploadClick?.();
                  }}
                >
                  <Upload size={13} />
                  <span>Update Resume</span>
                </button>
              </div>
            </div>
          )}
        </div>
      </div>
    </header>
  );
}
