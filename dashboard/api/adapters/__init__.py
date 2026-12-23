from dashboard.api.adapters import douyin, toutiao, wechat

ADAPTERS = {
    "douyin": douyin,
    "toutiao": toutiao,
    "weitoutiao": toutiao,
    "baijiahao": toutiao,
    "wechat_article": wechat,
    "wechat_tietu": wechat,
}
