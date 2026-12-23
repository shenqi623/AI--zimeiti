import { useEffect, useState } from "react";
import { api } from "../api/client";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import type { CalendarDay } from "../types/models";
import { platformLabel } from "../lib/format";
import { StatusPill } from "../components/StatusPill";

export function CalendarPage() {
  const [days, setDays] = useState<CalendarDay[]>([]);

  useEffect(() => {
    void api.calendar().then(setDays).catch(() => setDays([]));
  }, []);

  const day = days[0];

  return (
    <AppShell title={en.calendar.title}>
      <div className="state-banner">{en.calendar.readOnly}</div>
      <div className="section-head">
        <h2>{en.calendar.dayList}</h2>
      </div>
      {!day ? (
        <div className="empty-state">No scheduled items this week.</div>
      ) : (
        <div>
          <div className="topbar-meta" style={{ marginBottom: 8 }}>
            {day.date}
          </div>
          {day.items.map((item) => (
            <div key={item.id} className="calendar-day">
              <div className="mono">{item.time || "—"}</div>
              <div>
                <div className="manuscript">{item.title}</div>
                <div className="topbar-meta">
                  {platformLabel(item.platform)} · {item.account}
                  {item.conflict ? ` · ${en.calendar.conflict}` : ""}
                  {item.waitUntil
                    ? ` · ${en.calendar.waitUntil} ${item.waitUntil}`
                    : ""}
                </div>
              </div>
              <StatusPill status={item.status} />
            </div>
          ))}
        </div>
      )}
    </AppShell>
  );
}
