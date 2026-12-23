import { useEffect, useState } from "react";
import { api } from "../api/client";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import type { ActivityItem } from "../types/models";
import { formatDateTime, platformLabel } from "../lib/format";

export function ActivityPage() {
  const [items, setItems] = useState<ActivityItem[]>([]);

  useEffect(() => {
    void api.activity().then(setItems).catch(() => setItems([]));
  }, []);

  return (
    <AppShell title={en.activity.title}>
      {items.length === 0 ? (
        <div className="empty-state">{en.activity.empty}</div>
      ) : (
        items.map((item) => (
          <div key={item.id} className="activity-row">
            <div className="mono">{formatDateTime(item.at)}</div>
            <div>
              <div>
                {item.action}
                {item.title ? (
                  <>
                    {" · "}
                    <span className="manuscript">{item.title}</span>
                  </>
                ) : null}
              </div>
              <div className="topbar-meta">
                {item.platform ? platformLabel(item.platform) : ""}
                {item.taskId ? ` · Task #${item.taskId}` : ""}
              </div>
            </div>
            <div>{item.result}</div>
          </div>
        ))
      )}
    </AppShell>
  );
}
