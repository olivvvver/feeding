"""M2 回归测试：记录（喂奶 / 睡眠 / 排泄）、健康（生长 / 疫苗 / 用药），提醒与撤销。"""

from __future__ import annotations

import json
import re
from datetime import date, datetime, timedelta
from zoneinfo import ZoneInfo

import pytest

from app import create_app
from app.db import connect

SH = ZoneInfo("Asia/Shanghai")


@pytest.fixture()
def app(tmp_path, monkeypatch):
    """每个测试用独立临时数据目录，关闭后台备份线程。"""
    monkeypatch.setenv("FEEDING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FEEDING_DISABLE_BACKUP", "1")
    application = create_app({"TESTING": True, "SECRET_KEY": "test-secret", "SESSION_COOKIE_SECURE": False})
    yield application


@pytest.fixture()
def client(app):
    return app.test_client()


def csrf_of(html: str) -> str:
    """从页面里取 CSRF token（隐藏字段或 meta 标签）。"""
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
    assert m, "页面里应该有 csrf token"
    return m.group(1)


def setup_and_login(client):
    """走一遍首次设置口令流程，返回已登录的 client。"""
    html = client.get("/setup").get_data(as_text=True)
    token = csrf_of(html)
    resp = client.post("/setup", data={"csrf_token": token, "passcode": "123456", "confirm": "123456"})
    assert resp.status_code == 302
    return client


def token_of(client, path="/") -> str:
    """取当前页面 CSRF token。"""
    return csrf_of(client.get(path).get_data(as_text=True))


def local_now() -> str:
    """当前上海本地时间 → 表单用 YYYY-MM-DDTHH:MM。"""
    return datetime.now(SH).strftime("%Y-%m-%dT%H:%M")


def db_of(app):
    """测试直连数据库。"""
    return connect(app.config["DB_PATH"])


# ------------------------------------------------------------
# 页面骨架
# ------------------------------------------------------------
def test_record_page_loads_with_empty_state_and_four_tabs(client):
    setup_and_login(client)
    html = client.get("/").get_data(as_text=True)
    assert "小宝宝，你好" in html and "设置宝宝出生日期" in html
    assert "时间线" in html and "0 项" in html and "今天还没有记录" in html
    # 时间线面板：日期切换在面板头部 + 类型筛选胶囊（默认全部）
    assert 'id="tlPanel"' in html and 'id="dateBtn"' in html and 'aria-label="前一天"' in html
    for label, key in (("全部", "all"), ("喂养", "feed"), ("睡眠", "sleep"), ("尿布", "diaper"), ("用药", "med"), ("体温", "temp")):
        assert f'data-filter="{key}"' in html and f'>{label}<' in html
    assert 'id="btnBackfill"' in html
    assert "喂奶" in html and "sleepLabel" in html and "混合" in html
    # 尿布弹层改版（2027-01-01）：大按钮 + 独立弹层（状态 / 颜色 / 是否使用 / 纸尿裤 / 事件）
    assert 'id="btnDiaper"' in html and 'id="diaperDialog"' in html and 'id="dpStatusSeg"' in html
    # 底部四个 tab：记录 / 清单 / 健康 / 统计
    for label in ("记录", "清单", "健康", "统计"):
        assert f">{label}" in html
    stats_html = client.get("/stats").get_data(as_text=True)
    assert "纸尿裤" in stats_html and "囤货入库" in stats_html and "库存校准" in stats_html


def test_health_pages_render(client):
    setup_and_login(client)
    for view in ("growth", "vax", "med", "temp"):
        r = client.get(f"/health?view={view}")
        assert r.status_code == 200
    html = client.get("/health?view=vax").get_data(as_text=True)
    assert "还没设置宝宝出生日期" in html
    html = client.get("/health?view=growth").get_data(as_text=True)
    assert "至少两次测量后显示曲线" in html


def test_versioned_static_asset_is_immutable(client):
    """带版本号的 JS/CSS 使用长期缓存，页面引用同一版本号。"""
    version = client.application.config["ASSET_VERSION"]
    r = client.get(f"/static/app.js?v={version}")
    assert r.status_code == 200
    assert "immutable" in r.headers["Cache-Control"]
    assert f"app.js?v={version}" in client.get("/setup").get_data(as_text=True)


def test_ajax_field_error_keeps_dialog_and_field(client):
    """清单名称为空时返回字段级 JSON 错误，供前端留在弹窗内提示。"""
    setup_and_login(client)
    token = token_of(client)
    r = client.post(
        "/lists",
        data={"csrf_token": token, "name": "", "kind": "todo"},
        headers={"X-Requested-With": "fetch"},
    )
    assert r.status_code == 400
    data = r.get_json()
    assert data["ok"] is False
    assert data["field_errors"][0]["dialog"] == "newListDialog"
    assert data["field_errors"][0]["field"] == "nlName"


