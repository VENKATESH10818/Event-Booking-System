import { useEffect, useRef, useState } from 'react';
import { formatCountdown } from '../utils/format';

interface HoldCountdownProps {
  expiresAt: string;
  onExpire?: () => void;
}

export function HoldCountdown({ expiresAt, onExpire }: HoldCountdownProps) {
  const [remainingMs, setRemainingMs] = useState<number>(() =>
    Math.max(0, Date.parse(expiresAt) - Date.now()),
  );
  const expiredFiredRef = useRef(false);

  useEffect(() => {
    expiredFiredRef.current = false;
    const update = () => {
      const next = Math.max(0, Date.parse(expiresAt) - Date.now());
      setRemainingMs(next);
      if (next <= 0 && !expiredFiredRef.current) {
        expiredFiredRef.current = true;
        onExpire?.();
      }
    };

    update();
    const id = window.setInterval(update, 1000);
    return () => window.clearInterval(id);
  }, [expiresAt, onExpire]);

  const isExpired = remainingMs <= 0;
  const isUrgent = !isExpired && remainingMs <= 60_000;

  return (
    <span
      className={`countdown ${isExpired ? 'countdown-expired' : isUrgent ? 'countdown-urgent' : ''}`}
      aria-label={isExpired ? 'Hold expired' : `Time remaining ${formatCountdown(remainingMs)}`}
    >
      {isExpired ? 'Expired (00:00)' : formatCountdown(remainingMs)}
    </span>
  );
}
