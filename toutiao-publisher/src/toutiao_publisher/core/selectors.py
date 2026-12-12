"""集中管理页面文案/选择器，改版时优先改这里。"""

PUBLISH_URL = "https://mp.toutiao.com/profile_v4/graphic/publish"
WEITOUTIAO_PUBLISH_URL = "https://mp.toutiao.com/profile_v4/weitoutiao/publish"
# 图文作品管理（发布后回找文章链接）
GRAPHIC_MANAGE_URL = "https://mp.toutiao.com/profile_v4/manage/content/all"
WEITOUTIAO_MANAGE_URL = "https://mp.toutiao.com/profile_v4/manage/content/0?tab=weitoutiao"
# 备用：作品管理全部内容
CONTENT_MANAGE_URL = "https://mp.toutiao.com/profile_v4/manage/content/all"
HOME_URL = "https://mp.toutiao.com/"
# 前台站点（评论/点赞等）；与 mp 创作者后台登录态可能不同步
FRONT_HOME_URL = "https://www.toutiao.com/"
LOGIN_HINTS = ("login", "passport", "sso", "auth")

# 正式发布后等待审核/列表刷新再取链接或评论绑定（毫秒）
POST_PUBLISH_WAIT_MS = 66_000

LOGGED_IN_MARKERS = (
    "内容管理",
    "微头条",
    "作品管理",
    "粉丝总览",
    "数据中心",
    "预览并发布",
    "草稿自动保存",
)

# 发文动作（新版多为底栏「发布」；旧版「预览并发布」→确认弹层）
SAVE_DRAFT = ("存草稿", "保存草稿")
PREVIEW_PUBLISH = ("预览并发布",)
# 确认弹层长文案
CONFIRM_PUBLISH = ("确认发布", "立即发布", "确定发布", "确认并发布")
# 弹层内短文案（仅 overlay 内匹配；不用「确定/确认」，避免误点其它弹窗）
CONFIRM_PUBLISH_SHORT = ("发布",)
PUBLISH_SETTINGS = ("发文设置",)
PRIMARY_PUBLISH = ("发布",)

# 展示封面
COVER_MODE_SINGLE = "单图"
COVER_MODE_THREE = "三图"
COVER_MODE_NONE = "无图"

# 投放广告（单选文案）
AD_ON = ("投放广告收益",)
AD_OFF = ("不投放广告",)

# 声明原创
CLAIM_FIRST_LABELS = ("头条首发",)

# 同时发布至微头条（页面文案会改版，多备几条）
SYNC_WEITOUTIAO = (
    "同时发布至微头条",
    "同时发布微头条",
    "发布至微头条",
    "发布得更多收益",  # 勾选框旁常见副文案
)
# 作品声明（完整文案）
WORK_CLAIMS = (
    "取材网络",
    "引用站内",
    "个人观点，仅供参考",
    "引用AI",
    "虚构演绎，故事纯属虚构",
    "投资观念，仅供参考",
    "健康医疗分享，仅供参考",
)

TITLE_PLACEHOLDERS = ("请输入标题", "标题")
EDITOR_SELECTORS = (
    ".ProseMirror",
    "[contenteditable='true']",
    "div[data-slate-editor='true']",
)

# 正文工具栏「插入图片」相关
EDITOR_IMAGE_BUTTON_TEXTS = ("图片", "插入图片", "添加图片")
EDITOR_IMAGE_BUTTON_SELECTORS = (
    'button[aria-label*="图片"]',
    'button[title*="图片"]',
    'button[aria-label*="image" i]',
    'button[title*="image" i]',
    '[class*="image"] button',
    '[data-name="image"]',
    '[data-type="image"]',
)
# 上传弹窗内
LOCAL_UPLOAD_TEXTS = ("本地上传",)
UPLOAD_IMAGE_TAB_TEXTS = ("上传图片",)
IMAGE_CONFIRM_TEXTS = ("确定", "插入", "完成", "确认")
COVER_UPLOAD_TEXTS = ("上传封面", "点击上传", "添加封面")
# 展示封面「+」上传槽（页面实测）
COVER_ADD_SELECTOR = "div.article-cover-add"
