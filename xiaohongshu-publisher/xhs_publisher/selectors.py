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

# AI 声明
AI_LABEL = "笔记含AI合成内容"

# 原创声明（开关在 custom-switch-card 内；开启后会弹须知确认框）
ORIGINAL_LABEL = "原创声明"
ORIGINAL_SWITCH_CARD = "div.custom-switch-card"
ORIGINAL_SWITCH = "div.d-switch"
ORIGINAL_NOTICE = "原创声明须知"
ORIGINAL_CONFIRM_BTN = "声明原创"
ORIGINAL_FOOTER = "div.footer"
ORIGINAL_CONFIRM_BUTTON = "button.custom-button, button"

# 定时
SCHEDULE_SWITCH = ".post-time-wrapper .d-switch"
SCHEDULE_TIME_INPUT = ".date-picker-container input"

# 发布按钮（兼容新旧）
PUBLISH_BTN_WC = "xhs-publish-btn"
PUBLISH_BTN_LEGACY = ".publish-page-publish-btn button, .publish-page-publish-btn button.bg-red"

# 话题弹窗
TOPIC_POPUP = ".mention-list, .topic-list, .ql-mention-list-container, .d-popover"

# 关联入口文案（用于检查未选中）
LINKING_LABELS = ("活动", "商品", "地点", "合集")

# 前台笔记评论
COMMENT_INPUT = (
    "textarea.comment-input, textarea[placeholder*='评论'], "
    "textarea[placeholder*='说点什么'], .comment-input textarea, "
    ".input-box textarea, #content-textarea"
)
