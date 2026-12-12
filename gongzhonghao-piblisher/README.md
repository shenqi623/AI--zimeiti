# wechat-mp-publisher

用**微信公众号官方 API** 把图文写入草稿箱。HTTP 请求**强制直连**，不走系统代理 / Clash，避免 IP 白名单对不上。

## 能力

- 获取 `access_token`（`stable_token`）
- **文章版** → 图文草稿 `news`（封面 + 正文图 + HTML）
- **贴图版** → 图片消息草稿 `newspic`（多图 + 纯文本）
- HTTP **强制直连**，不走系统代理 / Clash

**不做：** API 无法声明原创；原创需在公众平台后台手动开启。

## 准备

1. 公众平台 → 开发 → 基本配置：拿到 AppID / AppSecret  
2. 把本机**直连公网 IP**加入 IP 白名单（开代理时出口会变）  
3. 复制环境变量：

```bash
copy .env.example .env
```

编辑 `.env`：

```env
WECHAT_APP_ID=wx...
WECHAT_APP_SECRET=...
```

## 安装

```bash
cd D:\Project\python\gongzhonghao-piblisher
python -m pip install -e .
```

## 使用

```bash
# 检查直连 IP + token + 草稿权限
wechat-mp doctor

# 解析素材包（文章+贴图）——路径可带引号，也可不带
wechat-mp inspect "C:\path\to\素材包"
wechat-mp inspect C:\path\to\含空格的素材包

# 默认：文章版 + 贴图版 各建一条草稿
wechat-mp draft "C:\path\to\素材包"
wechat-mp draft C:\path\to\含空格的素材包

# 只要其中一个
wechat-mp draft "C:\path\to\素材包" --mode article
wechat-mp draft "C:\path\to\素材包" --mode tietu
```

文章版封面同时兼容两套结构：

- 旧：`文章版/横版封面.jpg`（图片与稿同级）
- 新：`文章版/封面与配图/封面横版.jpg`

### 文章目录约定（你的素材包）

外层解压目录或内层素材目录都可以传，工具会自动找到 `文章版`：

```text
P007-19 xxx-20261208T.../          ← 外层（解压包）也可
└── P007-19 xxx/                   ← 内层素材包也可
    ├── 文章版/                    ← 图文 news
    │   ├── 文章稿.md
    │   ├── 横版封面.jpg           ← 优先
    │   ├── 方版封面.jpg
    │   ├── 正文图01.jpg ...
    │   └── 文章复制页.html        ← 忽略
    ├── 贴图版/                    ← 图片消息 newspic
    │   ├── 贴图稿.md
    │   ├── 贴图原图/贴图01.jpg ...
    │   └── 贴图复制页.html        ← 忽略
    ├── 资料来源.md
    └── 配图需求单.md
```

## 说明

- 草稿创建成功后，到 [公众平台草稿箱](https://mp.weixin.qq.com) 核对封面与正文  
- 需要原创时：在后台打开该草稿 → 声明原创 → 再发布  
- `.env`、`.wechat-mp-data/` 已在 `.gitignore`，勿提交密钥
