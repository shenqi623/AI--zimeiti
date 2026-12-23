import { statusLabel, statusTone } from "../lib/format";

export function StatusPill({ status }: { status: string }) {
  const tone = statusTone(status);
  return (
    <span className={`status-pill ${tone}`.trim()} role="status">
      <span aria-hidden="true">●</span>
      {statusLabel(status)}
    </span>
  );
}
