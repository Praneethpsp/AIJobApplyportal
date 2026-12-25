import React, { useState, useEffect } from 'react';
import { createPortal } from 'react-dom';
import { 
  X, 
  Sparkles, 
  CheckCircle2, 
  HelpCircle, 
  MessageSquare, 
  Download, 
  Award, 
  Send,
  Loader2,
  AlertCircle
} from 'lucide-react';
import { api } from '../api';

export default function InterviewPrepModal({ isOpen, onClose, job, candidate, showToast }) {
  const [stage, setStage] = useState('technical');
  const [prepData, setPrepData] = useState(null);
  const [isLoading, setIsLoading] = useState(false);

  // Mock Interview practice
  const [practiceQuestion, setPracticeQuestion] = useState('Tell me about a complex technical problem you solved.');
  const [practiceAnswer, setPracticeAnswer] = useState('');
  const [evaluation, setEvaluation] = useState(null);
  const [isEvaluating, setIsEvaluating] = useState(false);

  useEffect(() => {
    if (isOpen) {
      const origOverflow = document.body.style.overflow;
      document.body.style.overflow = 'hidden';
      const handleKeyDown = (e) => {
        if (e.key === 'Escape') onClose();
      };
      window.addEventListener('keydown', handleKeyDown);

      if (job) {
        loadPrep();
      }

      return () => {
        document.body.style.overflow = origOverflow;
        window.removeEventListener('keydown', handleKeyDown);
      };
    }
  }, [isOpen, job, stage]);

  const loadPrep = async () => {
    if (!job) return;
    const targetJobId = job.job_id ?? job.id;
    if (!targetJobId) return;
    setIsLoading(true);
    try {
      const data = await api.getInterviewPrep(targetJobId, stage);
      setPrepData(data);
      if (data.star_answers && data.star_answers.length > 0) {
        setPracticeQuestion(data.star_answers[0].question);
      }
    } catch (err) {
      console.error('Failed to load interview prep:', err);
      showToast?.('Failed to generate interview prep pack', 'error');
    } finally {
      setIsLoading(false);
    }
  };

  const handleEvaluateAnswer = async () => {
    if (!practiceAnswer.trim()) {
      showToast?.('Please write an answer to evaluate', 'error');
      return;
    }
    setIsEvaluating(true);
    try {
      const res = await api.evaluateMockAnswer(practiceQuestion, practiceAnswer);
      setEvaluation(res);
      showToast?.(`Evaluated: ${res.verdict} (${res.score}/100)`, 'success');
    } catch (err) {
      showToast?.('Failed to evaluate mock answer', 'error');
    } finally {
      setIsEvaluating(false);
    }
  };

  const downloadMarkdown = () => {
    if (!prepData?.markdown_pack) return;
    const blob = new Blob([prepData.markdown_pack], { type: 'text/markdown' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `Interview_Prep_${(job.company || 'Company').replace(/\s+/g, '_')}_${stage}.md`;
    a.click();
    URL.revokeObjectURL(url);
    showToast?.('Interview prep pack downloaded', 'success');
  };

  if (!isOpen || !job) return null;

  const stages = [
    { id: 'phone_screen', label: '1. Phone Screen' },
    { id: 'technical', label: '2. Technical Architecture' },
    { id: 'system_design', label: '3. System Design' },
    { id: 'behavioral', label: '4. Behavioral & STAR' },
    { id: 'final', label: '5. Final Round' },
  ];

  return createPortal(
    <div className="modal-backdrop" onClick={onClose} style={{ zIndex: 99999 }}>
      <div className="modal-content" style={{ maxWidth: '1060px', width: '96%', maxHeight: '90vh' }} onClick={e => e.stopPropagation()}>
        
        {/* Header */}
        <div className="modal-header">
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
              <span style={{ fontSize: '1.25rem' }}>🎙️</span>
              <h2 className="modal-title">Interview Prep Studio: {job.title}</h2>
            </div>
            <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginTop: '2px' }}>
              {job.company} &bull; {job.location || 'India'}
            </div>
          </div>
          <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
            <button className="btn btn-secondary btn-sm" onClick={downloadMarkdown} title="Download Markdown Pack">
              <Download size={14} />
              <span>Export .md</span>
            </button>
            <button className="modal-close" onClick={onClose} title="Close (Esc)"><X size={18} color="#f8fafc" /></button>
          </div>
        </div>

        {/* Stage Tabs */}
        <div style={{ display: 'flex', gap: '6px', padding: '12px 24px', background: 'var(--surface-sunken)', borderBottom: '1px solid var(--border)' }}>
          {stages.map(st => (
            <button
              key={st.id}
              className={`pill-btn ${stage === st.id ? 'active' : ''}`}
              style={{
                background: stage === st.id ? 'var(--primary)' : 'var(--surface)',
                color: stage === st.id ? '#fff' : 'var(--text-muted)',
                padding: '6px 12px',
                borderRadius: '6px',
                fontSize: '12px',
                fontWeight: 600,
                border: '1px solid var(--border)',
                cursor: 'pointer'
              }}
              onClick={() => setStage(st.id)}
            >
              {st.label}
            </button>
          ))}
        </div>

        {/* Modal Body */}
        <div className="modal-body" style={{ overflowY: 'auto', padding: '20px 24px' }}>
          {isLoading ? (
            <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', minHeight: '260px', gap: '12px' }}>
              <Loader2 size={32} className="spin" style={{ color: 'var(--primary)' }} />
              <div style={{ color: 'var(--text-muted)', fontSize: '13px' }}>Synthesizing stage strategy & verified STAR answers...</div>
            </div>
          ) : prepData ? (
            <div style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>
              
              {/* Strategy Banner */}
              <div style={{ background: 'rgba(56, 189, 248, 0.08)', border: '1px solid rgba(56, 189, 248, 0.25)', borderRadius: '8px', padding: '14px 16px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', color: 'var(--primary)', fontWeight: 600, fontSize: '13px', marginBottom: '4px' }}>
                  <Sparkles size={16} />
                  <span>Strategic Objective for {prepData.stage_display}</span>
                </div>
                <div style={{ fontSize: '13px', lineHeight: 1.6, color: 'var(--text)' }}>
                  {prepData.strategy}
                </div>
              </div>

              {/* Gap Bridges */}
              {prepData.gap_bridges?.length > 0 && (
                <div>
                  <h3 style={{ fontSize: '14px', fontWeight: 600, marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <AlertCircle size={15} style={{ color: 'var(--warning)' }} />
                    <span>Honest Skill Gap Bridges (Defensible Responses)</span>
                  </h3>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '8px' }}>
                    {prepData.gap_bridges.map((b, i) => (
                      <div key={i} style={{ background: 'var(--surface-sunken)', border: '1px solid var(--border)', borderRadius: '6px', padding: '10px 14px' }}>
                        <div style={{ fontWeight: 600, fontSize: '12px', color: 'var(--warning)', marginBottom: '4px' }}>
                          Requirement: {b.skill}
                        </div>
                        <div style={{ fontSize: '12px', color: 'var(--text-muted)', fontStyle: 'italic', lineHeight: 1.5 }}>
                          "{b.bridge_answer}"
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* STAR Stories */}
              {prepData.star_answers?.length > 0 && (
                <div>
                  <h3 style={{ fontSize: '14px', fontWeight: 600, marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <Award size={15} style={{ color: 'var(--success)' }} />
                    <span>Grounded STAR Stories (Grounded in Verified Resume Experience)</span>
                  </h3>
                  <div style={{ display: 'flex', flexDirection: 'column', gap: '10px' }}>
                    {prepData.star_answers.map((star, idx) => (
                      <div key={idx} style={{ background: 'var(--surface-sunken)', border: '1px solid var(--border)', borderRadius: '8px', padding: '14px' }}>
                        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '8px' }}>
                          <span style={{ fontWeight: 600, fontSize: '13px', color: '#fff' }}>{star.category}</span>
                          <button 
                            className="btn btn-secondary btn-sm" 
                            style={{ fontSize: '11px', padding: '2px 8px' }}
                            onClick={() => {
                              setPracticeQuestion(star.question);
                              setPracticeAnswer('');
                              setEvaluation(null);
                            }}
                          >
                            Practice This
                          </button>
                        </div>
                        <div style={{ fontSize: '12px', color: 'var(--primary)', fontStyle: 'italic', marginBottom: '8px' }}>
                          "{star.question}"
                        </div>
                        <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(180px, 1fr))', gap: '10px', fontSize: '12px' }}>
                          <div><strong style={{ color: 'var(--text-muted)' }}>Situation:</strong> {star.situation}</div>
                          <div><strong style={{ color: 'var(--text-muted)' }}>Task:</strong> {star.task}</div>
                          <div><strong style={{ color: 'var(--text-muted)' }}>Action:</strong> {star.action}</div>
                          <div><strong style={{ color: 'var(--text-muted)' }}>Result:</strong> {star.result}</div>
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              )}

              {/* Reverse Questions */}
              {prepData.reverse_questions?.length > 0 && (
                <div>
                  <h3 style={{ fontSize: '14px', fontWeight: 600, marginBottom: '10px', display: 'flex', alignItems: 'center', gap: '6px' }}>
                    <HelpCircle size={15} style={{ color: 'var(--primary)' }} />
                    <span>Reverse Questions to Ask Hiring Managers</span>
                  </h3>
                  <ul style={{ listStyle: 'none', padding: 0, margin: 0, display: 'flex', flexDirection: 'column', gap: '6px' }}>
                    {prepData.reverse_questions.map((q, idx) => (
                      <li key={idx} style={{ background: 'var(--surface-sunken)', padding: '8px 12px', borderRadius: '6px', fontSize: '12px', border: '1px solid var(--border)' }}>
                        &bull; {q}
                      </li>
                    ))}
                  </ul>
                </div>
              )}

              {/* Interactive Mock Interview Practice */}
              <div style={{ background: 'var(--surface)', border: '1px solid var(--primary)', borderRadius: '8px', padding: '16px' }}>
                <div style={{ display: 'flex', alignItems: 'center', gap: '8px', marginBottom: '8px', color: 'var(--primary)', fontWeight: 600 }}>
                  <MessageSquare size={16} />
                  <span>Mock Interview Answer Coach</span>
                </div>
                <div style={{ fontSize: '12px', color: 'var(--text-muted)', marginBottom: '8px' }}>
                  Question: <strong>{practiceQuestion}</strong>
                </div>
                <textarea
                  className="form-textarea"
                  style={{ width: '100%', minHeight: '80px', fontSize: '13px', marginBottom: '8px' }}
                  placeholder="Draft your verbal answer here. Aim for Situation -> Task -> Action -> Result in 90-120 seconds..."
                  value={practiceAnswer}
                  onChange={e => setPracticeAnswer(e.target.value)}
                />
                <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}>
                  <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>
                    Word Count: {practiceAnswer.trim().split(/\s+/).filter(Boolean).length}
                  </span>
                  <button 
                    className="btn btn-primary btn-sm"
                    disabled={isEvaluating || !practiceAnswer.trim()}
                    onClick={handleEvaluateAnswer}
                  >
                    {isEvaluating ? <Loader2 size={14} className="spin" /> : <Send size={14} />}
                    <span>Evaluate Answer</span>
                  </button>
                </div>

                {evaluation && (
                  <div style={{ marginTop: '14px', background: 'var(--surface-sunken)', borderRadius: '6px', padding: '12px', border: '1px solid var(--border)' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '6px' }}>
                      <span style={{ fontWeight: 600, fontSize: '13px', color: evaluation.score >= 75 ? 'var(--success)' : 'var(--warning)' }}>
                        Verdict: {evaluation.verdict} ({evaluation.score}/100)
                      </span>
                      <span style={{ fontSize: '11px', color: 'var(--text-muted)' }}>{evaluation.coaching_tip}</span>
                    </div>
                    {evaluation.strengths?.length > 0 && (
                      <div style={{ fontSize: '12px', color: 'var(--success)', marginBottom: '4px' }}>
                        &bull; {evaluation.strengths.join(' ')}
                      </div>
                    )}
                    {evaluation.critique?.length > 0 && (
                      <div style={{ fontSize: '12px', color: 'var(--warning)' }}>
                        &bull; {evaluation.critique.join(' ')}
                      </div>
                    )}
                  </div>
                )}
              </div>

            </div>
          ) : null}
        </div>
      </div>
    </div>,
    document.body
  );
}
