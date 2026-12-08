import type { ReactNode } from 'react';

interface AlertBannerProps {
  variant: 'error' | 'success' | 'warning' | 'info';
  title?: string;
  children: ReactNode;
  onDismiss?: () => void;
  action?: ReactNode;
}

export function AlertBanner({
  variant,
  title,
  children,
  onDismiss,
  action,
}: AlertBannerProps) {
  const isAssertive = variant === 'error';

  return (
    <div
      className={`alert alert-${variant}`}
      role={isAssertive ? 'alert' : 'status'}
      aria-live={isAssertive ? 'assertive' : 'polite'}
    >
      <div className="alert-body">
        {title && <strong className="alert-title">{title}</strong>}
        <div>{children}</div>
      </div>
      {(action || onDismiss) && (
        <div className="alert-actions">
          {action}
          {onDismiss && (
            <button
              type="button"
              className="btn btn-ghost btn-sm"
              onClick={onDismiss}
              aria-label="Dismiss message"
            >
              Dismiss
            </button>
          )}
        </div>
      )}
    </div>
  );
}
