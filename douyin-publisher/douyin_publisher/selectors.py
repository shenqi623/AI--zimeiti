"""页面选择器集中管理，便于改版后调整。"""

# URLs
CREATOR_HOME = "https://creator.douyin.com/"
UPLOAD_URL = "https://creator.douyin.com/creator-micro/content/upload?default-tab=3"
UPLOAD_URL_FALLBACK = "https://creator.douyin.com/creator-micro/content/upload"
MANAGE_URL = "https://creator.douyin.com/creator-micro/content/manage"
POST_IMAGE_URL_PART = "/creator-micro/content/post/image"
# 数据 / 评论（只读采集）
DATA_HOME_URL = "https://creator.douyin.com/creator-micro/home"
DATA_CENTER_URL = "https://creator.douyin.com/creator-micro/data-center/overview"
COMMENT_MANAGE_URL = "https://creator.douyin.com/creator-micro/interactive/comment"
WORK_DETAIL_URL_TMPL = "https://creator.douyin.com/creator-micro/work-management/work-detail/{item_id}"

# Login markers
LOGIN_TEXTS = ("手机号登录", "扫码登录", "验证码登录")
LOGGED_IN_HINTS = ("发布视频", "发布图文", "内容管理", "作品管理")

# Image upload
IMAGE_TAB_TEXT = "发布图文"
IMAGE_FILE_INPUT = 'div[class^="container"] input[accept*="image"], input[type="file"][accept*="image"]'
UPLOAD_DONE_HINT = "已添加{n}张图片"
UPLOADING_HINTS = ("取消上传", "上传中", "上传失败")

# Title / body
TITLE_INPUT = (
    'input[placeholder*="添加作品标题"], '
    'input[placeholder*="填写作品标题"], '
    'input[placeholder*="作品标题"]'
)
BODY_EDITOR = 'div.zone-container[contenteditable="true"], div[contenteditable="true"]'

# Schedule
SCHEDULE_RADIO = "[class^='radio']:has-text('定时发布'), label:has-text('定时发布')"
SCHEDULE_INPUT = (
    '.semi-input[placeholder="日期和时间"], '
    '.semi-input[placeholder*="选择日期时间"], '
    'input[placeholder*="日期和时间"], '
    'input[placeholder*="选择日期时间"]'
)
PUBLISH_BUTTON = 'button:has-text("发布")'

# AI declaration
AI_ENTRY_TEXTS = (
    "请选择自主声明",
    "请选择声明类型",
    "添加自主声明",
    "自主声明",
    "作品声明",
)
AI_DIALOG = '.semi-modal-content, .semi-modal-body'
AI_OPTION_LABEL = "内容由AI生成"

# Manage page
MANAGE_SEARCH = 'input[placeholder*="搜索作品"]'
MANAGE_TITLE = '[class*="info-title-text-"]'

# Overlays / dialogs
OVERLAY_CSS = ".shepherd-element, .shepherd-modal-overlay-container, .semi-portal"
TOPIC_POPUP_HINTS = ("添加话题", "推荐话题", "热门话题")
