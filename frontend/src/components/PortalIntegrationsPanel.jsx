import React, { useState, useEffect, useCallback } from 'react';
import {
  KeyRound,
  Save,
  Trash2,
  CheckCircle2,
  AlertCircle,
  ExternalLink,
  RefreshCw,
  Shield,
  Building2,
  Plus,
  X,
} from 'lucide-react';
import { api } from '../api';

function IntegrationCard({ item, highlighted, onSaved, onShowToast }) {
  const [formValues, setFormValues] = useState(() => {
    const init = {};
    (item.fields || []).forEach((f) => {
      init[f.key] = f.secret ? '' : (item.config_values?.[f.key] ?? f.default ?? '');
    });
    return init;
  });
  const [saving, setSaving] = useState(false);
  const [testing, setTesting] = useState(false);
  const [testResult, setTestResult] = useState(null);

  useEffect(() => {
    const next = {};
    (item.fields || []).forEach((f) => {
      next[f.key] = f.secret ? '' : (item.config_values?.[f.key] ?? f.default ?? '');
    });
    setFormValues(next);
  }, [item.id, item.config_values, item.fields]);

  const isFieldVisible = (field) => {
    const cond = field.show_when || {};
    return Object.entries(cond).every(([k, expected]) => String(formValues[k] || '') === String(expected));
  };

  const handleSave = async ({ runTest = false } = {}) => {
    setSaving(true);
    setTestResult(null);
    const config = {};
    const secrets = {};
    (item.fields || []).forEach((f) => {
      if (f.secret) {
        if (String(formValues[f.key] || '').trim() !== '') {
          secrets[f.key] = String(formValues[f.key]).trim();
        }
      } else {
        config[f.key] = f.type === 'number' ? Number(formValues[f.key] || f.default || 0) : formValues[f.key];
      }
    });

    try {
      await api.saveIntegration(item.id, config, secrets);
      if (runTest) {
        setTesting(true);
        const res = await api.testIntegration(item.id);
        setTestResult(res);
        if (onShowToast) {
          onShowToast(
            `${item.name}: ${res.message}`,
            res.ok ? 'success' : 'error',
          );
        }
      } else if (onShowToast) {
        onShowToast(`Saved ${item.name} credentials securely.`);
      }
      if (onSaved) await onSaved();
    } catch (err) {
      setTestResult({ ok: false, status: 'ERROR', message: err.message });
      if (onShowToast) onShowToast(`Failed saving ${item.name}: ${err.message}`, 'error');
    } finally {
      setSaving(false);
      setTesting(false);
    }
  };

  const handleClear = async () => {
    try {
      await api.deleteIntegration(item.id);
      setTestResult(null);
      if (onShowToast) onShowToast(`Cleared saved credentials for ${item.name}.`);
      if (onSaved) await onSaved();
    } catch (err) {
      if (onShowToast) onShowToast(`Failed clearing ${item.name}: ${err.message}`, 'error');
    }
  };

  const statusColor = item.configured ? '#34d399' : '#38bdf8';
  const statusLabel = item.configured
    ? (item.credential_source === 'user_db' ? 'Configured (Encrypted)' : 'Configured (.env fallback)')
    : 'Setup Required';

  return (
    <div
      id={`integration-card-${item.id}`}
      className="card-box"
      style={{
        padding: '20px 22px',
        border: highlighted ? '1.5px solid #38bdf8' : '1px solid var(--border-default)',
        boxShadow: highlighted ? '0 0 0 3px rgba(56, 189, 248, 0.16)' : undefined,
      }}
    >
      <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', gap: '12px', marginBottom: '12px', flexWrap: 'wrap' }}>
        <div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
            <KeyRound size={17} color="#818cf8" />
            <span style={{ fontSize: '16px', fontWeight: 800, color: '#f8fafc' }}>{item.name}</span>
            <span
              style={{
                padding: '2px 8px',
                borderRadius: '999px',
                fontSize: '11px',
                fontWeight: 700,
                color: statusColor,
                background: item.configured ? 'rgba(16, 185, 129, 0.12)' : 'rgba(56, 189, 248, 0.12)',
                border: `1px solid ${item.configured ? 'rgba(16, 185, 129, 0.35)' : 'rgba(56, 189, 248, 0.35)'}`,
              }}
            >
              {statusLabel}
            </span>
          </div>
          <p style={{ fontSize: '12.5px', color: 'var(--text-muted)', marginTop: '4px', lineHeight: 1.5 }}>
            {item.description}
          </p>
          {item.portal_ids?.length > 0 && (
            <div style={{ fontSize: '11px', color: 'var(--text-dim)', fontFamily: 'var(--font-mono)', marginTop: '3px' }}>
              Used by: {item.portal_ids.join(', ')}
            </div>
          )}
        </div>
        {item.docs_url && (
          <a href={item.docs_url} target="_blank" rel="noreferrer" className="btn btn-outline btn-small" style={{ fontSize: '11.5px', textDecoration: 'none' }}>
            <ExternalLink size={12} />
            <span>Docs</span>
          </a>
        )}
      </div>

      {item.decrypt_error && (
        <div style={{ padding: '8px 12px', marginBottom: '12px', borderRadius: '6px', background: 'rgba(239, 68, 68, 0.12)', border: '1px solid rgba(239, 68, 68, 0.35)', color: '#fca5a5', fontSize: '12px' }}>
          <AlertCircle size={13} style={{ verticalAlign: 'middle', marginRight: '6px' }} />
          {item.decrypt_error}
        </div>
      )}

      <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(220px, 1fr))', gap: '12px', marginBottom: '14px' }}>
        {(item.fields || []).filter(isFieldVisible).map((f) => {
          const isSavedSecret = f.secret && item.has_secrets?.[f.key];
          const maskHint = item.secret_masks?.[f.key] || '';
          return (
            <div key={f.key} style={{ display: 'flex', flexDirection: 'column', gap: '4px' }}>
              <label style={{ fontSize: '11.5px', fontWeight: 700, color: '#cbd5e1' }}>
                {f.label}
                {f.required && <span style={{ color: '#fb7185', marginLeft: '3px' }}>*</span>}
                {isSavedSecret && (
                  <span style={{ color: '#34d399', fontWeight: 600, fontFamily: 'var(--font-mono)', fontSize: '10.5px', marginLeft: '6px' }}>
                    saved ({maskHint})
                  </span>
                )}
              </label>
              {f.type === 'select' ? (
                <select
                  className="form-input"
                  value={formValues[f.key] ?? ''}
                  onChange={(e) => setFormValues((prev) => ({ ...prev, [f.key]: e.target.value }))}
                  style={{ height: '38px', fontSize: '13px' }}
                >
                  {(f.options || []).map((opt) => (
                    <option key={opt.value} value={opt.value}>{opt.label}</option>
                  ))}
                </select>
              ) : (
                <input
                  type={f.type === 'password' ? 'password' : (f.type === 'number' ? 'number' : 'text')}
                  className="form-input"
                  value={formValues[f.key] ?? ''}
                  placeholder={isSavedSecret ? 'Leave blank to keep existing secret' : (f.placeholder || '')}
                  autoComplete="new-password"
                  onChange={(e) => setFormValues((prev) => ({ ...prev, [f.key]: e.target.value }))}
                  style={{ height: '38px', fontSize: '13px', fontFamily: f.secret ? 'var(--font-mono)' : undefined }}
                />
              )}
            </div>
          );
        })}
      </div>

      {(testResult || item.last_test_message) && (
        <div
          style={{
            padding: '8px 12px',
            marginBottom: '12px',
            borderRadius: '6px',
            fontSize: '12px',
            display: 'flex',
            alignItems: 'center',
            gap: '8px',
            background: (testResult ? testResult.ok : item.last_test_status === 'OK') ? 'rgba(16, 185, 129, 0.1)' : 'rgba(239, 68, 68, 0.1)',
            border: `1px solid ${(testResult ? testResult.ok : item.last_test_status === 'OK') ? 'rgba(16, 185, 129, 0.3)' : 'rgba(239, 68, 68, 0.3)'}`,
            color: (testResult ? testResult.ok : item.last_test_status === 'OK') ? '#6ee7b7' : '#fca5a5',
          }}
        >
          {(testResult ? testResult.ok : item.last_test_status === 'OK') ? <CheckCircle2 size={14} /> : <AlertCircle size={14} />}
          <span>{testResult ? testResult.message : `Last test (${item.last_test_status}): ${item.last_test_message}`}</span>
        </div>
      )}

      <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap', alignItems: 'center', justifyContent: 'space-between' }}>
        <div style={{ display: 'flex', gap: '8px', flexWrap: 'wrap' }}>
          <button
            type="button"
            className="btn btn-primary btn-small"
            disabled={saving || testing}
            onClick={() => handleSave({ runTest: true })}
            style={{ display: 'inline-flex', alignItems: 'center', gap: '6px' }}
          >
            {testing ? <RefreshCw size={13} className="spin" /> : <Save size={13} />}
            <span>{testing ? 'Testing...' : 'Save & Test Connection'}</span>
          </button>
          <button
            type="button"
            className="btn btn-outline btn-small"
            disabled={saving || testing}
            onClick={() => handleSave({ runTest: false })}
          >
            Save Only
          </button>
        </div>
        {item.credential_source === 'user_db' && (
          <button
            type="button"
            className="btn btn-outline btn-small"
            disabled={saving || testing}
            onClick={handleClear}
            style={{ color: '#f87171', borderColor: 'rgba(239, 68, 68, 0.3)' }}
          >
            <Trash2 size={12} />
            <span>Clear</span>
          </button>
        )}
      </div>
    </div>
  );
}

