from douyin_publisher.stats_collector import (
    Capture, WORKS, HOME, COMMENTS, REPLY, list_exhausted, classify_comment_counts,
)
from douyin_publisher.stats_schema import CommentStat, PostStat


def test_posts_metrics_join_by_id():
    cap = Capture()
    cap.parse(WORKS, {"aweme_list": [
        {"desc": "创作服务"},
        {"aweme_id": "11", "desc": "蜘蛛侠新预告，一周播放5.5亿", "status_value": 102,
         "create_time": 1797565740, "statistics": {"play_count": 9}},
        {"aweme_id": "12", "status_value": 140, "timer": {"public_time": 1797586860}},
    ], "items": [{"id": 12, "metrics": {"view_count": "20"}},
                 {"id": 11, "metrics": {"bounce_rate_2s": "0.25", "subscribe_count": "0",
                  "description_spread_rate": "0.5", "image_avg_view_count": "2.35"}}]})
    assert len(cap.posts) == 2
    post = cap.posts["11"]
    assert post.plays == 9 and post.new_fans == 0
    assert post.swipe_away_rate == 0.25 and post.avg_images_viewed == 2.35
    assert post.caption_expand_rate == 0.5
    assert post.published_at.endswith("+08:00")
    assert cap.posts["12"].published_at is None


def test_comments_and_replies():
    cap = Capture()
    cap.parse(WORKS, {"aweme_list": [{"aweme_id": "77", "desc": "复联5"}]})
    cap.parse(COMMENTS, {"comments": [{"text": "认证提示"}, {"cid": "1", "aweme_id": "77", "text": "hi"}]})
    for _ in range(2):
        cap.parse(REPLY, {"comments": [{"cid": "2", "reply_id": "1", "aweme_id": "77", "text": "hello"}]})
    assert len(cap.comments) == 2
    assert cap.comments["2"].parent_comment_id == "1"


def test_list_exhausted_uses_total_not_recent_cap():
    cap = Capture()
    cap.total = 49
    cap.posts = {str(i): None for i in range(30)}
    assert not list_exhausted(cap)
    cap.posts = {str(i): None for i in range(49)}
    assert list_exhausted(cap)
    cap.end = True
    cap.posts = {str(i): None for i in range(10)}
    assert list_exhausted(cap)


def test_comment_count_extra_is_not_a_gap():
    posts = [PostStat(title="复联5", item_id="77", comments=135)]
    comments = [CommentStat(item_id="77", comment_id=str(i), content="hi") for i in range(135)]
    comments.append(CommentStat(item_id="77", comment_id="empty", content=""))
    gaps, extras = classify_comment_counts(posts, comments)
    assert gaps == {}
    assert extras == {"77": {"expected": 135, "collected": 136}}


def test_missing_comments_are_gaps():
    posts = [PostStat(title="复联5", item_id="77", comments=3)]
    comments = [CommentStat(item_id="77", comment_id="1", content="hi")]
    gaps, extras = classify_comment_counts(posts, comments)
    assert gaps == {"77": {"expected": 3, "collected": 1}}
    assert extras == {}


def test_seven_days_only():
    cap = Capture()
    days = [{"date": f"2026-12-{i}"} for i in range(11, 18)]
    cap.parse(HOME, {"data": {"play": {"current_count": "8947", "option_list": days},
                              "digg": {"current_count": "9", "option_list": days[:1]}}})
    assert cap.account.last_7d.plays == 8947
    assert cap.account.last_7d.likes is None
