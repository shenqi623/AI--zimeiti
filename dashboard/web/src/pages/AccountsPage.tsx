import { useEffect, useState } from "react";
import { api } from "../api/client";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import type { AccountInfo } from "../types/models";
import { formatDateTime, platformLabel } from "../lib/format";

export function AccountsPage() {
  const [accounts, setAccounts] = useState<AccountInfo[]>([]);
  const [busy, setBusy] = useState<string | null>(null);

  async function load() {
    setAccounts(await api.accounts());
  }

  useEffect(() => {
    void load();
  }, []);

  return (
    <AppShell title={en.accounts.title}>
      {accounts.map((acc) => {
        const key = `${acc.platform}:${acc.account}`;
        return (
          <div key={key} className="account-row">
            <div>
              <div style={{ fontWeight: 600 }}>{acc.displayName}</div>
              <div className="topbar-meta">{platformLabel(acc.platform)}</div>
            </div>
            <div>
              <span className="status-pill">
                {(en.connection as Record<string, string>)[acc.connection]}
              </span>
            </div>
            <div className="topbar-meta mono">
              {en.accounts.lastChecked}: {formatDateTime(acc.lastCheckedAt)}
              {acc.note ? (
                <div style={{ marginTop: 4 }}>{acc.note}</div>
              ) : acc.connection === "unknown" ? (
                <div style={{ marginTop: 4 }}>{en.accounts.unknownHint}</div>
              ) : null}
            </div>
            <button
              type="button"
              className="btn btn-secondary"
              disabled={busy === key}
              onClick={async () => {
                setBusy(key);
                try {
                  await api.checkAccount(acc.platform, acc.account);
                  await load();
                } finally {
                  setBusy(null);
                }
              }}
            >
              {en.accounts.check}
            </button>
          </div>
        );
      })}
    </AppShell>
  );
}
