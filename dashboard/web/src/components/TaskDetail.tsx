import { useEffect, useRef } from "react";
import { en } from "../i18n/en";
import { formatDateTime, platformLabel } from "../lib/format";
import type { Task } from "../types/models";
import { StatusPill } from "./StatusPill";

export function TaskDetail({
  task,
  onClose,
  onAction,
}: {
  task: Task;
  onClose: () => void;
  onAction: (action: string) => void;
}) {
  const closeRef = useRef<HTMLButtonElement>(null);

  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [task.id, onClose]);

  const primary =
    task.allowedActions.find((a) =>
      ["retry", "confirm_publication", "retry_image_draft", "verify", "review_manually"].includes(
        a,
      ),
    ) || task.allowedActions[0];

  const primaryLabel =
    primary === "retry"
      ? en.detail.retry
      : primary === "confirm_publication"
        ? en.detail.confirmPublication
        : primary === "retry_image_draft"
          ? en.detail.retryImageDraft
          : primary === "verify"
            ? en.detail.checkStatus
            : primary === "review_manually"
              ? en.detail.reviewManually
              : en.detail.review;

  return (
    <aside className="detail-panel" aria-label="Task detail">
      <div className="detail-header">
        <div>
          <h2 className="manuscript">{task.title}</h2>
          <div className="topbar-meta" style={{ marginTop: 8 }}>
            {platformLabel(task.platform)} · {task.account || en.detail.unknown}
          </div>
          <div style={{ marginTop: 10 }}>
            <StatusPill status={task.status} />
          </div>
        </div>
        <button
          ref={closeRef}
          type="button"
          className="btn btn-ghost"
          aria-label={en.detail.close}
          onClick={onClose}
        >
          {en.detail.close}
        </button>
      </div>

      <div className="detail-body">
        <section>
          <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>{en.detail.preview}</h3>
          <dl className="meta-grid">
            <dt>Item</dt>
            <dd className="mono">{task.item || en.detail.unknown}</dd>
            <dt>Scheduled</dt>
            <dd className="mono">{formatDateTime(task.scheduledAt)}</dd>
            <dt>Updated</dt>
            <dd className="mono">{formatDateTime(task.updatedAt)}</dd>
            <dt>Body</dt>
            <dd className="manuscript">
              {String(task.details?.bodyPreview || task.details?.body || "—")}
            </dd>
          </dl>
        </section>

        {task.wechatDrafts ? (
          <section>
            <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>WeChat drafts</h3>
            <dl className="meta-grid">
              <dt>Article draft</dt>
              <dd className="mono">
                {task.wechatDrafts.article?.ok
                  ? task.wechatDrafts.article.mediaId || "OK"
                  : task.wechatDrafts.article
                    ? "Failed"
                    : en.detail.unknown}
              </dd>
              <dt>Image draft</dt>
              <dd className="mono">
                {task.wechatDrafts.image?.ok
                  ? task.wechatDrafts.image.mediaId || "OK"
                  : task.wechatDrafts.image
                    ? "Failed"
                    : en.detail.unknown}
              </dd>
            </dl>
          </section>
        ) : null}

        {task.publication ? (
          <section>
            <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>Publication</h3>
            <dl className="meta-grid">
              <dt>Confirmed</dt>
              <dd className="mono">{formatDateTime(task.publication.confirmedAt)}</dd>
              <dt>Wait until</dt>
              <dd className="mono">{formatDateTime(task.publication.waitUntil)}</dd>
              <dt>Remaining</dt>
              <dd className="mono">
                {task.publication.remainingHours != null
                  ? `${task.publication.remainingHours}h`
                  : en.detail.unknown}
              </dd>
            </dl>
          </section>
        ) : null}

        {task.commentPlan ? (
          <section>
            <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>{en.detail.commentPlan}</h3>
            <dl className="meta-grid">
              <dt>Status</dt>
              <dd>{task.commentPlan.status || en.detail.unknown}</dd>
              <dt>Due</dt>
              <dd className="mono">{formatDateTime(task.commentPlan.dueAt)}</dd>
              <dt>Registered</dt>
              <dd>{task.commentPlan.registered ? "Yes" : "No"}</dd>
              <dt>Last error</dt>
              <dd>{task.commentPlan.lastError || "—"}</dd>
            </dl>
          </section>
        ) : null}

        <section>
          <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>{en.detail.timeline}</h3>
          <div className="event-list">
            {(task.events || []).length === 0 ? (
              <div className="empty-state">No events yet.</div>
            ) : (
              (task.events || []).map((ev) => (
                <div key={ev.id} className="event-item">
                  <div className="mono" style={{ fontSize: 13 }}>
                    {formatDateTime(ev.changedAt)}
                  </div>
                  <div>{ev.label || statusLabelSafe(ev.status)}</div>
                </div>
              ))
            )}
          </div>
        </section>

        <section>
          <h3 style={{ margin: "0 0 8px", fontSize: 14 }}>{en.detail.evidence}</h3>
          <div className="evidence-list">
            {(task.evidence || []).length === 0 ? (
              <div className="empty-state">No evidence attached.</div>
            ) : (
              (task.evidence || []).map((ev, i) => (
                <div key={`${ev.kind}-${i}`} className="evidence-item">
                  <div>{ev.label}</div>
                  <div className="topbar-meta mono">{ev.path || ev.note || ""}</div>
                </div>
              ))
            )}
          </div>
        </section>
      </div>

      <div className="detail-footer">
        {task.allowedActions.includes("check_status") ||
        task.allowedActions.includes("verify") ? (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => onAction("verify")}
          >
            {en.detail.checkStatus}
          </button>
        ) : null}
        {task.allowedActions.includes("review_manually") ? (
          <button
            type="button"
            className="btn btn-secondary"
            onClick={() => onAction("review_manually")}
          >
            {en.detail.reviewManually}
          </button>
        ) : null}
        {primary ? (
          <button
            type="button"
            className="btn btn-primary"
            style={{ marginLeft: "auto" }}
            onClick={() => onAction(primary)}
          >
            {primaryLabel}
          </button>
        ) : null}
      </div>
    </aside>
  );
}

function statusLabelSafe(status: string) {
  return (en.status as Record<string, string>)[status] || status;
}
