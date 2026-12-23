from datetime import datetime, timedelta
from types import SimpleNamespace as NS
from unittest.mock import MagicMock, AsyncMock

import pytest

from publisher_store import database, submission, resolve
from douyin_publisher import state as ds, cli as dy
from xhs_publisher import state as xs, cli as xhs
from xhs_publisher.job_scheduler import schedule_comment_jobs
from toutiao_publisher.core import article_status as status, baijiahao as bjh
from toutiao_publisher.core.publisher import ToutiaoPublisher
from wechat_mp_publisher.core import draft
from wechat_mp_publisher.core.client import WeChatAPIError

DATE = "2026-12-14"


def tasks():
    with database() as db:
        return db.execute("SELECT * FROM tasks ORDER BY id").fetchall()


@pytest.mark.parametrize("module", [ds, xs])
def test_account_isolation_and_recovery(module, tmp_path):
    for name in ("deve", "second"):
        batch = module.BatchState(DATE, name)
        batch.posts["p"] = module.PostState("p", status="needs_manual_check")
        module.save_state(tmp_path, batch)
    assert len(tasks()) == 2
    if module == xs:
        with pytest.raises(ValueError):
            resolve(tasks()[0]["id"], "failed")
        assert module.load_state(tmp_path, DATE, "deve").posts["p"].status == "needs_manual_check"
        return
    resolve(tasks()[0]["id"], "failed")
    assert module.load_state(tmp_path, DATE, "deve").posts["p"].status == "failed"
    assert module.load_state(tmp_path, DATE, "second").posts["p"].status == "needs_manual_check"
    with pytest.raises(ValueError):
        resolve(tasks()[0]["id"], "submitted")


def test_crash_blocks_retry_and_concurrent_resolution():
    key = ("toutiao", "a", "key")
    with pytest.raises(TimeoutError):
        with submission(key, "title"):
            with pytest.raises(RuntimeError):
                resolve(tasks()[0]["id"], "failed")
            raise TimeoutError
    with pytest.raises(RuntimeError):
        with submission(key, "title"):
            pytest.fail("unexpected retry")
    resolve(tasks()[0]["id"], "failed")
    with submission(key, "title") as finish:
        finish("submitted")
    assert tasks()[0]["status"] == "submitted"


def test_wait_requires_publication(tmp_path):
    old = status.now_cn() - timedelta(hours=73)
    for mode in ("submitted", "publish"):
        status.mark_toutiao_published(tmp_path, title="title", mode=mode, when=old)
        assert not status.check_first_publish_wait(tmp_path)[0]
    status.mark_toutiao_published(tmp_path, title="title", mode="manual", when=old)
    assert status.check_first_publish_wait(tmp_path)[0]
    status.mark_toutiao_published(tmp_path, title="title", mode="manual")
    assert not status.check_first_publish_wait(tmp_path)[0]


def test_toutiao_timeout_single_click():
    pub = MagicMock()
    pub._await_publish_outcome.return_value = "confirmed"
    pub._looks_published_or_left_editor.return_value = False
    pub._publish_success_toast.return_value = False
    with pytest.raises(RuntimeError):
        ToutiaoPublisher._publish_article(pub, MagicMock())
    pub._click_publish_entry.assert_called_once()


def test_bjh_duplicate_even_with_force(tmp_path, monkeypatch):
    cfg = MagicMock()
    cfg.baijiahao.app_id = "app"
    cfg.baijiahao.app_token = "mock"
    cfg.baijiahao.origin_url_template = ""
    content = tmp_path / "article.md"
    content.write_text("content")
    bundle = NS(root_dir=tmp_path, title="百家号文章查重测试", has_long=True, content_file=content,
                content_format="markdown", cover_images=[])
    monkeypatch.setattr(bjh, "load_article_dir", lambda *a, **kw: bundle)
    http = MagicMock()
    monkeypatch.setattr(bjh.httpx, "Client", http)
    post = http.return_value.__enter__.return_value.post
    post.return_value.json.return_value = {"errno": 0, "data": {"article_id": "abc"}}
    bjh.publish_article_dir(tmp_path, force=True, cfg=cfg)
    assert not status.load_status(tmp_path).baijiahao.published_at
    with pytest.raises(RuntimeError):
        bjh.publish_article_dir(tmp_path, force=True, cfg=cfg)
    post.assert_called_once()


