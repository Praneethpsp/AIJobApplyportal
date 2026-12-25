import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { X, UploadCloud, FileText, User, UserPlus } from 'lucide-react';

export default function ResumeUploadModal({
  isOpen,
  onClose,
  onUpload,
  isUploading,
  candidate
}) {
  const [dragOver, setDragOver] = useState(false);
  const [selectedFile, setSelectedFile] = useState(null);
  const [isNewUser, setIsNewUser] = useState(false);

  useEffect(() => {
    if (!isOpen) return undefined;
    const handleKey = (e) => {
      if (e.key === 'Escape') onClose?.();
    };
    window.addEventListener('keydown', handleKey);
    return () => window.removeEventListener('keydown', handleKey);
  }, [isOpen, onClose]);

  if (!isOpen) return null;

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
    await onUpload(selectedFile, isNewUser);
    setSelectedFile(null);
    onClose();
  };

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div className="modal-content-card" onClick={(e) => e.stopPropagation()} style={{ maxWidth: '520px' }}>
        
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '16px' }}>
          <div style={{ display: 'flex', alignItems: 'center', gap: '10px' }}>
            <div className="brand-logo-icon" style={{ width: '32px', height: '32px', fontSize: '15px' }}>
              📄
            </div>
            <div>
              <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff' }}>
                Upload Candidate Resume
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-muted)' }}>
                Extract verified skills, experience, and establish matching profile
              </div>
            </div>
          </div>
          <button className="modal-close" onClick={onClose} title="Close modal (Esc)">
            <X size={18} color="#f8fafc" />
          </button>
        </div>

        {/* Upload Mode Selector */}
        {candidate && candidate.name && (
          <div style={{ display: 'flex', gap: '8px', marginBottom: '14px', background: 'rgba(15, 23, 42, 0.6)', padding: '4px', borderRadius: 'var(--radius-md)' }}>
            <button
              type="button"
              className={`btn btn-small ${!isNewUser ? 'btn-primary' : 'btn-secondary'}`}
              style={{ flex: 1, justifyContent: 'center', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12px' }}
              onClick={() => setIsNewUser(false)}
            >
              <User size={13} />
              <span>Update for {candidate.name.split(' ')[0]}</span>
            </button>
            <button
              type="button"
              className={`btn btn-small ${isNewUser ? 'btn-primary' : 'btn-secondary'}`}
              style={{ flex: 1, justifyContent: 'center', display: 'flex', alignItems: 'center', gap: '6px', fontSize: '12px' }}
              onClick={() => setIsNewUser(true)}
            >
              <UserPlus size={13} />
              <span>+ Add as New User</span>
            </button>
          </div>
        )}

        {/* Drag and Drop Box */}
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
          onClick={() => document.getElementById('resumeFileInput')?.click()}
        >
          <input
            id="resumeFileInput"
            type="file"
            accept=".pdf,.docx,.txt,.md"
            style={{ display: 'none' }}
            onChange={handleFileChange}
          />

          <UploadCloud size={40} color="var(--accent-primary)" style={{ margin: '0 auto 12px' }} />
          
          {selectedFile ? (
            <div>
              <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px', display: 'flex', alignItems: 'center', justifyContent: 'center', gap: '6px' }}>
                <FileText size={16} color="var(--success)" />
                <span>{selectedFile.name}</span>
              </div>
              <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '4px' }}>
                {(selectedFile.size / 1024).toFixed(1)} KB · Ready to parse {isNewUser ? 'as new user' : `for ${candidate?.name || 'active candidate'}`}
              </div>
            </div>
          ) : (
            <div>
              <div style={{ fontWeight: 700, color: '#fff', fontSize: '15px' }}>
                Drag and drop your resume file here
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
          <button type="button" className="btn btn-secondary" onClick={onClose}>
            Cancel
          </button>
          <button 
            type="button" 
            className="btn btn-gradient"
            disabled={!selectedFile || isUploading}
            onClick={handleUploadSubmit}
          >
            {isUploading ? 'Parsing & Establishing Profile...' : (isNewUser ? 'Create New User & Parse' : 'Upload & Update Profile')}
          </button>
        </div>

      </div>
    </div>,
    document.body
  );
}
