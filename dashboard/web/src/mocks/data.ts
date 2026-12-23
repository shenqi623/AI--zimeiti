import type {
  AccountInfo,
  ActivityItem,
  Bootstrap,
  CalendarDay,
  Settings,
  Task,
  TimelineBucket,
} from "../types/models";

/** Design-time fixtures only. Never used by production API responses. */
export const mockBootstrap: Bootstrap = {
  onboarded: true,
  lastSyncAt: "2026-12-15T09:41:00+08:00",
  safeMode: true,
  counts: { needsReview: 2, scheduled: 3, draftSaved: 1 },
};

export const mockSettings: Settings = {
  contentRoots: {
    douyin: "D:\\Project\\python\\douyin-publisher\\content",
    toutiao: "D:\\Project\\python\\toutiao-publisher\\examples",
    wechat: "D:\\Project\\python\\gongzhonghao-piblisher\\examples",
  },
  defaultAccount: "deve",
  density: "comfortable",
  reduceMotion: false,
  onboarded: true,
};

export const mockTasks: Task[] = [
  {
    id: 101,
    platform: "douyin",
    account: "deve",
    item: "2026-12-15/p1",
    title: "周末城市漫步指南",
    status: "needs_manual_check",
    scheduledAt: "2026-12-15T09:32:00+08:00",
    updatedAt: "2026-12-15T09:35:00+08:00",
    details: {
      bodyPreview: "带上相机，沿着旧街巷慢慢走…",
      scheduled_at: "2026-12-15T09:32:00+08:00",
    },
    allowedActions: ["check_status", "review_manually", "verify"],
    evidence: [
      { kind: "screenshot", label: "Creator center", path: "screenshots/sample.png" },
    ],
    events: [
      {
        id: 1,
        taskId: 101,
        status: "needs_manual_check",
        details: {},
        changedAt: "2026-12-15T09:35:00+08:00",
        label: "Submission could not be confirmed",
      },
    ],
    commentPlan: {
      status: "scheduled",
      dueAt: "2026-12-15T11:42:00+08:00",
      registered: true,
    },
  },
  {
    id: 102,
    platform: "wechat_article",
    account: "Studio B",
    item: "pkg-hash-a",
    title: "城市步行路线",
    status: "partial_success",
    scheduledAt: "2026-12-15T09:38:00+08:00",
    updatedAt: "2026-12-15T09:40:00+08:00",
    details: {},
    allowedActions: ["retry_image_draft", "review_manually"],
    wechatDrafts: {
      article: { ok: true, mediaId: "MEDIA_ARTICLE_001" },
      image: { ok: false, mediaId: null },
    },
    evidence: [{ kind: "note", label: "Image draft failed", note: "upload timeout" }],
    events: [],
  },
  {
    id: 103,
    platform: "douyin",
    account: "deve",
    item: "2026-12-15/p2",
    title: "午后咖啡馆笔记",
    status: "scheduled",
    scheduledAt: "2026-12-15T11:00:00+08:00",
    updatedAt: "2026-12-15T08:10:00+08:00",
    details: { scheduled_at: "2026-12-15T11:00:00+08:00" },
    allowedActions: ["verify"],
    commentPlan: { status: "scheduled", dueAt: "2026-12-15T11:10:00+08:00", registered: true },
    events: [],
  },
  {
    id: 104,
    platform: "toutiao",
    account: "Studio A",
    item: "digest-long-1",
    title: "本地生活观察长文",
    status: "awaiting_publication",
    scheduledAt: "2026-12-15T12:00:00+08:00",
    updatedAt: "2026-12-15T08:20:00+08:00",
    details: {},
    allowedActions: ["confirm_publication"],
    publication: {
      confirmedAt: null,
      waitUntil: null,
      remainingHours: null,
    },
    events: [],
  },
  {
    id: 105,
    platform: "weitoutiao",
    account: "Studio A",
    item: "digest-wtt-1",
    title: "微头条：今日街拍",
    status: "scheduled",
    scheduledAt: "2026-12-15T14:00:00+08:00",
    updatedAt: "2026-12-15T08:22:00+08:00",
    details: { scheduled_at: "2026-12-15T14:00:00+08:00" },
    allowedActions: [],
    events: [],
  },
  {
    id: 106,
    platform: "baijiahao",
    account: "bjh-app",
    item: "digest-bjh-1",
    title: "百家号转载等待中",
    status: "scheduled",
    scheduledAt: null,
    updatedAt: "2026-12-14T18:00:00+08:00",
    details: {},
    allowedActions: [],
    publication: {
      confirmedAt: "2026-12-13T10:00:00+08:00",
      waitUntil: "2026-12-16T10:00:00+08:00",
      remainingHours: 23,
    },
    events: [],
  },
  {
    id: 107,
    platform: "wechat_tietu",
    account: "Studio B",
    item: "pkg-hash-b",
    title: "贴图草稿已保存",
    status: "draft",
    scheduledAt: null,
    updatedAt: "2026-12-15T07:55:00+08:00",
    details: {},
    allowedActions: [],
    wechatDrafts: { image: { ok: true, mediaId: "MEDIA_IMG_002" } },
    events: [],
  },
];

export const mockTimeline: TimelineBucket[] = [
  { hour: 9, count: 2, taskIds: [101, 102] },
  { hour: 11, count: 1, taskIds: [103] },
  { hour: 12, count: 1, taskIds: [104] },
  { hour: 14, count: 1, taskIds: [105] },
];

export const mockAccounts: AccountInfo[] = [
  {
    platform: "douyin",
    account: "deve",
    displayName: "deve",
    connection: "connected",
    lastCheckedAt: "2026-12-15T09:10:00+08:00",
  },
  {
    platform: "toutiao",
    account: "Studio A",
    displayName: "Studio A",
    connection: "unknown",
    lastCheckedAt: null,
    note: "Connection checks are not available for this channel yet.",
  },
  {
    platform: "wechat_article",
    account: "Studio B",
    displayName: "Studio B",
    connection: "sign_in_required",
    lastCheckedAt: "2026-12-14T21:00:00+08:00",
    note: "App credentials missing or token expired.",
  },
];

export const mockActivity: ActivityItem[] = [
  {
    id: "a1",
    at: "2026-12-15T09:40:00+08:00",
    action: "Create drafts",
    result: "Partial success",
    taskId: 102,
    platform: "wechat_article",
    title: "城市步行路线",
  },
  {
    id: "a2",
    at: "2026-12-15T09:35:00+08:00",
    action: "Schedule post",
    result: "Needs review",
    taskId: 101,
    platform: "douyin",
    title: "周末城市漫步指南",
  },
  {
    id: "a3",
    at: "2026-12-15T08:22:00+08:00",
    action: "Preview",
    result: "OK",
    taskId: 105,
    platform: "weitoutiao",
    title: "微头条：今日街拍",
  },
];

export const mockCalendar: CalendarDay[] = [
  {
    date: "2026-12-15",
    items: [
      {
        id: 101,
        time: "09:32",
        title: "周末城市漫步指南",
        platform: "douyin",
        account: "deve",
        status: "needs_manual_check",
      },
      {
        id: 103,
        time: "11:00",
        title: "午后咖啡馆笔记",
        platform: "douyin",
        account: "deve",
        status: "scheduled",
        conflict: true,
      },
      {
        id: 106,
        title: "百家号转载等待中",
        platform: "baijiahao",
        account: "bjh-app",
        status: "scheduled",
        waitUntil: "2026-12-16T10:00:00+08:00",
      },
    ],
  },
];
