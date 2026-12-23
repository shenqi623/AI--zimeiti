import { useEffect, useState } from "react";
import { api } from "../api/client";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import type { Settings } from "../types/models";

export function SettingsPage() {
  const [settings, setSettings] = useState<Settings | null>(null);
  const [saved, setSaved] = useState(false);

  useEffect(() => {
    void api.getSettings().then(setSettings);
  }, []);

  if (!settings) {
    return (
      <AppShell title={en.settings.title}>
        <div className="empty-state">Loading…</div>
      </AppShell>
    );
  }

  return (
    <AppShell title={en.settings.title}>
      <div className="field">
        <label htmlFor="douyin-root">Douyin content folder</label>
        <input
          id="douyin-root"
          value={settings.contentRoots.douyin || ""}
          onChange={(e) =>
            setSettings({
              ...settings,
              contentRoots: { ...settings.contentRoots, douyin: e.target.value },
            })
          }
        />
      </div>
      <div className="field">
        <label htmlFor="toutiao-root">Toutiao content folder</label>
        <input
          id="toutiao-root"
          value={settings.contentRoots.toutiao || ""}
          onChange={(e) =>
            setSettings({
              ...settings,
              contentRoots: { ...settings.contentRoots, toutiao: e.target.value },
            })
          }
        />
      </div>
      <div className="field">
        <label htmlFor="wechat-root">WeChat content folder</label>
        <input
          id="wechat-root"
          value={settings.contentRoots.wechat || ""}
          onChange={(e) =>
            setSettings({
              ...settings,
              contentRoots: { ...settings.contentRoots, wechat: e.target.value },
            })
          }
        />
      </div>
      <div className="field">
        <label htmlFor="default-account">{en.settings.defaultAccount}</label>
        <input
          id="default-account"
          value={settings.defaultAccount}
          onChange={(e) => setSettings({ ...settings, defaultAccount: e.target.value })}
        />
      </div>
      <div className="field">
        <label htmlFor="density">{en.settings.density}</label>
        <select
          id="density"
          value={settings.density}
          onChange={(e) =>
            setSettings({
              ...settings,
              density: e.target.value as Settings["density"],
            })
          }
        >
          <option value="comfortable">Comfortable</option>
          <option value="compact">Compact</option>
        </select>
      </div>
      <label style={{ display: "flex", alignItems: "center", gap: 8, minHeight: 44 }}>
        <input
          type="checkbox"
          checked={settings.reduceMotion}
          onChange={(e) => setSettings({ ...settings, reduceMotion: e.target.checked })}
        />
        {en.settings.reduceMotion}
      </label>
      <div>
        <button
          type="button"
          className="btn btn-primary"
          onClick={async () => {
            const next = await api.saveSettings({ ...settings, onboarded: true });
            setSettings(next);
            setSaved(true);
          }}
        >
          {en.settings.save}
        </button>
        {saved ? <span className="topbar-meta" style={{ marginLeft: 12 }}>{en.settings.saved}</span> : null}
      </div>
    </AppShell>
  );
}
