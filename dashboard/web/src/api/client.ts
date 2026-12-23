import type {
  AccountInfo,
  ActivityItem,
  Bootstrap,
  CalendarDay,
  Settings,
  Task,
  TimelineBucket,
} from "../types/models";
import {
  mockAccounts,
  mockActivity,
  mockBootstrap,
  mockCalendar,
  mockSettings,
  mockTasks,
  mockTimeline,
} from "../mocks/data";

const USE_MOCK =
  import.meta.env.VITE_USE_MOCK === "1" ||
  import.meta.env.VITE_USE_MOCK === "true" ||
  import.meta.env.DEV && import.meta.env.VITE_USE_MOCK !== "0";

type TaskQuery = {
  q?: string;
  date?: string;
  account?: string;
  platform?: string;
  status?: string;
  hour?: number | null;
};

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const res = await fetch(path, {
    credentials: "same-origin",
    headers: {
      "Content-Type": "application/json",
      ...(init?.headers || {}),
    },
    ...init,
  });
  if (!res.ok) {
    const body = await res.json().catch(() => ({}));
    const err = new Error(body?.message || `HTTP ${res.status}`) as Error & {
      code?: string;
      status?: number;
    };
    err.code = body?.code;
    err.status = res.status;
    throw err;
  }
  return res.json() as Promise<T>;
}

function filterMockTasks(query: TaskQuery): Task[] {
  let rows = [...mockTasks];
  if (query.q) {
    const q = query.q.toLowerCase();
    rows = rows.filter(
      (t) =>
        t.title.toLowerCase().includes(q) ||
        String(t.id).includes(q) ||
        t.item.toLowerCase().includes(q),
    );
  }
  if (query.account) rows = rows.filter((t) => t.account === query.account);
  if (query.platform) rows = rows.filter((t) => t.platform === query.platform);
  if (query.status) rows = rows.filter((t) => t.status === query.status);
  if (query.date) {
    rows = rows.filter((t) => (t.scheduledAt || t.updatedAt).startsWith(query.date!));
  }
  if (query.hour != null) {
    rows = rows.filter((t) => {
      if (!t.scheduledAt) return false;
      const h = new Date(t.scheduledAt).getHours();
      return h === query.hour;
    });
  }
  const priority = (s: string) =>
    s === "needs_manual_check" || s === "partial_success" || s === "failed" ? 0 : 1;
  rows.sort((a, b) => {
    const p = priority(a.status) - priority(b.status);
    if (p !== 0) return p;
    return (a.scheduledAt || "").localeCompare(b.scheduledAt || "");
  });
  return rows;
}

export const api = {
  usingMock: () => USE_MOCK,

  async bootstrap(): Promise<Bootstrap> {
    if (USE_MOCK) return structuredClone(mockBootstrap);
    return request("/api/bootstrap");
  },

  async listTasks(query: TaskQuery = {}): Promise<Task[]> {
    if (USE_MOCK) return filterMockTasks(query);
    const params = new URLSearchParams();
    Object.entries(query).forEach(([k, v]) => {
      if (v != null && v !== "") params.set(k, String(v));
    });
    return request(`/api/tasks?${params}`);
  },

  async getTask(id: number): Promise<Task> {
    if (USE_MOCK) {
      const task = mockTasks.find((t) => t.id === id);
      if (!task) throw Object.assign(new Error("Not found"), { status: 404 });
      return structuredClone(task);
    }
    return request(`/api/tasks/${id}`);
  },

  async timeline(date?: string): Promise<TimelineBucket[]> {
    if (USE_MOCK) return structuredClone(mockTimeline);
    const q = date ? `?date=${encodeURIComponent(date)}` : "";
    return request(`/api/timeline${q}`);
  },

  async accounts(): Promise<AccountInfo[]> {
    if (USE_MOCK) return structuredClone(mockAccounts);
    return request("/api/accounts");
  },

  async activity(): Promise<ActivityItem[]> {
    if (USE_MOCK) return structuredClone(mockActivity);
    return request("/api/events");
  },

  async calendar(from?: string, to?: string): Promise<CalendarDay[]> {
    if (USE_MOCK) return structuredClone(mockCalendar);
    const params = new URLSearchParams();
    if (from) params.set("from", from);
    if (to) params.set("to", to);
    return request(`/api/calendar?${params}`);
  },

  async getSettings(): Promise<Settings> {
    if (USE_MOCK) return structuredClone(mockSettings);
    return request("/api/settings");
  },

  async saveSettings(settings: Settings): Promise<Settings> {
    if (USE_MOCK) return structuredClone(settings);
    return request("/api/settings", {
      method: "PUT",
      body: JSON.stringify(settings),
    });
  },

  async checkAccount(platform: string, account: string) {
    if (USE_MOCK) {
      return { platform, account, connection: "connected", lastCheckedAt: new Date().toISOString() };
    }
    return request(`/api/accounts/check`, {
      method: "POST",
      body: JSON.stringify({ platform, account }),
    });
  },

  async resolveTask(id: number, result: "submitted" | "failed", remoteId?: string) {
    if (USE_MOCK) return { ok: true, id, result };
    return request(`/api/tasks/${id}/resolve`, {
      method: "POST",
      body: JSON.stringify({ result, remote_id: remoteId, confirmed: true }),
    });
  },

  async confirmPublication(id: number, publishedAt: string) {
    if (USE_MOCK) return { ok: true, id, publishedAt };
    return request(`/api/tasks/${id}/confirm-publication`, {
      method: "POST",
      body: JSON.stringify({ published_at: publishedAt }),
    });
  },

  async previewTask(payload: Record<string, unknown>) {
    if (USE_MOCK) {
      return {
        ok: true,
        token: "mock-token",
        summary: payload,
        errors: [],
      };
    }
    return request("/api/tasks/preview", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async confirmTask(payload: Record<string, unknown>) {
    if (USE_MOCK) {
      return { ok: true, jobId: "mock-job-1", taskIds: [999] };
    }
    return request("/api/tasks/confirm", {
      method: "POST",
      body: JSON.stringify(payload),
    });
  },

  async verifyTask(id: number) {
    if (USE_MOCK) return { ok: true, id, status: "verified" };
    return request(`/api/tasks/${id}/verify`, { method: "POST", body: "{}" });
  },

  async retryTask(id: number) {
    if (USE_MOCK) return { ok: true, id, jobId: "mock-retry" };
    return request(`/api/tasks/${id}/retry`, { method: "POST", body: "{}" });
  },

  async retryImageDraft(id: number) {
    if (USE_MOCK) return { ok: true, id };
    return request(`/api/tasks/${id}/retry-image-draft`, { method: "POST", body: "{}" });
  },
};