def test_wechat_partial_resume_and_count_timeout(monkeypatch, tmp_path):
    img = tmp_path / "image.jpg"
    img.write_bytes(b"test" * 32)
    article = NS(title="title", body_text="简介：摘要\n\ntext", local_images=[], directory=tmp_path,
                 content_format="markdown", cover_image=img)
    picture = NS(title="picture", body_text="body", images=[img])
    pkg = NS(article=article, tietu=picture, package_root=tmp_path)
    monkeypatch.setattr(draft, "load_material_package", lambda *a: pkg)
    client = MagicMock()
    client.credentials.app_id = "id"
    client.draft_count.side_effect = TimeoutError
    client.upload_permanent_image.return_value = "thumb"
    client.draft_add_news.return_value = "article"
    client.draft_add_newspic.side_effect = [WeChatAPIError(40001, "error"), "pic"]
    for expected in (False, True, True):
        result = draft.create_drafts_from_package(client, tmp_path, cfg=draft.AppConfig())
        assert result.article.media_id == "article"
        assert result.ok == expected
        assert result.draft_count is None
    client.draft_add_news.assert_called_once()
    assert client.draft_add_newspic.call_count == 2


def setup_batch(module, monkeypatch, tmp_path):
    args = NS(date=DATE, account="deve", confirm_token=None, yes=True,
              dry_run=False, continue_on_error=False)
    cfg = MagicMock(state_dir=tmp_path)
    pack = NS(post_id="p", title="title", ok=True, publish_mode="schedule",
              body="text", tags=[], images=[], warnings=[], verify={})
    sched = NS(scheduled_at=datetime.now(xhs.BJ), warnings=[])
    for name in ["save_preview_report", "_prepare_batch"]:
        monkeypatch.setattr(module, name, MagicMock())
    if module == xhs:
        for name in ["BrowserSession", "check_login", "RunLogger", "count_by_title",
                     "post_own_comment", "verify_note", "publish_one", "render_preview_table",
                     "write_result_report", "_register_comment_os_jobs", "_batch_has_errors"]:
            monkeypatch.setattr(module, name, MagicMock())
        module._batch_has_errors.return_value = False
        module._prepare_batch.return_value = ([pack], [sched], "token", None)
        module.write_result_report.return_value = ("md", "json")
    else:
        for name in ["launch_browser", "build_preview_table", "make_confirm_token",
                     "create_run_logger", "validate_schedule_window", "save_result_report"]:
            monkeypatch.setattr(module, name, MagicMock())
        for name in ["ensure_logged_in", "publish_one"]:
            monkeypatch.setattr(module, name, AsyncMock())
        module.make_confirm_token.return_value = "token"
        module.validate_schedule_window.return_value = (True, "")
        module._prepare_batch.return_value = ("deve", [pack], [sched])
        module.save_result_report.return_value = ("md", "json")
    return cfg, args


def test_douyin_unresolved_not_reset(monkeypatch, tmp_path):
    cfg, args = setup_batch(dy, monkeypatch, tmp_path)
    batch = ds.BatchState(DATE, "deve")
    batch.upsert(ds.PostState("p", status="needs_manual_check"))
    ds.save_state(tmp_path, batch)
    # All awaited collaborators are synchronous mocks. No network event loop is needed.
    with pytest.raises(StopIteration) as done:
        dy._async_publish(args, cfg).send(None)
    assert done.value.value == dy.EXIT_PUBLISH
    dy.publish_one.assert_not_awaited()
    assert ds.load_state(tmp_path, DATE).get("p").status == "needs_manual_check"


def test_xhs_dry_run_existing_no_comment(monkeypatch, tmp_path):
    cfg, args = setup_batch(xhs, monkeypatch, tmp_path)
    args.dry_run = True
    xhs.count_by_title.return_value = 1
    xhs.verify_note.return_value = MagicMock(status="verified", count=1, duplicate=False,
                                          page_status="已发布", ok=True)
    assert xhs.cmd_publish(cfg, args) == xhs.EXIT_OK
    xhs.post_own_comment.assert_not_called()
    xhs._register_comment_os_jobs.assert_not_called()
    assert not tasks()


def test_xhs_precheck_failure(monkeypatch, tmp_path):
    cfg, args = setup_batch(xhs, monkeypatch, tmp_path)
    xhs.count_by_title.side_effect = TimeoutError
    assert xhs.cmd_publish(cfg, args) == xhs.EXIT_PUBLISH
    xhs.publish_one.assert_not_called()


def test_xhs_interrupted_submit(monkeypatch, tmp_path):
    cfg, args = setup_batch(xhs, monkeypatch, tmp_path)
    xhs.count_by_title.return_value = 0

    def interrupted(*a, **kw):
        kw["before_submit"]()
        raise TimeoutError

    xhs.publish_one.side_effect = interrupted
    with pytest.raises(TimeoutError):
        xhs.cmd_publish(cfg, args)
    assert xhs.cmd_publish(cfg, args) == xhs.EXIT_PUBLISH
    xhs.publish_one.assert_called_once()


