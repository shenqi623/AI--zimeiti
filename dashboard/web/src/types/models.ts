export const ENABLED_PLATFORMS = [
  "douyin",
  "toutiao",
  "weitoutiao",
  "baijiahao",
  "wechat_article",
  "wechat_tietu",
] as const;

export type Platform = (typeof ENABLED_PLATFORMS)[number];

export type TaskStatus =
  | "needs_manual_check"
  | "scheduled"
  | "submitted"
  | "verified"
  | "failed"
  | "draft"
  | "partial_success"
  | "awaiting_publication";

export type AllowedAction =
  | "preview"
  | "confirm"
  | "verify"
  | "resolve"
  | "retry"
  | "confirm_publication"
  | "retry_image_draft"
  | "check_status"
  | "review_manually";

export type ConnectionState =
  | "unknown"
  | "checking"
  | "connected"
  | "sign_in_required"
  | "unavailable";

export interface TaskEvent {
  id: number;
  taskId: number;
  status: string;
  details: Record<string, unknown>;
  changedAt: string;
  label?: string;
}

export interface TaskEvidence {
  kind: string;
  label: string;
  path?: string;
  note?: string;
}

export interface Task {
  id: number;
  platform: Platform;
  account: string;
  item: string;
  title: string;
  status: TaskStatus | string;
  scheduledAt?: string | null;
  updatedAt: string;
  details: Record<string, unknown>;
  allowedActions: AllowedAction[];
  evidence?: TaskEvidence[];
  events?: TaskEvent[];
  commentPlan?: {
    status?: string;
    dueAt?: string | null;
    lastError?: string | null;
    registered?: boolean;
  };
  wechatDrafts?: {
    article?: { ok?: boolean; mediaId?: string | null };
    image?: { ok?: boolean; mediaId?: string | null };
  };
  publication?: {
    confirmedAt?: string | null;
    waitUntil?: string | null;
    remainingHours?: number | null;
  };
}

export interface AccountInfo {
  platform: Platform;
  account: string;
  displayName: string;
  connection: ConnectionState;
  lastCheckedAt?: string | null;
  note?: string;
}

export interface ActivityItem {
  id: string;
  at: string;
  action: string;
  result: string;
  taskId?: number;
  platform?: Platform;
  title?: string;
}

export interface CalendarDay {
  date: string;
  items: Array<{
    id: number;
    time?: string;
    title: string;
    platform: Platform;
    account: string;
    status: string;
    conflict?: boolean;
    waitUntil?: string;
  }>;
}

export interface Settings {
  contentRoots: Record<string, string>;
  defaultAccount: string;
  density: "comfortable" | "compact";
  reduceMotion: boolean;
  onboarded: boolean;
}

export interface Bootstrap {
  onboarded: boolean;
  lastSyncAt?: string | null;
  safeMode: boolean;
  counts: {
    needsReview: number;
    scheduled: number;
    draftSaved: number;
  };
}

export interface TimelineBucket {
  hour: number;
  count: number;
  taskIds: number[];
}
