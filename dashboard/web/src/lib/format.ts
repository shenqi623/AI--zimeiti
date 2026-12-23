import { en } from "../i18n/en";
import type { Platform, TaskStatus } from "../types/models";

const shanghai = "Asia/Shanghai";

export function formatClock(iso?: string | null): string {
  if (!iso) return en.detail.unknown;
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: shanghai,
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date(iso));
  } catch {
    return en.detail.unknown;
  }
}

export function formatDateTime(iso?: string | null): string {
  if (!iso) return en.detail.unknown;
  try {
    return new Intl.DateTimeFormat("en-GB", {
      timeZone: shanghai,
      year: "numeric",
      month: "short",
      day: "2-digit",
      hour: "2-digit",
      minute: "2-digit",
      hour12: false,
    }).format(new Date(iso));
  } catch {
    return en.detail.unknown;
  }
}

export function formatWeekday(date = new Date()): string {
  return new Intl.DateTimeFormat("en-GB", {
    timeZone: shanghai,
    weekday: "short",
    month: "short",
    day: "numeric",
  }).format(date);
}

export function platformLabel(platform: string): string {
  return (en.platform as Record<string, string>)[platform] || platform;
}

export function statusLabel(status: string): string {
  return (en.status as Record<string, string>)[status] || status;
}

export function statusTone(status: string): "ok" | "warn" | "danger" | "" {
  if (status === "needs_manual_check" || status === "awaiting_publication") return "warn";
  if (status === "failed" || status === "partial_success") return "danger";
  if (status === "submitted" || status === "verified" || status === "draft") return "ok";
  return "";
}

export function todayKey(date = new Date()): string {
  return new Intl.DateTimeFormat("en-CA", { timeZone: shanghai }).format(date);
}

export type { Platform, TaskStatus };
