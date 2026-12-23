import { en } from "../i18n/en";
import { formatClock, platformLabel } from "../lib/format";
import type { Task } from "../types/models";
import { StatusPill } from "./StatusPill";

export function TaskTable({
  tasks,
  selectedId,
  onSelect,
  primaryActionLabel,
  onPrimaryAction,
}: {
  tasks: Task[];
  selectedId?: number | null;
  onSelect: (task: Task) => void;
  primaryActionLabel?: (task: Task) => string;
  onPrimaryAction?: (task: Task) => void;
}) {
  return (
    <table className="task-table">
      <thead>
        <tr>
          <th scope="col">Time</th>
          <th scope="col">Title</th>
          <th className="col-platform" scope="col">
            {en.queue.platform}
          </th>
          <th className="col-account" scope="col">
            {en.queue.account}
          </th>
          <th scope="col">{en.queue.status}</th>
          <th scope="col">Action</th>
        </tr>
      </thead>
      <tbody>
        {tasks.map((task) => (
          <tr
            key={task.id}
            className={selectedId === task.id ? "selected" : ""}
            tabIndex={0}
            onClick={() => onSelect(task)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                onSelect(task);
              }
            }}
          >
            <td className="mono">{formatClock(task.scheduledAt)}</td>
            <td className="manuscript">{task.title}</td>
            <td className="col-platform">{platformLabel(task.platform)}</td>
            <td className="col-account">{task.account || en.detail.unknown}</td>
            <td>
              <StatusPill status={task.status} />
            </td>
            <td>
              <button
                type="button"
                className="btn btn-ghost"
                onClick={(e) => {
                  e.stopPropagation();
                  if (onPrimaryAction) onPrimaryAction(task);
                  else onSelect(task);
                }}
              >
                {primaryActionLabel?.(task) || en.detail.review}
              </button>
            </td>
          </tr>
        ))}
      </tbody>
    </table>
  );
}
