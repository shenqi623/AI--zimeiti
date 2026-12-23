import { useEffect, useId, useRef } from "react";
import { en } from "../i18n/en";
import { formatDateTime, platformLabel } from "../lib/format";

export function ConfirmDialog({
  open,
  platform,
  account,
  summary,
  when,
  primaryLabel,
  submitting,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  platform: string;
  account: string;
  summary: string;
  when?: string | null;
  primaryLabel: string;
  submitting?: boolean;
  onCancel: () => void;
  onConfirm: () => void;
}) {
  const titleId = useId();
  const confirmRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    if (!open) return;
    confirmRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onCancel();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [open, onCancel]);

  if (!open) return null;

  return (
    <div className="modal-backdrop" role="presentation" onMouseDown={onCancel}>
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-labelledby={titleId}
        onMouseDown={(e) => e.stopPropagation()}
      >
        <div className="modal-header">
          <h2 id={titleId}>{en.confirm.title}</h2>
        </div>
        <div className="modal-body">
          <dl className="meta-grid">
            <dt>{en.queue.platform}</dt>
            <dd>{platformLabel(platform)}</dd>
            <dt>{en.confirm.account}</dt>
            <dd>{account}</dd>
            <dt>{en.confirm.summary}</dt>
            <dd className="manuscript">{summary}</dd>
            <dt>{en.confirm.when}</dt>
            <dd className="mono">{formatDateTime(when)}</dd>
          </dl>
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-secondary" onClick={onCancel}>
            {en.confirm.cancel}
          </button>
          <button
            ref={confirmRef}
            type="button"
            className="btn btn-primary"
            disabled={submitting}
            onClick={onConfirm}
          >
            {submitting ? en.confirm.submitting : primaryLabel}
          </button>
        </div>
      </div>
    </div>
  );
}