# ------------------------------------------------------------
# 喂奶
# ------------------------------------------------------------
def test_feed_create_shows_on_timeline_and_undo(client, app):
    setup_and_login(client)
    token = token_of(client)
    now = local_now()
    r = client.post(
        "/records/feed",
        data={"csrf_token": token, "type": "formula", "amount_ml": "120", "time": now, "note": "夜奶", "record_by": "爸爸", "next": "/"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 奶粉 120 ml" in html
    assert "奶粉 120 ml" in html and "夜奶" in html
    assert "奶量" in html and "120" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM feed_logs").fetchone()
    assert row["type"] == "formula" and row["amount_ml"] == 120 and row["record_by"] == "爸爸"
    db.close()
    # 撤销后记录消失
    r = client.post("/records/undo", data={"csrf_token": token}, follow_redirects=True)
    assert "已撤销" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM feed_logs").fetchone()["n"] == 0
    db.close()


def test_feed_night_tag_auto_by_local_time(client, app):
    """夜奶标签按上海本地 00:00–06:00 自动推导，改时间后同步。"""
    setup_and_login(client)
    token = token_of(client)
    day = datetime.now(SH).date().isoformat()

    def add_feed(hhmm, amount="100"):
        return client.post(
            "/records/feed",
            data={"csrf_token": token, "type": "formula", "amount_ml": amount, "time": f"{day}T{hhmm}", "record_by": "爸爸", "next": "/"},
            follow_redirects=True,
        ).get_data(as_text=True)

    # 00:00 与 05:59 都算夜奶，06:00 与白天不算
    assert "已记录 · 夜奶" in add_feed("00:00")
    assert "已记录 · 夜奶" in add_feed("05:59")
    assert "已记录 · 夜奶" not in add_feed("06:00")
    assert "已记录 · 夜奶" not in add_feed("14:30")

    html = client.get("/").get_data(as_text=True)
    assert html.count("data-night-tag") == 2

    # 把 06:00 那条改到 02:00 → 自动变成夜奶
    from app.records import _parse_local, _to_utc_iso

    db = db_of(app)
    rid = db.execute("SELECT id FROM feed_logs WHERE time = ?", (_to_utc_iso(_parse_local(f"{day}T06:00")),)).fetchone()["id"]
    db.close()
    r = client.post(
        f"/records/feed/{rid}",
        data={"csrf_token": token, "type": "formula", "amount_ml": "100", "time": f"{day}T02:00", "record_by": "爸爸"},
        follow_redirects=True,
    )
    assert "已更新 · 夜奶" in r.get_data(as_text=True)
    assert client.get("/").get_data(as_text=True).count("data-night-tag") == 3


def test_feed_ajax_form_returns_json_and_validation_error(client, app):
    """fetch 表单一次 POST 即返回 JSON 成功/错误，不再依赖 302 整页跳转。"""
    setup_and_login(client)
    token = token_of(client)
    headers = {"X-Requested-With": "fetch"}
    r = client.post(
        "/records/feed",
        data={"csrf_token": token, "type": "formula", "amount_ml": "120", "time": local_now(), "record_by": "爸爸", "next": "/"},
        headers=headers,
    )
    assert r.status_code == 200
    assert r.is_json
    data = r.get_json()
    assert data["ok"] is True and data["redirect"] == "/" and data["undo"] is True
    assert "已记录" in data["message"]
    assert "Location" not in r.headers

    r = client.post(
        "/records/feed",
        data={"csrf_token": token, "type": "juice", "amount_ml": "90", "time": local_now()},
        headers=headers,
    )
    assert r.status_code == 400
    assert r.get_json()["ok"] is False
    assert "喂奶类型不对" in r.get_json()["message"]


def test_feed_edit_and_delete_and_validation(client, app):
    setup_and_login(client)
    token = token_of(client)
    client.post("/records/feed", data={"csrf_token": token, "type": "breast_milk", "amount_ml": "90", "time": local_now(), "record_by": "妈妈"})
    db = db_of(app)
    rid = db.execute("SELECT id FROM feed_logs").fetchone()["id"]
    db.close()
    r = client.post(
        f"/records/feed/{rid}",
        data={"csrf_token": token, "type": "formula", "amount_ml": "150", "time": local_now(), "note": "改", "record_by": "爸爸"},
        follow_redirects=True,
    )
    assert "已更新 · 奶粉 150 ml" in r.get_data(as_text=True)
    db = db_of(app)
    row = db.execute("SELECT * FROM feed_logs WHERE id = ?", (rid,)).fetchone()
    assert row["type"] == "formula" and row["amount_ml"] == 150
    db.close()
    # 非法类型 / 奶量被拒绝
    r = client.post("/records/feed", data={"csrf_token": token, "type": "juice", "amount_ml": "90", "time": local_now()}, follow_redirects=True)
    assert "喂奶类型不对" in r.get_data(as_text=True)
    r = client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "abc", "time": local_now()}, follow_redirects=True)
    assert "奶量不对" in r.get_data(as_text=True)
    r = client.post(f"/records/feed/{rid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除喂奶记录" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM feed_logs").fetchone()["n"] == 0
    db.close()


# ------------------------------------------------------------
# 睡眠
# ------------------------------------------------------------
def test_sleep_toggle_and_manual_records(client, app):
    setup_and_login(client)
    token = token_of(client)
    r = client.post("/records/sleep/start", data={"csrf_token": token, "record_by": "妈妈", "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "开始计时" in html and "正在睡" in html
    # 进行中的睡眠只出现在按钮 + 顶部「正在睡…」两处，不在时间线里重复
    assert html.count("正在睡") == 2
    db = db_of(app)
    row = db.execute("SELECT * FROM sleep_sessions").fetchone()
    assert row["end_at"] is None and row["record_by"] == "妈妈"
    db.close()
    r = client.post("/records/sleep/stop", data={"csrf_token": token, "record_by": "妈妈", "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已记录 · 睡眠" in html
    assert "上次睡醒" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM sleep_sessions").fetchone()
    assert row["end_at"] is not None
    db.close()
    # 撤销结束 → 回到进行中
    r = client.post("/records/undo", data={"csrf_token": token}, follow_redirects=True)
    assert "正在睡" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT end_at FROM sleep_sessions").fetchone()["end_at"] is None
    db.close()

    # 手动补录（跨午夜按次日算）
    start = datetime.now(SH).replace(hour=23, minute=30, second=0, microsecond=0) - timedelta(days=1)
    end = start.replace(hour=1, minute=0) + timedelta(days=1)
    r = client.post(
        "/records/sleep",
        data={"csrf_token": token, "start": start.strftime("%Y-%m-%dT%H:%M"), "end": end.strftime("%Y-%m-%dT%H:%M"), "note": "夜觉", "record_by": "爸爸", "next": "/"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 睡眠 1 小时 30 分" in html and "夜觉" in html
    # 结束时间等于开始 → 报错
    r = client.post(
        "/records/sleep",
        data={"csrf_token": token, "start": "2026-12-20T10:00", "end": "2026-12-20T10:00"},
        follow_redirects=True,
    )
    assert "结束时间要晚于开始时间" in r.get_data(as_text=True)


# ------------------------------------------------------------
# 排泄
# ------------------------------------------------------------
def test_diaper_quick_create_edit_delete(client, app):
    setup_and_login(client)
    token = token_of(client)
    # 快记：只带状态 + 时间 → 默认使用了、正常、已扣 1 片
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "record_by": "奶奶", "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已记录 · 小便 · 湿 · 已扣 1 片" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM diaper_logs").fetchone()
    assert row["status"] == "wet" and row["color"] == "normal" and row["used_diaper"] == 1 and row["record_by"] == "奶奶"
    rid = row["id"]
    assert db.execute("SELECT pieces FROM diaper_events WHERE diaper_log_id = ?", (rid,)).fetchone()["pieces"] == -1
    db.close()
    # 编辑成大便（脏）+ 性状 / 内容物 / 事件
    r = client.post(
        f"/records/diaper/{rid}",
        data={"csrf_token": token, "status": "dirty", "time": local_now(), "color": "brown_yellow", "consistency": "thick",
              "contents": "curd,mucus", "used": "1", "events": "leak_poop", "note": "有点稀", "record_by": "妈妈"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已更新 · 大便 · 脏 · 已扣 1 片" in html and "棕黄" in html and "粘稠" in html and "奶瓣、粘液" in html and "漏便" in html and "有点稀" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM diaper_logs WHERE id = ?", (rid,)).fetchone()
    assert row["status"] == "dirty" and row["color"] == "brown_yellow" and row["consistency"] == "thick"
    assert row["contents"] == "curd,mucus" and row["events"] == "leak_poop"
    # 改成小便（湿）：性状 / 内容物清空
    client.post(
        f"/records/diaper/{rid}",
        data={"csrf_token": token, "status": "wet", "time": local_now(), "consistency": "thick", "contents": "curd", "used": "1", "events": "leak_piss", "record_by": "妈妈"},
    )
    db = db_of(app)
    row = db.execute("SELECT * FROM diaper_logs WHERE id = ?", (rid,)).fetchone()
    assert row["status"] == "wet" and row["consistency"] == "" and row["contents"] == "" and row["events"] == "leak_piss"
    db.close()
    r = client.post(f"/records/diaper/{rid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除尿布记录" in r.get_data(as_text=True)


# ------------------------------------------------------------
# 历史日期视图
# ------------------------------------------------------------
def test_history_view_shows_day_summary_and_hides_inputs(client, app):
    setup_and_login(client)
    token = token_of(client)
    yesterday = (datetime.now(SH) - timedelta(days=1)).date()
    db = db_of(app)
    db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, note, record_by, created_at, updated_at) VALUES (?, 'bottle', 'breast_milk', 70, '', '妈妈', '', '')",
        (f"{yesterday.isoformat()}T02:00:00Z",),
    )
    db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, note, record_by, created_at, updated_at) VALUES (?, 'bottle', 'formula', 80, '', '爸爸', '', '')",
        (f"{yesterday.isoformat()}T05:00:00Z",),
    )
    db.execute(
        "INSERT INTO sleep_sessions (start_at, end_at, note, record_by, created_at, updated_at) VALUES (?, ?, '', '妈妈', '', '')",
        (f"{yesterday.isoformat()}T01:00:00Z", f"{yesterday.isoformat()}T03:00:00Z"),
    )
    db.execute(
        "INSERT INTO diaper_logs (time, status, color, consistency, contents, used_diaper, events, note, record_by, created_at, updated_at) "
        "VALUES (?, 'dirty', 'golden', 'soft_strip', '', 1, '', '', '奶奶', '', '')",
        (f"{yesterday.isoformat()}T04:00:00Z",),
    )
    db.commit()
    db.close()

    html = client.get(f"/?date={yesterday.isoformat()}").get_data(as_text=True)
    assert "母乳 70 ml · 奶粉 80 ml" in html and "150" in html
    assert "当日睡眠" in html and "2 小时" in html
    assert "尿布 1 片 · 小便 0 · 大便 1" in html
    # 日期切换下移到时间线面板：前一天 / 后一天箭头 + 当前日期胶囊
    assert 'id="tlPanel"' in html and 'aria-label="前一天"' in html and 'aria-label="后一天"' in html
    assert 'id="dateBtn"' in html and 'id="histBar"' not in html
    assert 'class="date-btn"' not in html
    # 历史视图隐藏大按钮与补录
    assert 'id="btnFeed"' not in html and 'id="btnBackfill"' not in html
    # 未来日期被夹回今天
    future = (datetime.now(SH) + timedelta(days=3)).date().isoformat()
    html = client.get(f"/?date={future}").get_data(as_text=True)
    assert 'id="tlPanel"' in html and 'id="tlCount"' in html


# ------------------------------------------------------------
# 生长
# ------------------------------------------------------------
def test_growth_crud_and_chart(client, app):
    setup_and_login(client)
    token = token_of(client)
    r = client.post(
        "/records/growth",
        data={"csrf_token": token, "date": "2026-11-08", "weight_kg": "3.3", "height_cm": "50", "head_cm": "34", "note": "出生", "record_by": "爸爸", "next": "/health?view=growth"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录测量" in html
    assert "3.3" in html and "最新测量" in html
    assert "至少两次测量后显示曲线" in html
    client.post(
        "/records/growth",
        data={"csrf_token": token, "date": "2026-12-05", "weight_kg": "4.4", "height_cm": "55.5", "head_cm": "37.2", "record_by": "妈妈"},
    )
    html = client.get("/health?view=growth").get_data(as_text=True)
    assert "至少两次测量后显示曲线" not in html
    assert "ch-line" in html and "4.4 kg" in html
    # 一个值都没填被拒绝
    r = client.post("/records/growth", data={"csrf_token": token, "date": "2026-12-06", "weight_kg": "", "height_cm": "", "head_cm": ""}, follow_redirects=True)
    assert "至少填一项" in r.get_data(as_text=True)
    db = db_of(app)
    rows = db.execute("SELECT * FROM growth_logs ORDER BY date").fetchall()
    assert len(rows) == 2
    rid = rows[1]["id"]
    db.close()
    r = client.post(
        f"/records/growth/{rid}",
        data={"csrf_token": token, "date": "2026-12-06", "weight_kg": "4.6", "height_cm": "56", "head_cm": "", "record_by": "妈妈"},
        follow_redirects=True,
    )
    assert "已更新测量" in r.get_data(as_text=True)
    r = client.post(f"/records/growth/{rid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除测量记录" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM growth_logs").fetchone()["n"] == 1
    db.close()


# ------------------------------------------------------------
# 体温
# ------------------------------------------------------------
def test_temp_crud_status_and_undo(client, app):
    setup_and_login(client)
    token = token_of(client)
    now = local_now()
    r = client.post(
        "/records/temp",
        data={"csrf_token": token, "time": now, "temp_c": "36.6", "method": "耳温", "note": "睡醒", "record_by": "妈妈", "next": "/health?view=temp"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 体温 36.6℃" in html
    assert "36.6" in html and "最新体温" in html and "正常" in html and "耳温" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM temp_logs").fetchone()
    assert row["temp_c"] == 36.6 and row["method"] == "耳温" and row["record_by"] == "妈妈"
    rid = row["id"]
    db.close()
    # 撤销后记录消失
    r = client.post("/records/undo", data={"csrf_token": token}, follow_redirects=True)
    assert "已撤销" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM temp_logs").fetchone()["n"] == 0
    db.close()

    # 发热状态 + 编辑 + 删除
    r = client.post(
        "/records/temp",
        data={"csrf_token": token, "time": now, "temp_c": "38.2", "method": "腋温", "record_by": "爸爸"},
        follow_redirects=True,
    )
    assert "发热" in r.get_data(as_text=True)
    db = db_of(app)
    rid = db.execute("SELECT id FROM temp_logs").fetchone()["id"]
    db.close()
    r = client.post(
        f"/records/temp/{rid}",
        data={"csrf_token": token, "time": now, "temp_c": "35.6", "method": "额温", "note": "复查", "record_by": "爸爸"},
        follow_redirects=True,
    )
    assert "已更新体温记录" in r.get_data(as_text=True)
    assert "偏低" in r.get_data(as_text=True) and "额温" in r.get_data(as_text=True)
    db = db_of(app)
    row = db.execute("SELECT * FROM temp_logs WHERE id = ?", (rid,)).fetchone()
    assert row["temp_c"] == 35.6 and row["method"] == "额温" and row["note"] == "复查"
    db.close()
    # 非法值被拒绝
    r = client.post("/records/temp", data={"csrf_token": token, "time": now, "temp_c": "45.0"}, follow_redirects=True)
    assert "体温不对" in r.get_data(as_text=True)
    r = client.post("/records/temp", data={"csrf_token": token, "time": now, "temp_c": ""}, follow_redirects=True)
    assert "请填写体温" in r.get_data(as_text=True)
    r = client.post(f"/records/temp/{rid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除体温记录" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM temp_logs").fetchone()["n"] == 0
    db.close()


# ------------------------------------------------------------
# 宝宝生日 + 疫苗
# ------------------------------------------------------------
def test_birth_date_vax_plan_status_and_records(client, app):
    setup_and_login(client)
    token = token_of(client)
    birth = datetime.now(SH).date().isoformat()
    r = client.post("/settings/birth-date", data={"csrf_token": token, "birth_date": birth, "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已设置宝宝出生日期" in html
    assert "0 周 0 天" in html

    html = client.get("/health?view=vax").get_data(as_text=True)
    assert "已接种 0 / 22 剂" in html and "乙肝疫苗" in html and "今日" not in html
    # 当天出生：出生剂应种今天
    assert "今天" in html
    # 首页提醒条出现疫苗提醒（最多 2 条）
    html = client.get("/").get_data(as_text=True)
    assert "疫苗 · 乙肝疫苗 第 1 剂" in html and 'data-auto-open="1"' not in html
    # 点提醒进疫苗页自动打开弹层
    html = client.get("/health?view=vax&open=hepb1").get_data(as_text=True)
    assert 'data-auto-open="1"' in html

    # 记录规划内疫苗
    r = client.post(
        "/records/vaccine",
        data={"csrf_token": token, "item_id": "hepb1", "date": birth, "site": "市妇幼", "note": "", "record_by": "爸爸", "next": "/health?view=vax"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 乙肝疫苗 第 1 剂" in html and "已接种 1 / 22 剂" in html

    # 大地图：宝宝 6 月龄时乙肝第 3 剂已经逾期（直接改出生日期到 7 个月前）
    old_birth = (datetime.now(SH).date() - timedelta(days=210)).isoformat()
    client.post("/settings/birth-date", data={"csrf_token": token, "birth_date": old_birth})
    html = client.get("/health?view=vax").get_data(as_text=True)
    assert "逾期" in html
    db = db_of(app)
    rec = db.execute("SELECT * FROM vaccine_records WHERE item_id = 'hepb1'").fetchone()
    assert rec is not None
    db.close()
    # 同一剂再次提交 → 更新而不是新增
    client.post("/records/vaccine", data={"csrf_token": token, "item_id": "hepb1", "date": old_birth, "site": "社区医院", "record_by": "妈妈"})
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM vaccine_records WHERE item_id = 'hepb1'").fetchone()["n"] == 1
    assert db.execute("SELECT site FROM vaccine_records WHERE item_id = 'hepb1'").fetchone()["site"] == "社区医院"
    db.close()

    # 自选疫苗：新增 / 编辑 / 删除
    r = client.post(
        "/records/vaccine",
        data={"csrf_token": token, "name": "13 价肺炎疫苗", "dose_no": "2", "date": birth, "site": "", "note": "自费", "record_by": "爸爸", "next": "/health?view=vax"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 13 价肺炎疫苗 第 2 剂" in html
    db = db_of(app)
    rid = db.execute("SELECT id FROM vaccine_records WHERE item_id IS NULL").fetchone()["id"]
    db.close()
    r = client.post(
        f"/records/vaccine/{rid}",
        data={"csrf_token": token, "name": "13 价肺炎疫苗", "dose_no": "2", "date": birth, "site": "社区医院", "note": "自费", "record_by": "爸爸"},
        follow_redirects=True,
    )
    assert "已更新接种记录" in r.get_data(as_text=True)
    r = client.post(f"/records/vaccine/{rid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除接种记录" in r.get_data(as_text=True)

    # 清空出生日期
    r = client.post("/settings/birth-date", data={"csrf_token": token, "action": "clear", "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已清空宝宝出生日期" in html and "设置宝宝出生日期" in html


# ------------------------------------------------------------
# 用药 + 提醒
# ------------------------------------------------------------
def test_med_record_and_reminder_actions_with_undo(client, app):
    setup_and_login(client)
    token = token_of(client)
    r = client.post(
        "/records/med",
        data={
            "csrf_token": token, "drug": "维生素D3滴剂", "dose": "1 滴", "time": local_now(), "note": "",
            "reminder": "1", "interval_hours": "12", "record_by": "妈妈", "next": "/health?view=med",
        },
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "已记录 · 维生素D3滴剂 1 滴" in html
    db = db_of(app)
    med = db.execute("SELECT * FROM med_logs").fetchone()
    rem = db.execute("SELECT * FROM med_reminders").fetchone()
    assert med["drug"] == "维生素D3滴剂" and med["record_by"] == "妈妈"
    assert rem["interval_hours"] == 12 and rem["active"] == 1
    rid = rem["id"]
    med_id = med["id"]
    prev_next = rem["next_at"]
    db.close()

    # 首页提醒条出现用药提醒 + 已服按钮
    html = client.get("/").get_data(as_text=True)
    assert "用药/补剂 · 维生素D3滴剂 1 滴" in html and "已服" in html

    # 已服 → 生成一条记录 + 下次顺延
    r = client.post(f"/records/med-reminders/{rid}/take", data={"csrf_token": token, "record_by": "爸爸", "next": "/"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已服 · 维生素D3滴剂" in html
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM med_logs").fetchone()["n"] == 2
    assert db.execute("SELECT record_by FROM med_logs ORDER BY id DESC LIMIT 1").fetchone()["record_by"] == "爸爸"
    new_next = db.execute("SELECT next_at FROM med_reminders WHERE id = ?", (rid,)).fetchone()["next_at"]
    assert new_next > prev_next
    db.close()
    # 撤销已服 → 删除记录并恢复下次时间
    client.post("/records/undo", data={"csrf_token": token})
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM med_logs").fetchone()["n"] == 1
    assert db.execute("SELECT next_at FROM med_reminders WHERE id = ?", (rid,)).fetchone()["next_at"] == prev_next
    db.close()

    # 跳过这次 → 只顺延，不生成记录；撤销恢复
    client.post(f"/records/med-reminders/{rid}/skip", data={"csrf_token": token, "next": "/health?view=med"}, follow_redirects=True)
    db = db_of(app)
    skipped_next = db.execute("SELECT next_at FROM med_reminders WHERE id = ?", (rid,)).fetchone()["next_at"]
    assert skipped_next > prev_next
    assert db.execute("SELECT COUNT(*) AS n FROM med_logs").fetchone()["n"] == 1
    db.close()
    client.post("/records/undo", data={"csrf_token": token})
    db = db_of(app)
    assert db.execute("SELECT next_at FROM med_reminders WHERE id = ?", (rid,)).fetchone()["next_at"] == prev_next
    db.close()

    # 停止提醒 → active=0，首页提醒消失；撤销恢复
    r = client.post(f"/records/med-reminders/{rid}/stop", data={"csrf_token": token, "next": "/health?view=med"}, follow_redirects=True)
    assert "已停止提醒" in r.get_data(as_text=True)
    assert "用药/补剂 · 维生素D3滴剂" not in client.get("/").get_data(as_text=True)
    client.post("/records/undo", data={"csrf_token": token})
    db = db_of(app)
    assert db.execute("SELECT active FROM med_reminders WHERE id = ?", (rid,)).fetchone()["active"] == 1
    db.close()
    html = client.get("/health?view=med").get_data(as_text=True)
    assert "每 12 小时提醒" in html and "维生素D3滴剂" in html

    # 删除用药记录
    r = client.post(f"/records/med/{med_id}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除用药/补剂记录" in r.get_data(as_text=True)


# ------------------------------------------------------------
# 健康数据进入时间线
# ------------------------------------------------------------
def test_health_records_show_on_timeline(client, app):
    setup_and_login(client)
    token = token_of(client)
    now = local_now()
    today = datetime.now(SH).date().isoformat()
    client.post("/records/temp", data={"csrf_token": token, "time": now, "temp_c": "38.1", "method": "耳温", "note": "发烧", "record_by": "妈妈"})
    client.post("/records/growth", data={"csrf_token": token, "date": today, "weight_kg": "4.5", "record_by": "爸爸"})
    client.post("/records/vaccine", data={"csrf_token": token, "name": "13 价肺炎疫苗", "dose_no": "1", "date": today, "record_by": "爸爸"})

    html = client.get("/").get_data(as_text=True)
    assert "体温 38.1℃ · 耳温" in html and "发热" in html
    assert "生长测量 · 体重 4.5kg" in html
    assert "疫苗 · 13 价肺炎疫苗 第 1 剂" in html
    assert "3 项" in html
    # 时间线筛选用 data-tl-kind 标记类型：喂养 / 睡眠 / 尿布 / 用药 / 体温 / 生长 / 疫苗
    assert 'data-tl-kind="temp"' in html and 'data-tl-kind="growth"' in html and 'data-tl-kind="vax"' in html
    # 健康记录在时间线里改为点开编辑弹层，不再跳转健康页
    assert 'data-kind="temp"' in html and 'data-temp="38.1"' in html
    assert 'data-kind="growth"' in html and 'data-weight="4.5"' in html
    assert 'data-kind="vax"' in html and 'data-dose="1"' in html
    assert 'id="tempDialog"' in html and 'id="growthDialog"' in html and 'id="vaxDialog"' in html
    # 记录页与健康页共用弹层：体温的测量方式选项必须渲染出来（否则弹层里是空的）
    assert 'data-method="耳温"' in html and 'data-method="腋温"' in html and 'id="tMethodPills"' in html
    assert '<a class="tl-row tl-link" href="/health?view=temp"' not in html
    assert '<a class="tl-row tl-link" href="/health?view=growth"' not in html
    assert '<a class="tl-row tl-link" href="/health?view=vax"' not in html

    # 其他日期不串入
    other = (datetime.now(SH).date() - timedelta(days=1)).isoformat()
    html = client.get(f"/?date={other}").get_data(as_text=True)
    assert "体温 38.1℃" not in html and "生长测量 · 体重 4.5kg" not in html


# ------------------------------------------------------------
# 导出
# ------------------------------------------------------------
def test_exports_include_m2_records(client, app):
    setup_and_login(client)
    token = token_of(client)
    client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "100", "time": local_now(), "record_by": "爸爸"})
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "record_by": "妈妈"})
    client.post("/records/temp", data={"csrf_token": token, "time": local_now(), "temp_c": "36.8", "method": "耳温", "record_by": "爸爸"})

    data = json.loads(client.get("/export.json").get_data(as_text=True))
    assert data["version"] == 2
    assert len(data["feed_logs"]) == 1 and len(data["diaper_logs"]) == 1 and len(data["temp_logs"]) == 1
    for key in ("sleep_sessions", "growth_logs", "vaccine_records", "med_logs", "med_reminders", "baby"):
        assert key in data
    assert "passcode_hash" not in json.dumps(data, ensure_ascii=False)

    r = client.get("/export/records.csv")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert text.startswith("\ufeff")
    assert data["diaper_skus"] and data["diaper_events"]
    assert "喂奶" in text and "奶粉 100 ml" in text and "尿布" in text and "体温" in text and "36.8℃" in text


def test_home_actions_visibility_and_order(client):
    """首页模块设置：显隐与顺序保存后动作区按配置渲染。"""
    setup_and_login(client)
    token = token_of(client)
    html = client.get("/").get_data(as_text=True)
    assert 'id="setHomeActions"' in html and 'id="homeActionsDialog"' in html
    # 默认：五个模块全在
    for btn in ("btnFeed", "btnNursing", "btnSleep", "btnDiaper", "btnActivity"):
        assert f'id="{btn}"' in html

    # 调整顺序（母乳在最前）并隐藏「活动」
    resp = client.post(
        "/settings/home-actions",
        data={"csrf_token": token, "order": "nursing,feed,sleep,diaper,activity", "hidden": "activity", "next": "/"},
        follow_redirects=True,
    )
    html = resp.get_data(as_text=True)
    assert "首页模块已更新" in html
    assert 'id="btnActivity"' not in html  # 隐藏的活动按钮不渲染
    assert 'id="btnNursing"' in html and 'id="btnFeed"' in html
    assert html.index("btnNursing") < html.index("btnFeed")  # 顺序生效

    # 非法顺序（缺 key）被拒绝，配置保持不变
    resp = client.post(
        "/settings/home-actions",
        data={"csrf_token": token, "order": "feed,sleep", "hidden": "", "next": "/"},
        follow_redirects=True,
    )
    html = resp.get_data(as_text=True)
    assert "首页模块配置不完整" in html
    assert 'id="btnActivity"' not in html  # 原配置未被子请求覆盖
    # 设置弹层编辑器回显当前配置
    assert 'data-hidden="[&quot;activity&quot;]"' in html or '"activity"' in html
    # 今日小计格跟随同一份显隐与顺序配置（活动隐藏后剩四格）
    assert "grid-template-columns:repeat(4,1fr)" in html
    assert html.index("亲喂") < html.index("奶量")


def test_me_page_and_tabbar(client):
    """我的页：宝宝卡 + 清单 / 设置入口；底部 tab 为 记录/统计/健康/我的。"""
    setup_and_login(client)
    html = client.get("/me").get_data(as_text=True)
    assert 'id="meBaby"' in html and 'id="meSettings"' in html and "清单" in html
    # 设置入口通过我的页打开（顶部不再有齿轮按钮）
    assert 'id="settingsBtn"' not in html
    # 清单页高亮「我的」tab
    lists_html = client.get("/lists").get_data(as_text=True)
    assert "清单" in lists_html and "我的" in lists_html


def test_baby_name_greeting(client):
    """宝宝名字：在「我的」页宝宝信息弹层设置后首页问候语变「XX宝宝，你好」，历史日期也显示问候语。"""
    setup_and_login(client)
    token = token_of(client)
    html = client.get("/").get_data(as_text=True)
    # 名字编辑入口在宝宝信息弹层（生日 + 名字一起），设置弹层里不再有名字行
    assert "小宝宝，你好" in html and 'id="birthdayDialog"' in html and 'id="babyNameInput"' in html
    assert 'id="setBabyName"' not in html

    resp = client.post(
        "/settings/baby-profile",
        data={"csrf_token": token, "name": "小汤圆", "birth_date": "", "next": "/"},
        follow_redirects=True,
    )
    html = resp.get_data(as_text=True)
    assert "小汤圆宝宝，你好" in html

    # 历史日期视图：问候语常驻，日期只影响时间线内容
    yesterday = (datetime.now(SH) - timedelta(days=1)).strftime("%Y-%m-%d")
    html = client.get(f"/?date={yesterday}").get_data(as_text=True)
    assert "小汤圆宝宝，你好" in html and "时间线" in html

    # 清空名字 → 回到「小宝宝，你好」
    resp = client.post(
        "/settings/baby-profile",
        data={"csrf_token": token, "name": "", "birth_date": "", "next": "/"},
        follow_redirects=True,
    )
    assert "小宝宝，你好" in resp.get_data(as_text=True)


def test_baby_profile_save_from_me_page(client):
    """从「我的」页保存宝宝信息后应回到 /me（曾因缺 date import 500 不跳转）。"""
    setup_and_login(client)
    token = token_of(client, "/me")
    resp = client.post(
        "/settings/baby-profile",
        data={"csrf_token": token, "name": "小汤圆", "birth_date": "2027-02-24", "next": "/me"},
        follow_redirects=True,
    )
    html = resp.get_data(as_text=True)
    assert resp.status_code == 200 and 'id="page-me"' in html
    assert "小汤圆宝宝，你好" in html or "小汤圆" in html
