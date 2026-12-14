"""页面选择器集中管理，便于创作者中心改版后修改。"""

PUBLISH_URL = "https://creator.xiaohongshu.com/publish/publish?source=official&from=tab_switch&target=image"
PUBLISH_URL_BASE = "https://creator.xiaohongshu.com/publish/publish?source=official"
NOTE_MANAGER_URL = "https://creator.xiaohongshu.com/new/note-manager"
CREATOR_HOME = "https://creator.xiaohongshu.com"

# 登录
LOGIN_BTN = ".login-btn, .login-container, .qrcode-img"
USER_INFO = ".user-info, .user, .avatar, .creator-header"

# 图文发布
UPLOAD_TAB = "text=上传图文"
UPLOAD_INPUT = "input.upload-input, input[type=file]"
UPLOAD_AREA = "div.upload-content, .upload-wrapper"
IMG_PREVIEW = ".img-preview-area .pr, .img-preview-area img, .cover-preview img"

# 标题正文
TITLE_INPUT = "div.d-input input, input[placeholder*='标题']"
CONTENT_EDITOR = "div.ql-editor, [role='textbox']"

# AI 声明（创作者中心改版：先点入口，再勾选项）
AI_LABEL = "笔记含AI合成内容"
AI_ENTRY_LABELS = (
    "笔记内容声明",
    "内容类型声明",
    "内容声明",
    "AI声明",
)

# 原创声明（开关在 custom-switch-card 内；开启后会弹须知确认框）
ORIGINAL_LABEL = "原创声明"
ORIGINAL_SWITCH_CARD = "div.custom-switch-card"
ORIGINAL_SWITCH = "div.d-switch"
ORIGINAL_NOTICE = "原创声明须知"
ORIGINAL_CONFIRM_BTN = "声明原创"
ORIGINAL_FOOTER = "div.footer"
ORIGINAL_CONFIRM_BUTTON = "button.custom-button, button"

# 定时（在「更多设置」内；先展开再操作）
SCHEDULE_SWITCH = ".post-time-wrapper .d-switch"
SCHEDULE_WRAPPER = ".post-time-wrapper"
SCHEDULE_TIME_INPUT = ".date-picker-container input, .post-time-wrapper input"

# 发布按钮（兼容新旧）
PUBLISH_BTN_WC = "xhs-publish-btn"
PUBLISH_BTN_LEGACY = ".publish-page-publish-btn button, .publish-page-publish-btn button.bg-red"

# 话题弹窗
TOPIC_POPUP = ".mention-list, .topic-list, .ql-mention-list-container, .d-popover"

# 关联入口文案（用于检查未选中）
LINKING_LABELS = ("活动", "商品", "地点", "合集")

# 前台笔记评论：新版是详情层里的 p#content-textarea（contenteditable），不是搜索框
COMMENT_INPUT = (
    "#noteContainer #content-textarea, "
    ".note-container #content-textarea, "
    ".engage-bar #content-textarea, "
    ".interaction-container #content-textarea, "
    "p#content-textarea, "
    "textarea.comment-input, "
    ".comment-input textarea, "
    ".interact-container textarea, "
    ".comments-container textarea, "
    "textarea[placeholder*='说点什么'], "
    "textarea[placeholder*='留下你的想法'], "
    "textarea[placeholder*='评论一下']"
)
NOTE_DETAIL = (
    "#noteContainer, .note-container, .note-detail, "
    ".note-detail-mask, .interaction-container, .engage-bar"
)
COMMENT_TRIGGER = ("说点什么...", "说点什么", "点击评论", "写评论", "留下你的想法", "评论一下")
