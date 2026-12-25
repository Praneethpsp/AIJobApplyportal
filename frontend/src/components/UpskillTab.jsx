import React, { useState, useEffect } from 'react';
import {
  GraduationCap,
  Flame,
  Clock,
  BookOpen,
  CheckCircle2,
  ChevronRight,
  Layers,
  Sparkles,
  ExternalLink,
  Loader2,
  Calendar,
  Check,
  Award,
  AlertTriangle
} from 'lucide-react';
import { api } from '../api';
import SubNavBar from './SubNavBar';

export default function UpskillTab({ candidate, showToast }) {
  const [heatmapData, setHeatmapData] = useState(null);
  const [isLoading, setIsLoading] = useState(true);
  const [activeSubTab, setActiveSubTab] = useState('heatmap'); // 'heatmap' | 'roadmap' | 'critical'
  const [selectedPriority, setSelectedPriority] = useState('ALL');
  const [roadmap, setRoadmap] = useState(null);
  const [isBuildingRoadmap, setIsBuildingRoadmap] = useState(false);
  const [selectedSkills, setSelectedSkills] = useState([]);

  useEffect(() => {
    loadHeatmap();
  }, []);

  const loadHeatmap = async () => {
    setIsLoading(true);
    try {
      const data = await api.getUpskillHeatmap();
      setHeatmapData(data);
      if (data.heatmap?.length) {
        // Pre-select top 2 critical skills
        const top = data.heatmap.slice(0, 2).map(h => h.skill);
        setSelectedSkills(top);
      }
    } catch (err) {
      console.error('Failed to load upskill heatmap:', err);
      showToast?.('Failed to load market skill gap data', 'error');
    } finally {
      setIsLoading(false);
    }
  };

  const handleBuildRoadmap = async () => {
    setIsBuildingRoadmap(true);
    try {
      const plan = await api.getUpskillRoadmap(selectedSkills);
      setRoadmap(plan);
      setActiveSubTab('roadmap');
      showToast?.('Personalized 4-Week Roadmap generated!', 'success');
    } catch (err) {
      showToast?.('Failed to generate roadmap', 'error');
    } finally {
      setIsBuildingRoadmap(false);
    }
  };

  const toggleSkillSelect = (skillName) => {
    if (selectedSkills.includes(skillName)) {
      setSelectedSkills(selectedSkills.filter(s => s !== skillName));
    } else {
      setSelectedSkills([...selectedSkills, skillName]);
    }
  };

  if (isLoading) {
    return (
      <div style={{ display: 'flex', flexDirection: 'column', alignItems: 'center', justifyContent: 'center', minHeight: '400px', gap: '16px' }}>
        <Loader2 size={40} className="spin" style={{ color: 'var(--accent-primary)' }} />
        <div style={{ color: 'var(--text-muted)', fontSize: '15px', fontWeight: 600 }}>
          Aggregating market skill gap frequencies across target engineering roles in India...
        </div>
      </div>
    );
  }

  const items = heatmapData?.heatmap || [];
  const criticalItems = items.filter(h => h.priority?.toUpperCase() === 'CRITICAL');

  const getFilteredItems = () => {
    if (activeSubTab === 'critical') return criticalItems;
    if (selectedPriority === 'ALL') return items;
    return items.filter(h => h.priority?.toUpperCase() === selectedPriority);
  };

  const currentDisplayItems = getFilteredItems();

  const subNavTabs = [
    {
      id: 'heatmap',
      label: 'Market Skill Gaps',
      description: 'Compare market demand against your verified skills',
      icon: Flame,
      badge: items.length,
    },
    {
      id: 'roadmap',
      label: '4-Week Roadmap',
      description: 'Structured weekly learning plan for your selected skills',
      icon: Calendar,
      badge: roadmap ? 'Ready' : (selectedSkills.length ? `${selectedSkills.length} queued` : undefined),
      badgeVariant: roadmap ? 'success-badge' : '',
    },
    {
      id: 'critical',
      label: 'Critical Gaps',
      description: 'Highest-frequency missing skills across target roles',
      icon: AlertTriangle,
      badge: criticalItems.length,
      badgeVariant: criticalItems.length > 0 ? 'danger-badge' : '',
    },
  ];

  return (
    <div className="animate-fade-in" style={{ display: 'flex', flexDirection: 'column', gap: '20px' }}>

      {/* Sub Navigation Bar */}
      <SubNavBar
        tabs={subNavTabs}
        activeTab={activeSubTab}
        onSelectTab={setActiveSubTab}
      />

      {/* Overview Banner Card */}
      <div className="card-box" style={{ background: 'linear-gradient(135deg, rgba(30, 41, 59, 0.85), rgba(15, 23, 42, 0.95))', padding: '24px' }}>
        <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', flexWrap: 'wrap', gap: '18px' }}>
          <div>
            <div style={{ display: 'flex', alignItems: 'center', gap: '10px', marginBottom: '8px' }}>
              <GraduationCap size={26} color="var(--accent-primary)" />
              <h2 style={{ fontSize: '20px', fontWeight: 800, color: '#fff', margin: 0 }}>Market Skill Gap Studio</h2>
              <span className="brand-badge" style={{ fontSize: '11px', padding: '3px 10px' }}>MARKET INTELLIGENCE</span>
            </div>
            <p style={{ color: 'var(--text-muted)', fontSize: '14px', maxWidth: '720px', lineHeight: 1.65, margin: 0 }}>
              Synthesized from <strong>{heatmapData?.total_jobs_analyzed || 0}</strong> live postings across Bangalore, Hyderabad, Pune, Gurgaon, and Remote India. Gaps are mathematically weighted to prioritize the exact technologies hiring managers demand.
            </p>
          </div>

          <div style={{ display: 'flex', gap: '12px', alignItems: 'center' }}>
            <button 
              className="btn btn-primary"
              disabled={isBuildingRoadmap || selectedSkills.length === 0}
              onClick={handleBuildRoadmap}
              style={{ padding: '10px 20px', fontSize: '13.5px', fontWeight: 700 }}
            >
              {isBuildingRoadmap ? <Loader2 size={16} className="spin" /> : <Sparkles size={16} />}
              <span>Build 4-Week Roadmap ({selectedSkills.length})</span>
            </button>
          </div>
        </div>

        {/* Priority Filter Pills (shown in heatmap view) */}
        {activeSubTab === 'heatmap' && (
          <div style={{ display: 'flex', gap: '10px', marginTop: '18px', paddingTop: '16px', borderTop: '1px solid var(--border-subtle)', flexWrap: 'wrap', alignItems: 'center' }}>
            <span style={{ fontSize: '12px', fontWeight: 800, color: 'var(--text-muted)', textTransform: 'uppercase', letterSpacing: '0.05em' }}>
              Filter By Priority:
            </span>
            {['ALL', 'CRITICAL', 'HIGH', 'MEDIUM'].map(p => (
              <button
                key={p}
                className={`btn btn-small ${selectedPriority === p ? 'btn-primary' : 'btn-outline'}`}
                style={{
                  padding: '5px 14px',
                  fontSize: '12.5px',
                  fontWeight: selectedPriority === p ? 800 : 600,
                  height: '30px'
                }}
                onClick={() => setSelectedPriority(p)}
              >
                {p} {p !== 'ALL' && `(${heatmapData?.priority_breakdown?.[p.charAt(0) + p.slice(1).toLowerCase()] || 0})`}
              </button>
            ))}
          </div>
        )}
      </div>

      {/* Sub-View: Roadmap View */}
      {activeSubTab === 'roadmap' && (
        <div>
          {roadmap ? (
            <div className="card-box" style={{ background: 'var(--bg-card)', border: '1px solid var(--accent-primary)', padding: '24px' }}>
              <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '20px', flexWrap: 'wrap', gap: '14px' }}>
                <div>
                  <h3 style={{ fontSize: '18px', fontWeight: 800, color: '#fff', display: 'flex', alignItems: 'center', gap: '10px', margin: 0 }}>
                    <Sparkles size={20} color="var(--accent-primary)" />
                    <span>Personalized 4-Week Upskilling Roadmap</span>
                  </h3>
                  <p style={{ fontSize: '13.5px', color: 'var(--text-muted)', marginTop: '6px', margin: '6px 0 0' }}>
                    Target Skills: <strong style={{ color: '#fff' }}>{roadmap.target_skills?.join(', ')}</strong> &bull; Total Duration: <strong style={{ color: 'var(--accent-primary)' }}>{roadmap.total_duration}</strong>
                  </p>
                </div>
                <button className="btn btn-secondary btn-small" onClick={() => setRoadmap(null)}>
                  Regenerate / Dismiss
                </button>
              </div>

              <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fit, minmax(260px, 1fr))', gap: '18px' }}>
                {roadmap.roadmap_milestones?.map(m => (
                  <div key={m.week} style={{ background: 'var(--bg-card-subtle)', border: '1px solid var(--border-default)', borderRadius: 'var(--radius-md)', padding: '18px' }}>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center', marginBottom: '12px' }}>
                      <span style={{ fontSize: '13px', fontWeight: 800, color: 'var(--accent-primary)', background: 'rgba(99, 102, 241, 0.15)', padding: '3px 10px', borderRadius: 'var(--radius-full)' }}>
                        Week {m.week}
                      </span>
                      <span style={{ fontSize: '12px', color: 'var(--text-muted)', background: 'rgba(0,0,0,0.25)', padding: '3px 8px', borderRadius: '4px', fontWeight: 600 }}>
                        {m.hours}
                      </span>
                    </div>
                    <div style={{ fontWeight: 700, fontSize: '15px', color: '#fff', marginBottom: '10px' }}>
                      {m.title}
                    </div>
                    <ul style={{ paddingLeft: '18px', margin: '0 0 14px 0', fontSize: '13px', color: '#cbd5e1', lineHeight: 1.6 }}>
                      {m.goals?.map((g, gi) => <li key={gi} style={{ marginBottom: '4px' }}>{g}</li>)}
                    </ul>
                    <div style={{ fontSize: '12.5px', color: 'var(--success)', borderTop: '1px dashed var(--border-subtle)', paddingTop: '10px', lineHeight: 1.5 }}>
                      <strong>Milestone Deliverable:</strong> {m.deliverable}
                    </div>
                  </div>
                ))}
              </div>
            </div>
          ) : (
            <div className="card-box" style={{ textAlign: 'center', padding: '50px 24px' }}>
              <Sparkles size={36} color="var(--accent-primary)" style={{ margin: '0 auto 14px' }} />
              <div style={{ fontSize: '18px', fontWeight: 800, color: '#fff', marginBottom: '8px' }}>
                No Active 4-Week Roadmap Generated Yet
              </div>
              <p style={{ fontSize: '14px', color: 'var(--text-muted)', maxWidth: '540px', margin: '0 auto 20px', lineHeight: 1.6 }}>
                Select up to 3 high-priority skills from the Market Skill Gaps tab below, then click "Build 4-Week Roadmap" to synthesize an actionable week-by-week study plan.
              </p>
              <button
                className="btn btn-primary"
                onClick={handleBuildRoadmap}
                disabled={isBuildingRoadmap || selectedSkills.length === 0}
                style={{ padding: '10px 24px', fontSize: '14px', fontWeight: 700 }}
              >
                {isBuildingRoadmap ? <Loader2 size={16} className="spin" /> : <Sparkles size={16} />}
                <span>Generate Roadmap from Top Skills ({selectedSkills.length})</span>
              </button>
            </div>
          )}
        </div>
      )}

      {/* Heatmap & Critical Sub-Views */}
      {(activeSubTab === 'heatmap' || activeSubTab === 'critical') && (
        <div style={{ display: 'flex', flexDirection: 'column', gap: '16px' }}>
          
          <div style={{ fontSize: '13.5px', color: 'var(--text-muted)', paddingLeft: '4px' }}>
            Showing <strong style={{ color: '#fff' }}>{currentDisplayItems.length}</strong> market skill gaps ({selectedSkills.length} selected for roadmap)
          </div>

          <div style={{ display: 'grid', gridTemplateColumns: 'repeat(auto-fill, minmax(380px, 1fr))', gap: '18px' }}>
            {currentDisplayItems.map((item, idx) => {
              const isSelected = selectedSkills.includes(item.skill);
              const isCrit = item.priority === 'Critical';
              const isHigh = item.priority === 'High';
              const priorityColor = isCrit ? 'var(--danger)' : (isHigh ? 'var(--warning)' : 'var(--accent-primary)');
              
              return (
                <div 
                  key={idx} 
                  className="card-box"
                  style={{
                    display: 'flex',
                    flexDirection: 'column',
                    justifyContent: 'space-between',
                    border: isSelected ? '1px solid var(--accent-primary)' : '1px solid var(--border-default)',
                    background: isSelected ? 'rgba(99, 102, 241, 0.06)' : 'var(--bg-card)',
                    padding: '20px 22px',
                    position: 'relative'
                  }}
                >
                  <div>
                    <div style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'flex-start', marginBottom: '12px' }}>
                      <div>
                        <h3 style={{ fontSize: '17px', fontWeight: 800, color: '#fff', margin: 0 }}>{item.skill}</h3>
                        <span style={{ fontSize: '12px', color: 'var(--text-muted)', display: 'block', marginTop: '2px' }}>{item.category}</span>
                      </div>
                      <div style={{ display: 'flex', alignItems: 'center', gap: '8px' }}>
                        <span 
                          style={{ 
                            fontSize: '11px', 
                            fontWeight: 800, 
                            color: priorityColor, 
                            background: `rgba(${isCrit ? '239, 68, 68' : (isHigh ? '245, 158, 11' : '59, 130, 246')}, 0.15)`,
                            padding: '3px 10px',
                            borderRadius: '9999px',
                            textTransform: 'uppercase'
                          }}
                        >
                          {item.priority}
                        </span>
                        <label style={{ display: 'inline-flex', alignItems: 'center', cursor: 'pointer', margin: 0 }}>
                          <input 
                            type="checkbox" 
                            checked={isSelected}
                            onChange={() => toggleSkillSelect(item.skill)}
                            style={{ width: '16px', height: '16px', cursor: 'pointer', accentColor: 'var(--accent-primary)' }}
                            title="Select for Roadmap"
                          />
                        </label>
                      </div>
                    </div>

                    {/* Market Frequency & Hours */}
                    <div style={{ display: 'flex', gap: '16px', fontSize: '13px', color: 'var(--text-muted)', marginBottom: '12px' }}>
                      <span style={{ display: 'flex', alignItems: 'center', gap: '5px', color: '#fbbf24', fontWeight: 600 }}>
                        <Flame size={15} color="var(--warning)" />
                        {item.frequency} job postings
                      </span>
                      <span style={{ display: 'flex', alignItems: 'center', gap: '5px', color: '#cbd5e1' }}>
                        <Clock size={15} color="var(--accent-primary)" />
                        {item.estimated_hours}
                      </span>
                    </div>

                    {/* Study Direction */}
                    <div style={{ background: 'var(--bg-card-subtle)', borderRadius: 'var(--radius-sm)', padding: '12px 14px', fontSize: '13.5px', color: '#e2e8f0', lineHeight: 1.6, marginBottom: '14px', border: '1px solid var(--border-default)' }}>
                      {item.study_direction}
                    </div>
                  </div>

                  {/* Learning Resources */}
                  {item.resources?.length > 0 && (
                    <div>
                      <div style={{ fontSize: '12px', fontWeight: 700, color: 'var(--text-dim)', marginBottom: '8px', textTransform: 'uppercase', letterSpacing: '0.04em' }}>
                        Curated Study Resources:
                      </div>
                      <div style={{ display: 'flex', flexDirection: 'column', gap: '6px' }}>
                        {item.resources.map((res, ri) => (
                          <a 
                            key={ri}
                            href={res.url}
                            target="_blank"
                            rel="noopener noreferrer"
                            style={{
                              display: 'flex',
                              alignItems: 'center',
                              justifyContent: 'space-between',
                              fontSize: '12.5px',
                              color: 'var(--accent-primary)',
                              textDecoration: 'none',
                              background: 'rgba(255,255,255,0.03)',
                              padding: '6px 10px',
                              borderRadius: '4px',
                              border: '1px solid var(--border-subtle)',
                              transition: 'all 0.15s ease'
                            }}
                          >
                            <span style={{ fontWeight: 600 }}>{res.title}</span>
                            <ExternalLink size={13} />
                          </a>
                        ))}
                      </div>
                    </div>
                  )}
                </div>
              );
            })}
          </div>
        </div>
      )}

    </div>
  );
}
