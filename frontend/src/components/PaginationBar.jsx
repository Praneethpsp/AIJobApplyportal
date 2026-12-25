import React, { useState } from 'react';
import { ChevronLeft, ChevronRight } from 'lucide-react';

export default function PaginationBar({
  currentPage,
  totalPages,
  onPageChange,
  totalItems,
  pageSize,
  itemLabel = 'items',
  showInfo = true,
  style
}) {
  const [draftPage, setDraftPage] = useState(null);
  const inputValue = draftPage ?? String(currentPage);

  if (!totalPages || totalPages <= 1) {
    if (!showInfo || totalItems == null) return null;
    return (
      <div className="pagination-bar" style={style}>
        <div className="page-info-text">
          Showing <b>{totalItems}</b> {itemLabel}
        </div>
      </div>
    );
  }

  const handleCommit = () => {
    const parsed = parseInt(inputValue, 10);
    setDraftPage(null);
    if (!isNaN(parsed)) {
      const clamped = Math.max(1, Math.min(parsed, totalPages));
      if (clamped !== currentPage) {
        onPageChange(clamped);
      }
    }
  };

  const handleKeyDown = (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      handleCommit();
      e.currentTarget.blur();
    } else if (e.key === 'Escape') {
      setDraftPage(null);
      e.currentTarget.blur();
    }
  };

  const startItem = pageSize ? (currentPage - 1) * pageSize + 1 : undefined;
  const endItem = pageSize && totalItems ? Math.min(currentPage * pageSize, totalItems) : undefined;

  return (
    <div className="pagination-bar" style={style}>
      {showInfo && totalItems != null && pageSize != null && (
        <div className="page-info-text">
          Showing <b>{startItem}</b> - <b>{endItem}</b> of <b>{totalItems}</b> {itemLabel}
        </div>
      )}

      <div className="page-controls" style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
        <button
          className="page-btn"
          disabled={currentPage <= 1}
          onClick={() => onPageChange(Math.max(1, currentPage - 1))}
          title="Previous page"
        >
          <ChevronLeft size={16} />
          <span>Prev</span>
        </button>

        {/* Editable Page Number Input Box */}
        <div
          className="page-input-wrap"
          style={{
            display: 'inline-flex',
            alignItems: 'center',
            gap: '6px',
            background: 'var(--bg-card-subtle, rgba(15, 23, 42, 0.6))',
            border: '1px solid var(--border-default, #2a3756)',
            padding: '3px 8px',
            borderRadius: 'var(--radius-sm, 6px)',
            fontSize: '13px',
            color: 'var(--text-muted, #cbd5e1)'
          }}
          title="Click to type page number and press Enter to jump"
        >
          <span style={{ fontSize: '12px', fontWeight: 600, color: 'var(--text-dim, #94a3b8)' }}>Page</span>
          <input
            type="number"
            min={1}
            max={totalPages}
            value={inputValue}
            onChange={(e) => setDraftPage(e.target.value)}
            onKeyDown={handleKeyDown}
            onBlur={handleCommit}
            onFocus={(e) => e.target.select()}
            className="pagination-page-input"
            style={{
              width: totalPages >= 100 ? '48px' : '38px',
              textAlign: 'center',
              fontWeight: 800,
              fontSize: '13.5px',
              color: '#ffffff',
              background: 'rgba(99, 102, 241, 0.15)',
              border: '1px solid var(--accent-primary, #6366f1)',
              borderRadius: '4px',
              padding: '2px 4px',
              outline: 'none',
              cursor: 'text'
            }}
          />
          <span style={{ fontSize: '12.5px', fontWeight: 600, color: 'var(--text-muted, #cbd5e1)' }}>
            of <strong style={{ color: '#ffffff' }}>{totalPages}</strong>
          </span>
        </div>

        {/* Direct numeric buttons for small total pages */}
        {totalPages <= 7 && Array.from({ length: totalPages }).map((_, idx) => {
          const pageNum = idx + 1;
          return (
            <button
              key={pageNum}
              className={`page-btn ${currentPage === pageNum ? 'active' : ''}`}
              onClick={() => onPageChange(pageNum)}
              style={{
                minWidth: '32px',
                padding: '0 6px',
                fontWeight: currentPage === pageNum ? 800 : 500
              }}
            >
              {pageNum}
            </button>
          );
        })}

        <button
          className="page-btn"
          disabled={currentPage >= totalPages}
          onClick={() => onPageChange(Math.min(totalPages, currentPage + 1))}
          title="Next page"
        >
          <span>Next</span>
          <ChevronRight size={16} />
        </button>
      </div>
    </div>
  );
}