export default function PortalIntegrationsPanel({
  highlightIntegrationId = null,
  onShowToast,
  candidateName = '',
}) {
  const [integrations, setIntegrations] = useState([]);
  const [customBoards, setCustomBoards] = useState([]);
  const [boardDraft, setBoardDraft] = useState('');
  const [loading, setLoading] = useState(true);
  const [savingBoards, setSavingBoards] = useState(false);

  const loadData = useCallback(async () => {
    setLoading(true);
    try {
      const res = await api.getIntegrations();
      setIntegrations(res?.integrations || []);
      setCustomBoards(res?.custom_ats_boards || []);
    } catch (err) {
      if (onShowToast) onShowToast(`Failed loading integrations: ${err.message}`, 'error');
    } finally {
      setLoading(false);
    }
  }, [onShowToast]);

  useEffect(() => {
    loadData();
  }, [loadData]);

  useEffect(() => {
    if (!highlightIntegrationId || loading) return;
    const el = document.getElementById(`integration-card-${highlightIntegrationId}`);
    if (el) {
      el.scrollIntoView({ behavior: 'smooth', block: 'center' });
    }
  }, [highlightIntegrationId, loading]);

  const handleAddBoard = async () => {
    const val = boardDraft.trim();
    if (!val || customBoards.includes(val)) return;
    const next = [...customBoards, val];
    setSavingBoards(true);
    try {
      await api.saveCustomAtsBoards(next);
      setCustomBoards(next);
      setBoardDraft('');
      if (onShowToast) onShowToast(`Added ATS board '${val}'.`);
    } catch (err) {
      if (onShowToast) onShowToast(`Failed adding board: ${err.message}`, 'error');
    } finally {
      setSavingBoards(false);
    }
  };

  const handleRemoveBoard = async (slug) => {
    const next = customBoards.filter((b) => b !== slug);
    setSavingBoards(true);
    try {
      await api.saveCustomAtsBoards(next);
      setCustomBoards(next);
    } catch (err) {
      if (onShowToast) onShowToast(`Failed removing board: ${err.message}`, 'error');
    } finally {
      setSavingBoards(false);
    }
  };

  return (
    <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
      <div
        className="card-box"
        style={{
          padding: '16px 20px',
          background: 'rgba(99, 102, 241, 0.08)',
          borderColor: 'rgba(99, 102, 241, 0.28)',
          display: 'flex',
          alignItems: 'center',
          gap: '12px',
          fontSize: '13px',
          color: '#e2e8f0',
        }}
      >
        <Shield size={18} color="#818cf8" style={{ flexShrink: 0 }} />
        <div>
          <strong>Encrypted Per-User Portal Credentials{candidateName ? ` — ${candidateName}` : ''}</strong>
          <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '2px' }}>
            Secrets are encrypted at rest in SQLite with Fernet (`APP_SECRET_KEY`). Saved user credentials take priority over `.env` fallback values.
          </div>
        </div>
      </div>

      {loading ? (
        <div className="card-box" style={{ padding: '24px', color: 'var(--text-muted)', textAlign: 'center' }}>
          Loading portal integration schemas...
        </div>
      ) : (
        integrations.map((item) => (
          <IntegrationCard
            key={item.id}
            item={item}
            highlighted={highlightIntegrationId === item.id}
            onSaved={loadData}
            onShowToast={onShowToast}
          />
        ))
      )}

      {/* Per-User Custom ATS Company Boards */}
      <div className="card-box" style={{ padding: '20px 22px' }}>
        <div style={{ display: 'flex', alignItems: 'center', gap: '8px', fontSize: '16px', fontWeight: 800, color: '#f8fafc', marginBottom: '6px' }}>
          <Building2 size={17} color="#34d399" />
          <span>Custom ATS Company Boards (Greenhouse / Lever / Ashby)</span>
        </div>
        <p style={{ fontSize: '12.5px', color: 'var(--text-muted)', marginBottom: '12px' }}>
          Add company board slugs or full careers URLs to monitor specifically for your profile (e.g. <code>stripe</code>, <code>linear</code>, or <code>https://boards.greenhouse.io/acme</code>).
        </p>
        <div style={{ display: 'flex', gap: '8px', marginBottom: '12px' }}>
          <input
            type="text"
            className="form-input"
            value={boardDraft}
            onChange={(e) => setBoardDraft(e.target.value)}
            onKeyDown={(e) => {
              if (e.key === 'Enter') {
                e.preventDefault();
                handleAddBoard();
              }
            }}
            placeholder="Company slug or ATS URL..."
            style={{ flex: 1, height: '38px', fontSize: '13px' }}
          />
          <button
            type="button"
            className="btn btn-primary btn-small"
            disabled={savingBoards || !boardDraft.trim()}
            onClick={handleAddBoard}
            style={{ height: '38px', padding: '0 14px', display: 'inline-flex', alignItems: 'center', gap: '5px' }}
          >
            <Plus size={14} />
            <span>Add Board</span>
          </button>
        </div>
        {customBoards.length === 0 ? (
          <div style={{ fontSize: '12px', color: 'var(--text-dim)' }}>No custom ATS boards added for this user yet.</div>
        ) : (
          <div style={{ display: 'flex', flexWrap: 'wrap', gap: '6px' }}>
            {customBoards.map((slug) => (
              <span
                key={slug}
                style={{
                  display: 'inline-flex',
                  alignItems: 'center',
                  gap: '6px',
                  padding: '4px 10px',
                  borderRadius: '999px',
                  background: 'rgba(16, 185, 129, 0.12)',
                  border: '1px solid rgba(16, 185, 129, 0.3)',
                  color: '#6ee7b7',
                  fontSize: '12px',
                  fontFamily: 'var(--font-mono)',
                }}
              >
                {slug}
                <button
                  type="button"
                  onClick={() => handleRemoveBoard(slug)}
                  style={{ background: 'none', border: 'none', color: '#94a3b8', cursor: 'pointer', display: 'inline-flex', padding: 0 }}
                  aria-label={`Remove ${slug}`}
                >
                  <X size={12} />
                </button>
              </span>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