def test_job_account(tmp_path):
    jobs = schedule_comment_jobs(project_root=tmp_path, state_dir=tmp_path,
        content_date=DATE, items=[("p", "title", datetime.now(xhs.BJ))],
        register_os_task=False, account="other")
    script = next(tmp_path.rglob("*.cmd"))
    assert '--account "other"' in script.read_text(encoding="utf-8")
    assert jobs[0].task_name != f"xhs-comment-{DATE}-p"

@pytest.mark.parametrize("module", [ds, xs])
def test_missing_json_restored_from_db(module, tmp_path):
    batch = module.BatchState(DATE, "deve")
    batch.posts["p"] = module.PostState("p", status="submitted")
    path = module.save_state(tmp_path, batch)
    path.unlink()
    assert module.load_state(tmp_path, DATE).posts["p"].status == "submitted"


def test_dispatch_failed_only(monkeypatch, tmp_path):
    import main
    launch = MagicMock(return_value=0)
    monkeypatch.setattr(main, "launch", launch)
    batch = ds.BatchState(DATE, "deve")
    batch.posts["p"] = ds.PostState("p", status="needs_manual_check")
    ds.save_state(tmp_path, batch)
    task = str(tasks()[0]["id"])
    with pytest.raises(ValueError):
        main.main(["retry", task])
    launch.assert_not_called()
    main.main(["resolve", task, "failed", "--confirmed"])
    assert main.main(["retry", task]) == 0
    launch.assert_called_once_with("douyin", ["publish", "--date", DATE, "--account", "deve", "--posts", "p"])
    with database() as db:
        assert [r[0] for r in db.execute("SELECT status FROM events ORDER BY id")] == [
            "needs_manual_check", "failed"]


def test_wechat_uncertain_never_resends(tmp_path):
    img = tmp_path / "cover.png"
    img.write_bytes(b"test")
    bundle = NS(title="title", body_text="text", images=[img])
    client = MagicMock()
    client.credentials.app_id = "id"
    client.draft_add_newspic.side_effect = TimeoutError
    with pytest.raises(TimeoutError):
        draft.create_tietu_draft(client, bundle)
    assert not draft.create_tietu_draft(client, bundle).ok
    resolve(tasks()[0]["id"], "submitted", "confirmed-id")
    assert draft.create_tietu_draft(client, bundle).media_id == "confirmed-id"
    client.draft_add_newspic.assert_called_once()


def test_schedule_cancel_and_registration_failure(tmp_path, monkeypatch):
    cfg, args = setup_batch(xhs, monkeypatch, tmp_path)
    args.delay_minutes = 5
    args.posts = None
    job = NS(post_id="p", status="failed", run_at="2026-12-14T12:00:00+08:00",
             task_name="test-task", message="mock")
    xhs._register_comment_os_jobs.return_value = [job]
    assert xhs.cmd_schedule_comments(cfg, args) == xhs.EXIT_PUBLISH
    assert xs.load_state(tmp_path, DATE).get("p").comment_status == "registration_failed"
    job.status = "registered"
    assert xhs.cmd_schedule_comments(cfg, args) == xhs.EXIT_OK
    assert xs.load_state(tmp_path, DATE).get("p").comment_status == "pending"
    monkeypatch.setattr(xhs, "unschedule_comment_jobs", lambda *a: [("p", True, "mock")])
    assert xhs.cmd_unschedule_comments(cfg, args) == xhs.EXIT_OK
    assert xs.load_state(tmp_path, DATE).get("p").comment_status == "cancelled"


@pytest.mark.parametrize("module", [ds, xs])
def test_duplicate_content_under_new_id(module, tmp_path, monkeypatch):
    cli = dy if module == ds else xhs
    cfg, args = setup_batch(cli, monkeypatch, tmp_path)
    batch = module.BatchState(DATE, "deve")
    st = module.PostState("old", status="submitted")
    st.content_hash = cli.pack_hash(NS(images=[], tags=[], title="title", body="text"))
    batch.posts["old"] = st
    module.save_state(tmp_path, batch)
    if cli == xhs:
        assert cli.cmd_publish(cfg, args) == cli.EXIT_PUBLISH
    else:
        with pytest.raises(StopIteration) as done:
            cli._async_publish(args, cfg).send(None)
        assert done.value.value == cli.EXIT_PUBLISH
    cli.publish_one.assert_not_called()
    assert module.load_state(tmp_path, DATE).get("p").status == "needs_manual_check"


def test_xhs_paused():
    import main
    assert "xhs" not in main.TOOLS
    assert xhs.main(["publish", "--yes"]) == 2
    with pytest.raises(ValueError):
        main.launch("xhs", ["comment"])
