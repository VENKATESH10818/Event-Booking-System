interface StatusBadgeProps {
  status: string;
}

const LABELS: Record<string, string> = {
  pending: 'Pending Hold',
  confirmed: 'Confirmed',
  cancelled: 'Cancelled',
  expired: 'Expired',
  active: 'Active',
  inactive: 'Inactive',
  customer: 'Customer',
  organizer: 'Organizer',
};

export function StatusBadge({ status }: StatusBadgeProps) {
  const normalized = status.toLowerCase();
  return (
    <span className={`badge badge-${normalized}`}>
      {LABELS[normalized] ?? status}
    </span>
  );
}
