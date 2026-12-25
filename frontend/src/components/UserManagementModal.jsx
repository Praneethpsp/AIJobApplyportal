import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { 
  Users, 
  UserPlus, 
  Trash2, 
  RotateCcw, 
  Check, 
  UploadCloud, 
  FileText, 
  Sparkles, 
  Briefcase, 
  MapPin, 
  Mail, 
  Phone, 
  Award, 
  AlertCircle, 
  X,
  CheckCircle2,
  ChevronDown,
  ChevronRight
} from 'lucide-react';

export default function UserManagementModal({
  isOpen,
  onClose,
  candidates = [],
  activeCandidateId,
  onSwitchCandidate,
  onCreateCandidate,
  onDeleteCandidate,
  onRestoreCandidate,
  onUploadResumeNewUser,
  showToast
}) {
  const [activeTab, setActiveTab] = useState('switch'); // 'switch' | 'add'
  const [addMode, setAddMode] = useState('upload'); // 'upload' | 'manual'
  
  // Drag and drop resume state
  const [dragOver, setDragOver] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  // Manual form state
  const [formData, setFormData] = useState({
    name: '',
    email: '',
    phone: '',
    total_experience: '',
    target_roles: '',
    skills: '',
    target_locations: 'Remote, Bangalore'
  });

  // Soft-delete confirmation state
  const [deleteCandidateTarget, setDeleteCandidateTarget] = useState(null);

  // Archived accordion state
  const [showArchived, setShowArchived] = useState(false);

  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

  const activeCandidates = candidates.filter(c => !c.is_deleted);
  const archivedCandidates = candidates.filter(c => c.is_deleted);

  // Handle Drag & Drop
  const handleDrop = (e) => {
    e.preventDefault();
    setDragOver(false);
    if (e.dataTransfer.files && e.dataTransfer.files[0]) {
      setSelectedFile(e.dataTransfer.files[0]);
    }
  };

  const handleFileChange = (e) => {
    if (e.target.files && e.target.files[0]) {
      setSelectedFile(e.target.files[0]);
    }
  };

  const handleUploadSubmit = async () => {
    if (!selectedFile) return;
    setIsSubmitting(true);
    try {
      await onUploadResumeNewUser(selectedFile);
      setSelectedFile(null);
      onClose();
    } catch (err) {
      showToast(err.message || 'Failed to upload and create candidate', 'danger');
    } finally {
      setIsSubmitting(false);
    }
  };

  // Handle Manual Form Submit
  const handleManualSubmit = async (e) => {
    e.preventDefault();
    if (!formData.name.trim()) {
      showToast('Name is required', 'danger');
      return;
    }
    setIsSubmitting(true);
    try {
      const skillsArray = formData.skills
        .split(',')
        .map(s => s.trim())
        .filter(Boolean);
      const rolesArray = formData.target_roles
        .split(',')
        .map(r => r.trim())
        .filter(Boolean);
      const locsArray = formData.target_locations
        .split(',')
        .map(l => l.trim())
        .filter(Boolean);

      const payload = {
        name: formData.name.trim(),
        email: formData.email.trim(),
        phone: formData.phone.trim(),
        total_experience: parseFloat(formData.total_experience) || 0,
        skills: skillsArray,
        target_roles: rolesArray.length ? rolesArray : ['Software Engineer'],
        target_locations: locsArray.length ? locsArray : ['Remote', 'Bangalore'],
      };

      await onCreateCandidate(payload);
      setFormData({
        name: '',
        email: '',
        phone: '',
        total_experience: '',
        target_roles: '',
        skills: '',
        target_locations: 'Remote, Bangalore'
      });
      onClose();
    } catch (err) {
      showToast(err.message || 'Failed to create candidate profile', 'danger');
    } finally {
      setIsSubmitting(false);
    }
  };

  const confirmSoftDelete = async () => {
    if (!deleteCandidateTarget) return;
    try {
      await onDeleteCandidate(deleteCandidateTarget.id);
      setDeleteCandidateTarget(null);
    } catch (err) {
      showToast(err.message || 'Could not delete candidate', 'danger');
    }
  };

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div 
        className="modal-content-card" 
        onClick={(e) => e.stopPropagation()} 
        style={{ maxWidth: '680px', width: '95vw', maxHeight: '90vh', display: 'flex', flexDirection: 'column' }}
      >
        
        {/* Header */}
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px', flexShrink: 0 }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div className="brand-logo-icon" style={{ width: '36px', height: '36px', fontSize: '18px', background: 'var(--accent-gradient)' }}>
              👥
            </div>
            <div>
              <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '8px' }}>
                <span>User Profiles & Switching</span>
                <span className="tag-badge" style={{ background: 'rgba(99, 102, 241, 0.2)', color: '#a5b4fc', fontSize: '11px' }}>
                  {activeCandidates.length} Active {activeCandidates.length === 1 ? 'User' : 'Users'}
                </span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                Switch between candidates, add new profiles, or archive with soft-delete protection
              </div>
            </div>
          </div>
          <button className="modal-close" onClick={onClose} title="Close modal (Esc)">
            <X size={18} color="#f8fafc" />
          </button>
        </div>

        {/* Tab Navigation */}
        <div style={{ 
          display: 'flex', 
          gap: '8px', 
          borderBottom: '1px solid var(--border-default)', 
          paddingBottom: '12px', 
          marginBottom: '16px',
          flexShrink: 0 
        }}>
          <button 
            type="button"
            className={`btn ${activeTab === 'switch' ? 'btn-primary' : 'btn-secondary'} btn-small`}
            onClick={() => setActiveTab('switch')}
            style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
          >
            <Users size={14} />
            <span>Switch / Manage Users ({activeCandidates.length})</span>
          </button>
          <button 
            type="button"
            className={`btn ${activeTab === 'add' ? 'btn-primary' : 'btn-secondary'} btn-small`}
            onClick={() => setActiveTab('add')}
            style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
          >
            <UserPlus size={14} />
            <span>+ Add New User</span>
          </button>
        </div>

        {/* Modal Body */}
        <div style={{ overflowY: 'auto', flex: 1, paddingRight: '4px' }}>
          
          {/* TAB 1: SWITCH & MANAGE USERS */}
          {activeTab === 'switch' && (
            <div>
              <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                {activeCandidates.map((c) => {
                  const isActive = String(c.id) === String(activeCandidateId);
                  const initials = c.name ? c.name.split(' ').map(n => n[0]).join('').slice(0, 2).toUpperCase() : 'U';

                  return (
                    <div 
                      key={c.id}
                      style={{
                        padding: '14px 16px',
                        background: isActive ? 'linear-gradient(135deg, rgba(99, 102, 241, 0.16) 0%, rgba(30, 41, 59, 0.7) 100%)' : 'rgba(30, 41, 59, 0.45)',
                        border: `1.5px solid ${isActive ? 'var(--accent-primary)' : 'var(--border-subtle)'}`,
                        borderRadius: 'var(--radius-md)',
                        display: 'flex',
                        alignItems: 'center',
                        justifyContent: 'space-between',
                        gap: '12px',
                        transition: 'all 0.2s ease',
                        boxShadow: isActive ? '0 4px 16px rgba(99, 102, 241, 0.15)' : 'none'
                      }}
                    >
                      <div style={{ display: 'flex', alignItems: 'center', gap: '14px', minWidth: 0, flex: 1 }}>
                        <div 
                          style={{ 
                            width: '42px', 
                            height: '42px', 
                            borderRadius: '50%', 
                            background: isActive ? 'var(--accent-gradient)' : 'linear-gradient(135deg, #475569 0%, #1e293b 100%)',
                            display: 'flex', 
                            alignItems: 'center', 
                            justifyContent: 'center', 
                            color: '#fff', 
                            fontWeight: 800, 
                            fontSize: '14px',
                            flexShrink: 0,
                            boxShadow: '0 2px 8px rgba(0,0,0,0.3)'
                          }}
                        >
                          {initials}
                        </div>

                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexWrap: 'wrap' }}>
                            <span style={{ fontWeight: 800, color: '#fff', fontSize: '15px' }}>
                              {c.name || 'Unnamed Candidate'}
                            </span>
                            {isActive && (
                              <span className="tag-badge" style={{ background: 'var(--success)', color: '#fff', fontSize: '10px', padding: '1px 8px' }}>
                                ✓ Active Profile
                              </span>
                            )}
                            <span className="tag-badge" style={{ background: 'rgba(255,255,255,0.08)', color: '#94a3b8', fontSize: '11px' }}>
                              {c.total_experience ?? 0}y Exp
                            </span>
                          </div>

                          <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '2px', display: 'flex', alignItems: 'center', gap: '12px', flexWrap: 'wrap' }}>
                            {c.email && (
                              <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                                <Mail size={12} />
                                <span>{c.email}</span>
                              </span>
                            )}
                            {c.phone && (
                              <span style={{ display: 'flex', alignItems: 'center', gap: '4px' }}>
                                <Phone size={12} />
                                <span>{c.phone}</span>
                              </span>
                            )}
                          </div>

                          {/* Skills preview */}
                          {c.skills && c.skills.length > 0 && (
                            <div style={{ display: 'flex', gap: '4px', marginTop: '6px', flexWrap: 'wrap' }}>
                              {c.skills.slice(0, 5).map((s, idx) => (
                                <span key={idx} className="tag-badge tag-skill-candidate" style={{ fontSize: '10px', padding: '1px 6px' }}>
                                  {s}
                                </span>
                              ))}
                              {c.skills.length > 5 && (
                                <span style={{ fontSize: '10px', color: 'var(--text-muted)', alignSelf: 'center' }}>
                                  +{c.skills.length - 5} more
                                </span>
                              )}
                            </div>
                          )}

                          {/* Stat counters */}
                          <div style={{ display: 'flex', gap: '12px', marginTop: '6px', fontSize: '11px', color: 'var(--text-muted)' }}>
                            <span>🎯 <strong>{c.eligible_count ?? 0}</strong> Eligible</span>
                            <span>📋 <strong>{c.applications_count ?? 0}</strong> Applications</span>
                          </div>
                        </div>
                      </div>

                      {/* Actions */}
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px', flexShrink: 0 }}>
                        {!isActive ? (
                          <button
                            type="button"
                            className="btn btn-secondary btn-small"
                            onClick={() => {
                              onSwitchCandidate(c.id);
                              onClose();
                            }}
                            title={`Switch active profile to ${c.name}`}
                            style={{ fontWeight: 700 }}
                          >
                            Switch
                          </button>
                        ) : (
                          <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--success)', display: 'flex', alignItems: 'center', gap: '4px', padding: '0 8px' }}>
                            <Check size={16} />
                            <span>Current</span>
                          </div>
                        )}

                        {/* Soft Delete Action Button */}
                        <button
                          type="button"
                          className="btn btn-outline btn-small"
                          disabled={activeCandidates.length <= 1}
                          onClick={() => setDeleteCandidateTarget(c)}
                          title={activeCandidates.length <= 1 ? "Cannot delete the last active user profile" : `Soft delete ${c.name}`}
                          style={{ 
                            color: activeCandidates.length <= 1 ? '#475569' : '#f87171', 
                            borderColor: activeCandidates.length <= 1 ? '#334155' : 'rgba(239, 68, 68, 0.3)',
                            padding: '6px 8px'
                          }}
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                    </div>
                  );
                })}
              </div>

              {/* Archived Users Section */}
              {archivedCandidates.length > 0 && (
                <div style={{ marginTop: '20px', borderTop: '1px solid var(--border-subtle)', paddingTop: '14px' }}>
                  <button
                    type="button"
                    onClick={() => setShowArchived(!showArchived)}
                    style={{ 
                      background: 'none', 
                      border: 'none', 
                      color: 'var(--text-muted)', 
                      display: 'flex', 
                      alignItems: 'center', 
                      gap: '6px', 
                      cursor: 'pointer',
                      fontSize: '12px',
                      fontWeight: 700,
                      padding: 0
                    }}
                  >
                    {showArchived ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                    <span>Archived / Soft-Deleted Users ({archivedCandidates.length})</span>
                  </button>

                  {showArchived && (
                    <div style={{ display: 'flex', flexDirection: 'column', gap: '8px', marginTop: '10px' }}>
                      {archivedCandidates.map((c) => (
                        <div 
                          key={c.id}
                          style={{
                            padding: '10px 14px',
                            background: 'rgba(15, 23, 42, 0.6)',
                            border: '1px dashed rgba(255, 255, 255, 0.1)',
                            borderRadius: 'var(--radius-md)',
                            display: 'flex',
                            alignItems: 'center',
                            justifyContent: 'space-between',
                            opacity: 0.8
                          }}
                        >
                          <div>
                            <div style={{ fontWeight: 700, color: '#94a3b8', fontSize: '13px' }}>
                              {c.name || 'Unnamed Candidate'}
                            </div>
                            <div style={{ fontSize: '11px', color: '#64748b' }}>
                              Archived · {c.email || 'No email'} · {c.total_experience ?? 0}y Exp
                            </div>
                          </div>
                          <button
                            type="button"
                            className="btn btn-outline btn-small"
                            onClick={() => onRestoreCandidate(c.id)}
                            title="Restore this user profile"
                            style={{ display: 'flex', alignItems: 'center', gap: '4px', fontSize: '11px', color: '#38bdf8', borderColor: 'rgba(56, 189, 248, 0.3)' }}
                          >
                            <RotateCcw size={12} />
                            <span>Restore</span>
                          </button>
                        </div>
                      ))}
                    </div>
                  )}
                </div>
              )}
            </div>
          )}

          {/* TAB 2: ADD NEW USER */}
          {activeTab === 'add' && (
            <div>
              {/* Option Selector: Upload Resume vs Manual */}
              <div style={{ display: 'flex', gap: '10px', marginBottom: '16px' }}>
                <div 
                  onClick={() => setAddMode('upload')}
                  style={{
                    flex: 1,
                    padding: '12px 14px',
                    borderRadius: 'var(--radius-md)',
                    border: `1.5px solid ${addMode === 'upload' ? 'var(--accent-primary)' : 'var(--border-subtle)'}`,
                    background: addMode === 'upload' ? 'rgba(99, 102, 241, 0.1)' : 'var(--bg-input)',
                    cursor: 'pointer',
                    transition: 'all 0.2s ease',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '10px'
                  }}
                >
                  <UploadCloud size={20} color={addMode === 'upload' ? 'var(--accent-primary)' : 'var(--text-muted)'} />
                  <div>
                    <div style={{ fontWeight: 700, fontSize: '13px', color: '#fff' }}>
                      Option A: Upload Resume
                    </div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                      Instant AI extraction of skills, experience & roles
                    </div>
                  </div>
                </div>

                <div 
                  onClick={() => setAddMode('manual')}
                  style={{
                    flex: 1,
                    padding: '12px 14px',
                    borderRadius: 'var(--radius-md)',
                    border: `1.5px solid ${addMode === 'manual' ? 'var(--accent-primary)' : 'var(--border-subtle)'}`,
                    background: addMode === 'manual' ? 'rgba(99, 102, 241, 0.1)' : 'var(--bg-input)',
                    cursor: 'pointer',
                    transition: 'all 0.2s ease',
                    display: 'flex',
                    alignItems: 'center',
                    gap: '10px'
                  }}
                >
                  <FileText size={20} color={addMode === 'manual' ? 'var(--accent-primary)' : 'var(--text-muted)'} />
                  <div>
                    <div style={{ fontWeight: 700, fontSize: '13px', color: '#fff' }}>
                      Option B: Quick Form
                    </div>
                    <div style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                      Manually enter candidate details & target criteria
                    </div>
                  </div>
                </div>
              </div>

              {/* Mode 1: Drag & Drop Resume */}
              {addMode === 'upload' && (
                <div>
                  <div
                    onDragOver={(e) => { e.preventDefault(); setDragOver(true); }}
                    onDragLeave={() => setDragOver(false)}
                    onDrop={handleDrop}
                    style={{
                      border: `2px dashed ${dragOver ? 'var(--accent-primary)' : 'var(--border-default)'}`,
                      borderRadius: 'var(--radius-md)',
                      padding: '36px 20px',
                      textAlign: 'center',
                      background: dragOver ? 'rgba(99, 102, 241, 0.08)' : 'var(--bg-input)',
                      cursor: 'pointer',
                      transition: 'all 0.2s ease',
                      marginBottom: '18px'
                    }}
                    onClick={() => document.getElementById('newUserResumeInput')?.click()}
                  >
                    <input
                      id="newUserResumeInput"
                      type="file"
                      accept=".pdf,.docx,.txt,.md"
                      style={{ display: 'none' }}
                      onChange={handleFileChange}
                    />

                    <UploadCloud size={44} color="var(--accent-primary)" style={{ margin: '0 auto 12px' }} />
                    
                    {selectedFile ? (
                      <div>
                        <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '6px' }}>
                          <CheckCircle2 size={16} color="var(--success)" />
                          <span>{selectedFile.name}</span>
                        </div>
                        <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '4px' }}>
                          {(selectedFile.size / 1024).toFixed(1)} KB · Ready to create user & calculate matches
                        </div>
                      </div>
                    ) : (
                      <div>
                        <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px' }}>
                          Drag and drop new candidate resume here
                        </div>
                        <div style={{ fontSize: '12px', color: 'var(--text-muted)', margin: '6px 0 12px' }}>
                          Supports PDF, DOCX, TXT, and Markdown files up to 10MB
                        </div>
                        <button type="button" className="btn btn-secondary btn-small">
                          Browse Files
                        </button>
                      </div>
                    )}
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                    <button type="button" className="btn btn-secondary" onClick={() => setActiveTab('switch')}>
                      Cancel
                    </button>
                    <button 
                      type="button" 
                      className="btn btn-gradient"
                      disabled={!selectedFile || isSubmitting}
                      onClick={handleUploadSubmit}
                      style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
                    >
                      <Sparkles size={15} />
                      <span>{isSubmitting ? 'Extracting & Adding User...' : 'Add Candidate from Resume'}</span>
                    </button>
                  </div>
                </div>
              )}

              {/* Mode 2: Quick Form */}
              {addMode === 'manual' && (
                <form onSubmit={handleManualSubmit}>
                  <div style={{ display: 'grid', gridTemplateColumns: '1fr 1fr', gap: '12px', marginBottom: '14px' }}>
                    <div>
                      <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                        Candidate Full Name *
                      </label>
                      <input
                        type="text"
                        className="input-field"
                        placeholder="e.g. Sarah Connor"
                        value={formData.name}
                        onChange={(e) => setFormData({ ...formData, name: e.target.value })}
                        required
                        style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                      />
                    </div>

                    <div>
                      <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                        Email Address
                      </label>
                      <input
                        type="email"
                        className="input-field"
                        placeholder="sarah@example.com"
                        value={formData.email}
                        onChange={(e) => setFormData({ ...formData, email: e.target.value })}
                        style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                      />
                    </div>

                    <div>
                      <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                        Phone Number
                      </label>
                      <input
                        type="text"
                        className="input-field"
                        placeholder="+91 9876543210"
                        value={formData.phone}
                        onChange={(e) => setFormData({ ...formData, phone: e.target.value })}
                        style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                      />
                    </div>

                    <div>
                      <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                        Total Experience (Years)
                      </label>
                      <input
                        type="number"
                        step="0.5"
                        min="0"
                        max="40"
                        className="input-field"
                        placeholder="e.g. 4.5"
                        value={formData.total_experience}
                        onChange={(e) => setFormData({ ...formData, total_experience: e.target.value })}
                        style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                      />
                    </div>
                  </div>

                  <div style={{ marginBottom: '14px' }}>
                    <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                      Target Roles (comma separated)
                    </label>
                    <input
                      type="text"
                      className="input-field"
                      placeholder="e.g. Frontend Engineer, React Developer, Full Stack Engineer"
                      value={formData.target_roles}
                      onChange={(e) => setFormData({ ...formData, target_roles: e.target.value })}
                      style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                    />
                  </div>

                  <div style={{ marginBottom: '14px' }}>
                    <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                      Technical Skills (comma separated)
                    </label>
                    <input
                      type="text"
                      className="input-field"
                      placeholder="e.g. React, TypeScript, JavaScript, CSS, HTML, Redux, Next.js"
                      value={formData.skills}
                      onChange={(e) => setFormData({ ...formData, skills: e.target.value })}
                      style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                    />
                  </div>

                  <div style={{ marginBottom: '20px' }}>
                    <label style={{ display: 'block', fontSize: '12px', fontWeight: 700, color: '#e2e8f0', marginBottom: '4px' }}>
                      Target Locations (comma separated)
                    </label>
                    <input
                      type="text"
                      className="input-field"
                      placeholder="e.g. Remote, Bangalore, Hyderabad, Pune"
                      value={formData.target_locations}
                      onChange={(e) => setFormData({ ...formData, target_locations: e.target.value })}
                      style={{ width: '100%', padding: '8px 12px', background: 'var(--bg-input)', border: '1px solid var(--border-default)', borderRadius: '6px', color: '#fff' }}
                    />
                  </div>

                  <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                    <button type="button" className="btn btn-secondary" onClick={() => setActiveTab('switch')}>
                      Cancel
                    </button>
                    <button 
                      type="submit" 
                      className="btn btn-gradient"
                      disabled={isSubmitting}
                      style={{ display: 'flex', alignItems: 'center', gap: '6px' }}
                    >
                      <UserPlus size={15} />
                      <span>{isSubmitting ? 'Creating Candidate...' : 'Create & Switch to User'}</span>
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

        </div>

        {/* Confirmation Modal for Soft Delete */}
        {deleteCandidateTarget && (
          <div 
            style={{
              position: 'fixed',
              top: 0,
              left: 0,
              right: 0,
              bottom: 0,
              background: 'rgba(0, 0, 0, 0.75)',
              display: 'flex',
              alignItems: 'center',
              justifyContent: 'center',
              zIndex: 100001
            }}
            onClick={() => setDeleteCandidateTarget(null)}
          >
            <div 
              style={{
                background: '#1e293b',
                border: '1px solid rgba(239, 68, 68, 0.4)',
                borderRadius: 'var(--radius-md)',
                padding: '24px',
                maxWidth: '440px',
                width: '90%',
                boxShadow: '0 20px 48px rgba(0,0,0,0.8)'
              }}
              onClick={(e) => e.stopPropagation()}
            >
              <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '12px' }}>
                <div style={{ width: '36px', height: '36px', borderRadius: '50%', background: 'rgba(239, 68, 68, 0.2)', display: 'flex', alignItems: 'center', justifyContent: 'center' }}>
                  <AlertCircle size={20} color="#f87171" />
                </div>
                <div>
                  <div style={{ fontWeight: 800, fontSize: '16px', color: '#fff' }}>
                    Archive User Profile?
                  </div>
                  <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                    Soft delete confirmation
                  </div>
                </div>
              </div>

              <p style={{ fontSize: '13px', color: '#cbd5e1', lineHeight: '1.5', margin: '0 0 16px 0' }}>
                Are you sure you want to soft-delete <strong>{deleteCandidateTarget.name}</strong>?
                <br /><br />
                <span style={{ color: '#94a3b8', fontSize: '12px' }}>
                  🛡️ <strong>Zero Data Loss:</strong> All job matches, tailored resumes, and applications are preserved and can be restored at any time.
                </span>
              </p>

              <div style={{ display: 'flex', justifyContent: 'flex-end', gap: '10px' }}>
                <button 
                  type="button" 
                  className="btn btn-secondary btn-small"
                  onClick={() => setDeleteCandidateTarget(null)}
                >
                  Cancel
                </button>
                <button 
                  type="button" 
                  className="btn btn-small"
                  style={{ background: '#ef4444', color: '#fff', border: 'none', fontWeight: 700 }}
                  onClick={confirmSoftDelete}
                >
                  Confirm Soft Delete
                </button>
              </div>
            </div>
          </div>
        )}

      </div>
    </div>,
    document.body
  );
}