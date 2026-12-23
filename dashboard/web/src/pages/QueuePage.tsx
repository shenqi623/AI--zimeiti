import { useEffect, useState } from "react";
import { api } from "../api/client";
import { EmptyState } from "../components/EmptyState";
import { TaskDetail } from "../components/TaskDetail";
import { TaskTable } from "../components/TaskTable";
import { en } from "../i18n/en";
import { AppShell } from "../layout/AppShell";
import { ENABLED_PLATFORMS, type Task } from "../types/models";
import { platformLabel, statusLabel } from "../lib/format";

export function QueuePage({ onNewTask }: { onNewTask: () => void }) {
  const [tasks, setTasks] = useState<Task[]>([]);
  const [selected, setSelected] = useState<Task | null>(null);
  const [q, setQ] = useState("");
  const [date, setDate] = useState("");
  const [account, setAccount] = useState("");
  const [platform, setPlatform] = useState("");
  const [status, setStatus] = useState("");
  const [stale, setStale] = useState(false);

  async function load(next = { q, date, account, platform, status }) {
    try {
      const rows = await api.listTasks(next);
      setTasks(rows);
      setStale(false);
    } catch {
      setStale(true);
    }
  }

  useEffect(() => {
    void load();
  }, []);

  function clear() {
    setQ("");
    setDate("");
    setAccount("");
    setPlatform("");
    setStatus("");
    void load({ q: "", date: "", account: "", platform: "", status: "" });
  }

  return (
    <AppShell
      title={en.queue.title}
      stale={stale}
      detailOpen={!!selected}
      onNewTask={onNewTask}
      detail={
        selected ? (
          <TaskDetail
            task={selected}
            onClose={() => setSelected(null)}
            onAction={() => undefined}
          />
        ) : null
      }
    >
      <form
        className="filters"
        onSubmit={(e) => {
          e.preventDefault();
          void load();
        }}
      >
        <div className="field">
          <label htmlFor="q">{en.queue.search}</label>
          <input id="q" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
        <div className="field">
          <label htmlFor="date">{en.queue.date}</label>
          <input
            id="date"
            type="date"
            value={date}
            onChange={(e) => setDate(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="account">{en.queue.account}</label>
          <input
            id="account"
            value={account}
            onChange={(e) => setAccount(e.target.value)}
          />
        </div>
        <div className="field">
          <label htmlFor="platform">{en.queue.platform}</label>
          <select
            id="platform"
            value={platform}
            onChange={(e) => setPlatform(e.target.value)}
          >
            <option value="">All</option>
            {ENABLED_PLATFORMS.map((p) => (
              <option key={p} value={p}>
                {platformLabel(p)}
              </option>
            ))}
          </select>
        </div>
        <div className="field">
          <label htmlFor="status">{en.queue.status}</label>
          <select
            id="status"
            value={status}
            onChange={(e) => setStatus(e.target.value)}
          >
            <option value="">All</option>
            {Object.keys(en.status).map((s) => (
              <option key={s} value={s}>
                {statusLabel(s)}
              </option>
            ))}
          </select>
        </div>
        <button type="submit" className="btn btn-secondary">
          Apply
        </button>
        <button type="button" className="btn btn-ghost" onClick={clear}>
          {en.queue.clear}
        </button>
      </form>

      {tasks.length === 0 ? (
        <EmptyState title={en.queue.noMatch} actionLabel={en.queue.clear} onAction={clear} />
      ) : (
        <TaskTable tasks={tasks} selectedId={selected?.id} onSelect={setSelected} />
      )}
    </AppShell>
  );
}
