import { useEffect, useMemo, useState } from "react";
import { api } from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { TaskDetail } from "../components/TaskDetail";
import { TaskTable } from "../components/TaskTable";
import { Timeline } from "../components/Timeline";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import type { Bootstrap, Task, TimelineBucket } from "../types/models";

export function TodayPage({
  onNewTask,
}: {
  onNewTask: () => void;
}) {
  const [bootstrap, setBootstrap] = useState<Bootstrap | null>(null);
  const [tasks, setTasks] = useState<Task[]>([]);
  const [timeline, setTimeline] = useState<TimelineBucket[]>([]);
  const [tab, setTab] = useState<"attention" | "upcoming" | "completed">("attention");
  const [hour, setHour] = useState<number | null>(null);
  const [selected, setSelected] = useState<Task | null>(null);
  const [stale, setStale] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const [b, t, tl] = await Promise.all([
          api.bootstrap(),
          api.listTasks(),
          api.timeline(),
        ]);
        if (cancelled) return;
        setBootstrap(b);
        setTasks(t);
        setTimeline(tl);
        setStale(false);
      } catch {
        if (!cancelled) setStale(true);
      } finally {
        if (!cancelled) setLoading(false);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  const filtered = useMemo(() => {
    let rows = tasks;
    if (hour != null) {
      rows = rows.filter((t) => t.scheduledAt && new Date(t.scheduledAt).getHours() === hour);
    }
    if (tab === "attention") {
      rows = rows.filter((t) =>
        ["needs_manual_check", "partial_success", "failed", "awaiting_publication"].includes(
          t.status,
        ),
      );
    } else if (tab === "upcoming") {
      rows = rows.filter((t) => t.status === "scheduled");
    } else {
      rows = rows.filter((t) =>
        ["submitted", "verified", "draft"].includes(t.status),
      );
    }
    return rows;
  }, [tasks, tab, hour]);

  const nowHour = new Date().getHours();
  const summary = bootstrap
    ? en.today.summary(
        bootstrap.counts.needsReview,
        bootstrap.counts.scheduled,
        bootstrap.counts.draftSaved,
      )
    : undefined;

  return (
    <AppShell
      title={en.today.title}
      summary={summary}
      lastSyncAt={bootstrap?.lastSyncAt}
      stale={stale}
      detailOpen={!!selected}
      onNewTask={onNewTask}
      detail={
        selected ? (
          <TaskDetail
            task={selected}
            onClose={() => setSelected(null)}
            onAction={() => setSelected(selected)}
          />
        ) : null
      }
    >
      {loading ? <div className="empty-state">Loading…</div> : null}
      <Timeline
        buckets={timeline}
        selectedHour={hour}
        onSelectHour={setHour}
        nowHour={nowHour}
      />

      <div className="tabs" role="tablist" aria-label="Today sections">
        {(
          [
            ["attention", en.today.needsAttention],
            ["upcoming", en.today.upcoming],
            ["completed", en.today.completed],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            type="button"
            role="tab"
            aria-selected={tab === id}
            className={`tab${tab === id ? " active" : ""}`}
            onClick={() => setTab(id)}
          >
            {label}
          </button>
        ))}
      </div>

      {filtered.length === 0 ? (
        <EmptyState
          title={en.queue.noMatch}
          actionLabel={hour != null ? en.queue.clear : undefined}
          onAction={hour != null ? () => setHour(null) : undefined}
        />
      ) : (
        <TaskTable
          tasks={filtered}
          selectedId={selected?.id}
          onSelect={setSelected}
          primaryActionLabel={(t) =>
            t.status === "needs_manual_check" ? en.detail.review : en.detail.inspect
          }
        />
      )}
    </AppShell>
  );
}
