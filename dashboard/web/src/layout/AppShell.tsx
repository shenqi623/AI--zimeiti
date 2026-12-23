import { NavLink } from "react-router-dom";
import { useState } from "react";
import { en } from "../i18n/en";
import { formatDateTime, formatWeekday } from "../lib/format";

const links = [
  ["/", en.nav.today],
  ["/queue", en.nav.queue],
  ["/calendar", en.nav.calendar],
  ["/accounts", en.nav.accounts],
  ["/activity", en.nav.activity],
  ["/settings", en.nav.settings],
] as const;

export function AppShell({
  title,
  summary,
  lastSyncAt,
  stale,
  detailOpen,
  onNewTask,
  children,
  detail,
}: {
  title: string;
  summary?: string;
  lastSyncAt?: string | null;
  stale?: boolean;
  detailOpen?: boolean;
  onNewTask?: () => void;
  children: React.ReactNode;
  detail?: React.ReactNode;
}) {
  const [navOpen, setNavOpen] = useState(false);

  return (
    <div className={`app-shell ${detailOpen ? "detail-open" : ""}`}>
      <aside className={`sidebar ${navOpen ? "open" : ""}`} aria-label="Main">
        <div className="brand">
          <div className="brand-name">{en.appName}</div>
          <div className="brand-tag">{en.tagline}</div>
        </div>
        <nav className="nav">
          {links.map(([to, label]) => (
            <NavLink
              key={to}
              to={to}
              end={to === "/"}
              className={({ isActive }) => `nav-link${isActive ? " active" : ""}`}
              onClick={() => setNavOpen(false)}
            >
              {label}
            </NavLink>
          ))}
        </nav>
      </aside>

      <div className="workspace">
        <header className="topbar">
          <div>
            <button
              type="button"
              className="btn btn-ghost sidebar-toggle"
              aria-label="Open navigation"
              onClick={() => setNavOpen((v) => !v)}
            >
              Menu
            </button>
            <h1>{title}</h1>
            <div className="topbar-meta">
              {formatWeekday()} · {en.topbar.shanghai}
              {summary ? ` · ${summary}` : ""}
              {lastSyncAt
                ? ` · ${en.topbar.lastSync} ${formatDateTime(lastSyncAt)}`
                : ""}
            </div>
            {stale ? (
              <div className="state-banner warn" style={{ marginTop: 12 }}>
                {en.topbar.showingSaved}
              </div>
            ) : null}
          </div>
          <div className="topbar-actions">
            {onNewTask ? (
              <button type="button" className="btn btn-primary" onClick={onNewTask}>
                + {en.topbar.newTask}
              </button>
            ) : null}
          </div>
        </header>
        <main className="content">{children}</main>
      </div>

      {detail}
      {navOpen ? (
        <button
          type="button"
          aria-label="Close navigation"
          className="modal-backdrop"
          style={{ zIndex: 20, background: "transparent", border: 0 }}
          onClick={() => setNavOpen(false)}
        />
      ) : null}
    </div>
  );
}
