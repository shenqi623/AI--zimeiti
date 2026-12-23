export function EmptyState({
  title,
  actionLabel,
  onAction,
}: {
  title: string;
  actionLabel?: string;
  onAction?: () => void;
}) {
  return (
    <div className="empty-state" role="status">
      <div>{title}</div>
      {actionLabel && onAction ? (
        <div style={{ marginTop: 12 }}>
          <button type="button" className="btn btn-secondary" onClick={onAction}>
            {actionLabel}
          </button>
        </div>
      ) : null}
    </div>
  );
}
