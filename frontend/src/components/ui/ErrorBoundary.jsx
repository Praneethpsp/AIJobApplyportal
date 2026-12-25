import React from 'react';
import { AlertTriangle, RotateCcw } from 'lucide-react';

export default class ErrorBoundary extends React.Component {
  constructor(props) {
    super(props);
    this.state = { hasError: false, errorMessage: '' };
  }

  static getDerivedStateFromError(error) {
    return {
      hasError: true,
      errorMessage: error?.message || 'An unexpected rendering error occurred.',
    };
  }

  componentDidCatch(error, info) {
    console.error('UI ErrorBoundary caught an error:', error, info);
  }

  handleReset = () => {
    this.setState({ hasError: false, errorMessage: '' });
    if (this.props.onReset) {
      this.props.onReset();
    }
  };

  render() {
    if (this.state.hasError) {
      return (
        <div className="empty-state-card" role="alert" style={{ margin: '48px auto', maxWidth: '520px' }}>
          <div className="empty-state-icon" style={{ background: 'var(--danger-bg)', color: 'var(--danger)' }}>
            <AlertTriangle size={22} />
          </div>
          <h2 className="empty-state-title">Something went wrong in this view</h2>
          <p className="empty-state-desc">
            {this.state.errorMessage}
          </p>
          <div className="empty-state-actions">
            <button type="button" className="btn btn-primary" onClick={this.handleReset}>
              <RotateCcw size={14} />
              <span>Recover View</span>
            </button>
            <button type="button" className="btn btn-secondary" onClick={() => window.location.reload()}>
              Reload App
            </button>
          </div>
        </div>
      );
    }

    return this.props.children;
  }
}
