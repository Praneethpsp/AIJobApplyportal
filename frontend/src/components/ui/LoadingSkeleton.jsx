import React from 'react';

export function SkeletonCardList({ count = 4 }) {
  return (
    <div className="skeleton-stack" aria-busy="true" aria-label="Loading items">
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="skeleton-card">
          <div className="skeleton-row" style={{ justifyContent: 'space-between' }}>
            <div className="skeleton-block" style={{ width: '44%', height: '18px' }} />
            <div className="skeleton-block" style={{ width: '72px', height: '24px', borderRadius: '999px' }} />
          </div>
          <div className="skeleton-block" style={{ width: '68%', height: '13px' }} />
          <div className="skeleton-row">
            <div className="skeleton-block" style={{ width: '80px', height: '22px', borderRadius: '999px' }} />
            <div className="skeleton-block" style={{ width: '96px', height: '22px', borderRadius: '999px' }} />
            <div className="skeleton-block" style={{ width: '64px', height: '22px', borderRadius: '999px' }} />
          </div>
        </div>
      ))}
    </div>
  );
}

export function SkeletonKpiGrid({ count = 6 }) {
  return (
    <div className="kpi-grid-responsive" aria-busy="true" aria-label="Loading summary metrics">
      {Array.from({ length: count }).map((_, idx) => (
        <div key={idx} className="skeleton-card" style={{ gap: '10px', padding: '16px 18px' }}>
          <div className="skeleton-block" style={{ width: '55%', height: '11px' }} />
          <div className="skeleton-block" style={{ width: '40%', height: '28px' }} />
          <div className="skeleton-block" style={{ width: '70%', height: '11px' }} />
        </div>
      ))}
    </div>
  );
}
