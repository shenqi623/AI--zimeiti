import { useEffect, useMemo, useState } from "react";
import { en } from "../i18n/en";
import { ENABLED_PLATFORMS, type Platform } from "../types/models";
import { platformLabel } from "../lib/format";
import { ConfirmDialog } from "./ConfirmDialog";
import { api } from "../api/client";

const steps = ["channel", "content", "review", "confirm"] as const;

export function NewTaskWizard({
  open,
  onClose,
  defaultAccount,
}: {
  open: boolean;
  onClose: () => void;
  defaultAccount: string;
}) {
  const [step, setStep] = useState(0);
  const [platform, setPlatform] = useState<Platform>("douyin");
  const [account, setAccount] = useState(defaultAccount);
  const [contentPath, setContentPath] = useState("");
  const [title, setTitle] = useState("");
  const [scheduledAt, setScheduledAt] = useState("");
  const [token, setToken] = useState<string | null>(null);
  const [errors, setErrors] = useState<string[]>([]);
  const [submitting, setSubmitting] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);

  useEffect(() => {
    if (!open) return;
    setStep(0);
    setPlatform("douyin");
    setAccount(defaultAccount);
    setContentPath("");
    setTitle("");
    setScheduledAt("");
    setToken(null);
    setErrors([]);
    setConfirmOpen(false);
  }, [open, defaultAccount]);

  const primaryLabel = useMemo(() => {
    if (platform === "douyin") return en.detail.schedulePost;
    if (platform.startsWith("wechat")) return en.detail.createDrafts;
    return en.detail.submitArticle;
  }, [platform]);

  if (!open) return null;

  async function runPreview() {
    const result = (await api.previewTask({
      platform,
      account,
      content_path: contentPath,
      title,
      scheduled_at: scheduledAt || null,
    })) as { ok: boolean; token?: string; errors?: string[] };
    setToken(result.token || null);
    setErrors(result.errors || []);
    if (result.ok) setStep(2);
  }

  async function submit() {
    if (!token) return;
    setSubmitting(true);
    try {
      await api.confirmTask({
        token,
        platform,
        account,
        content_path: contentPath,
        title,
        scheduled_at: scheduledAt || null,
      });
      setConfirmOpen(false);
      onClose();
    } catch {
      setErrors([en.errors.generic]);
    } finally {
      setSubmitting(false);
    }
  }

  return (
    <div className="modal-backdrop" role="presentation">
      <div
        className="modal"
        role="dialog"
        aria-modal="true"
        aria-label={en.wizard.title}
        style={{ width: "min(640px, 100%)" }}
      >
        <div className="modal-header">
          <h2>{en.wizard.title}</h2>
          <div className="topbar-meta">
            Step {step + 1} of {steps.length}:{" "}
            {step === 0
              ? en.wizard.channel
              : step === 1
                ? en.wizard.content
                : step === 2
                  ? en.wizard.review
                  : en.wizard.confirm}
          </div>
        </div>
        <div className="modal-body" style={{ display: "grid", gap: 16 }}>
          {step === 0 ? (
            <div className="field">
              <label htmlFor="channel">{en.wizard.channel}</label>
              <select
                id="channel"
                value={platform}
                onChange={(e) => setPlatform(e.target.value as Platform)}
              >
                {ENABLED_PLATFORMS.map((p) => (
                  <option key={p} value={p}>
                    {platformLabel(p)}
                  </option>
                ))}
              </select>
            </div>
          ) : null}

          {step === 1 ? (
            <>
              <div className="field">
                <label htmlFor="account">{en.queue.account}</label>
                <input
                  id="account"
                  value={account}
                  onChange={(e) => {
                    setAccount(e.target.value);
                    setToken(null);
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor="path">Content folder</label>
                <input
                  id="path"
                  value={contentPath}
                  placeholder="Local folder path"
                  onChange={(e) => {
                    setContentPath(e.target.value);
                    setToken(null);
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor="title">Title</label>
                <input
                  id="title"
                  className="manuscript"
                  value={title}
                  onChange={(e) => {
                    setTitle(e.target.value);
                    setToken(null);
                  }}
                />
              </div>
              <div className="field">
                <label htmlFor="when">Scheduled time (optional)</label>
                <input
                  id="when"
                  type="datetime-local"
                  value={scheduledAt}
                  onChange={(e) => {
                    setScheduledAt(e.target.value);
                    setToken(null);
                  }}
                />
              </div>
            </>
          ) : null}

          {step >= 2 ? (
            <dl className="meta-grid">
              <dt>{en.queue.platform}</dt>
              <dd>{platformLabel(platform)}</dd>
              <dt>{en.confirm.account}</dt>
              <dd>{account}</dd>
              <dt>Path</dt>
              <dd className="mono">{contentPath || en.detail.unknown}</dd>
              <dt>{en.confirm.summary}</dt>
              <dd className="manuscript">{title || en.detail.unknown}</dd>
            </dl>
          ) : null}

          {errors.length > 0 ? (
            <div className="state-banner danger" role="alert">
              {errors.join(" · ")}
            </div>
          ) : null}
        </div>
        <div className="modal-footer">
          <button type="button" className="btn btn-ghost" onClick={onClose}>
            {en.confirm.cancel}
          </button>
          {step > 0 ? (
            <button
              type="button"
              className="btn btn-secondary"
              onClick={() => setStep((s) => Math.max(0, s - 1))}
            >
              {en.wizard.back}
            </button>
          ) : null}
          {step < 1 ? (
            <button
              type="button"
              className="btn btn-primary"
              onClick={() => setStep(1)}
            >
              {en.wizard.next}
            </button>
          ) : null}
          {step === 1 ? (
            <button type="button" className="btn btn-primary" onClick={runPreview}>
              {en.wizard.review}
            </button>
          ) : null}
          {step === 2 ? (
            <button
              type="button"
              className="btn btn-primary"
              disabled={!token}
              onClick={() => setConfirmOpen(true)}
            >
              {en.wizard.confirm}
            </button>
          ) : null}
        </div>
      </div>

      <ConfirmDialog
        open={confirmOpen}
        platform={platform}
        account={account}
        summary={title}
        when={scheduledAt}
        primaryLabel={primaryLabel}
        submitting={submitting}
        onCancel={() => setConfirmOpen(false)}
        onConfirm={submit}
      />
    </div>
  );
}
