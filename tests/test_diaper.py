"""尿布记录改版 + 纸尿裤资产库（单库存 / 扣减 / 剩余天数 / 预警 / 旧表重建）回归测试。"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest

from app import create_app
from app.db import connect, init_db

SH = ZoneInfo("Asia/Shanghai")
SCHEMA_PATH = Path(__file__).resolve().parent.parent / "app" / "schema.sql"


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
    """从页面里取 CSRF token。"""
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(r'name="csrf-token"\s+content="([^"]+)"', html)
    assert m, "页面里应该有 csrf token"
    return m.group(1)


def setup_and_login(client):
    """走一遍首次设置口令流程，返回已登录的 client。"""
    html = client.get("/setup").get_data(as_text=True)
    client.post("/setup", data={"csrf_token": csrf_of(html), "passcode": "123456", "confirm": "123456"})
    return client


def token_of(client, path="/") -> str:
    """取当前页面 CSRF token。"""
    return csrf_of(client.get(path).get_data(as_text=True))


def local_dt(dt: datetime) -> str:
    """上海本地 datetime → 表单用 YYYY-MM-DDTHH:MM。"""
    return dt.strftime("%Y-%m-%dT%H:%M")


def local_now() -> str:
    """当前上海本地时间 → 表单用 YYYY-MM-DDTHH:MM。"""
    return local_dt(datetime.now(SH))


def db_of(app):
    """测试直连数据库。"""
    return connect(app.config["DB_PATH"])


def balance_of(app) -> int:
    """当前纸尿裤总余片（流水求和）。"""
    db = db_of(app)
    try:
        return int(db.execute("SELECT COALESCE(SUM(pieces), 0) AS n FROM diaper_events").fetchone()["n"])
    finally:
        db.close()


# ------------------------------------------------------------
# 扣减口径：使用了扣 1 片、未使用不扣；编辑 / 删除 / 撤销同步流水
# ------------------------------------------------------------
def test_diaper_used_deducts_and_unused_does_not(client, app):
    setup_and_login(client)
    token = token_of(client)
    now = local_now()

    # 使用了尿布：扣 1 片，记一条 consume 流水
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": now, "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert "已记录 · 小便 · 湿 · 已扣 1 片" in r.get_data(as_text=True)
    assert balance_of(app) == -1

    # 未使用尿布：不扣片，也不生成扣减流水
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "dirty", "time": now, "used": "0", "events": "leak_poop", "record_by": "爸爸"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已记录 · 大便 · 脏 · 未使用尿布" in html
    assert "未使用尿布" in html and 'class="tag-event"' not in html  # 未使用时事件不保存也不展示
    assert balance_of(app) == -1
    db = db_of(app)
    row = db.execute("SELECT * FROM diaper_logs WHERE used_diaper = 0").fetchone()
    assert row["status"] == "dirty" and row["color"] == "golden" and row["consistency"] == "soft_strip"
    assert row["events"] == ""  # 未使用时事件不保存
    unused_id = row["id"]
    db.close()

    # 编辑：未使用 → 使用了 = 补一条扣减
    r = client.post(f"/records/diaper/{unused_id}", data={"csrf_token": token, "status": "dirty", "time": now, "used": "1", "record_by": "爸爸"}, follow_redirects=True)
    assert "已更新 · 大便 · 脏 · 已扣 1 片" in r.get_data(as_text=True)
    assert balance_of(app) == -2

    # 编辑：使用了 → 未使用 = 删掉扣减流水（退回 1 片）
    client.post(f"/records/diaper/{unused_id}", data={"csrf_token": token, "status": "dirty", "time": now, "used": "0", "record_by": "爸爸"})
    assert balance_of(app) == -1

    # 删除使用了的那条：连带删流水，库存回到 0
    db = db_of(app)
    used_id = db.execute("SELECT id FROM diaper_logs WHERE used_diaper = 1").fetchone()["id"]
    db.close()
    r = client.post(f"/records/diaper/{used_id}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除尿布记录 · 已退回 1 片" in r.get_data(as_text=True)
    assert balance_of(app) == 0


def test_diaper_create_undo_restores_stock(client, app):
    setup_and_login(client)
    token = token_of(client)
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert balance_of(app) == -1
    r = client.post("/records/undo", data={"csrf_token": token}, follow_redirects=True)
    assert "已撤销" in r.get_data(as_text=True)
    assert balance_of(app) == 0
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM diaper_logs").fetchone()["n"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM diaper_events WHERE diaper_log_id IS NOT NULL").fetchone()["n"] == 0
    db.close()


def test_diaper_status_fields_and_summary(client, app):
    setup_and_login(client)
    token = token_of(client)
    now = local_now()

    # 混合：用便色 + 性状 + 内容物多选
    r = client.post(
        "/records/diaper",
        data={"csrf_token": token, "status": "mixed", "time": now, "color": "dark_red", "consistency": "egg_soup",
              "contents": "curd,blood,sour,not_a_key", "used": "1", "events": "leak_piss,leak_poop", "note": "偏红", "record_by": "妈妈"},
        follow_redirects=True,
    )
    html = r.get_data(as_text=True)
    assert "小便+大便 · 混合" in html and "暗红" in html and "蛋花汤样" in html
    assert "奶瓣、带血、酸臭" in html and "漏尿" in html and "漏便" in html
    db = db_of(app)
    row = db.execute("SELECT * FROM diaper_logs").fetchone()
    assert row["contents"] == "curd,blood,sour" and row["events"] == "leak_piss,leak_poop"
    db.close()

    # 今日小计：尿布片数只计使用了；湿 / 脏 按状态计全部记录
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": now, "used": "0", "record_by": "妈妈"})
    html = client.get("/").get_data(as_text=True)
    assert "尿布" in html  # 状态卡五格标签（「今日」已提取为角标）
    assert ">1 <small>片</small>" in html  # 只有那条「使用了」的计片
    assert "小便 2 · 大便 1" in html  # 混合同时算小便和大便 + 未使用的小便记录

    # 非法状态被拒绝
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "both", "time": now}, follow_redirects=True)
    assert "排泄状态不对" in r.get_data(as_text=True)


# ------------------------------------------------------------
# 纸尿裤资产：统计页、入库、校准、设置、日均与剩余天数、负库存与提醒
# ------------------------------------------------------------
def test_stats_page_renders_diaper_asset_and_operations(client, app):
    setup_and_login(client)
    html = client.get("/stats").get_data(as_text=True)
    assert "纸尿裤" in html and "囤货入库" in html and "库存校准" in html
    assert "可用天数 —" in html  # 样本不足 3 天
    db = db_of(app)
    sku = db.execute("SELECT * FROM diaper_skus").fetchone()
    assert sku and sku["name"] == "纸尿裤" and sku["low_days_threshold"] == 3
    assert sku["pack_price_cents"] is None and sku["pieces_per_pack"] == 0 and sku["price_cents"] is None
    db.close()


def test_intake_calibrate_settings_and_cost(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")

    # 囤货入库：2 包 × 60 片，每包 72 元 → 120 片，每片成本 1.20 元
    r = client.post(
        "/stats/diaper/1/intake",
        data={"csrf_token": token, "packs": "2", "pieces_per_pack": "60", "price": "72", "record_by": "妈妈"},
        follow_redirects=True,
    )
    assert "已入库 2 包 × 60 片 = 120 片" in r.get_data(as_text=True)
    assert balance_of(app) == 120
    db = db_of(app)
    event = db.execute("SELECT * FROM diaper_events ORDER BY id DESC LIMIT 1").fetchone()
    assert event["kind"] == "stock_in" and event["pieces"] == 120 and event["unit_price_cents"] == 120
    assert "2 包 × 60 片" in event["note"]
    sku = db.execute("SELECT * FROM diaper_skus").fetchone()
    assert sku["pieces_per_pack"] == 60 and sku["pack_price_cents"] == 7200 and sku["price_cents"] == 120
    db.close()

    # 记录一条「使用了」→ 扣 1 片，成本按当时每片成本累计
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert balance_of(app) == 119
    html = client.get("/stats").get_data(as_text=True)
    assert "119" in html and "¥72 / 包（约 ¥1.20 / 片）" in html
    db = db_of(app)
    consume = db.execute("SELECT * FROM diaper_events WHERE kind = 'consume' ORDER BY id DESC LIMIT 1").fetchone()
    assert consume["pieces"] == -1 and consume["unit_price_cents"] == 120 and consume["diaper_log_id"] is not None
    db.close()

    # 库存校准：改成 100 片 → 差额 -19 记入流水
    r = client.post("/stats/diaper/1/calibrate", data={"csrf_token": token, "pieces": "100", "record_by": "爸爸"}, follow_redirects=True)
    assert "已校准 · 纸尿裤 总余 100 片" in r.get_data(as_text=True)
    assert balance_of(app) == 100
    db = db_of(app)
    cal = db.execute("SELECT * FROM diaper_events WHERE kind = 'calibrate' ORDER BY id DESC LIMIT 1").fetchone()
    assert cal["pieces"] == -19 and "校准 119 → 100" in cal["note"]
    # 校准相同值不产生流水
    n_before = db.execute("SELECT COUNT(*) AS n FROM diaper_events").fetchone()["n"]
    db.close()
    r = client.post("/stats/diaper/1/calibrate", data={"csrf_token": token, "pieces": "100"}, follow_redirects=True)
    assert "库存没有变化" in r.get_data(as_text=True)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM diaper_events").fetchone()["n"] == n_before
    db.close()

    # 设置：名称 / 每包片数 / 每包价（改价不影响历史流水每片成本）/ 预警天数
    r = client.post(
        "/stats/diaper/1/settings",
        data={"csrf_token": token, "name": "一级帮 S 码", "pieces_per_pack": "50", "price": "75", "low_days_threshold": "5"},
        follow_redirects=True,
    )
    assert "已保存 · 一级帮 S 码" in r.get_data(as_text=True)
    db = db_of(app)
    sku = db.execute("SELECT * FROM diaper_skus").fetchone()
    assert sku["name"] == "一级帮 S 码" and sku["pieces_per_pack"] == 50 and sku["pack_price_cents"] == 7500 and sku["price_cents"] == 150
    assert sku["low_days_threshold"] == 5
    old_consume = db.execute("SELECT unit_price_cents FROM diaper_events WHERE kind = 'consume'").fetchone()
    assert old_consume["unit_price_cents"] == 120  # 历史每片成本保留
    db.close()
    html = client.get("/stats").get_data(as_text=True)
    assert "一级帮 S 码" in html and "¥75 / 包（约 ¥1.50 / 片）" in html

    # 校验：每包片数必填；入库总片数不能超上限
    r = client.post("/stats/diaper/1/intake", data={"csrf_token": token, "packs": "1", "pieces_per_pack": "", "price": "75"}, follow_redirects=True)
    assert "请填写每包片数" in r.get_data(as_text=True)
    r = client.post("/stats/diaper/1/intake", data={"csrf_token": token, "packs": "99", "pieces_per_pack": "999", "price": ""}, follow_redirects=True)
    assert "一次入库不能超过" in r.get_data(as_text=True)
    assert balance_of(app) == 100


def test_remaining_days_uses_7_day_used_only_and_low_stock_reminder(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/diaper/1/intake", data={"csrf_token": token, "packs": "1", "pieces_per_pack": "100", "price": "100"}, follow_redirects=True)

    # 近 7 天：3 个不同日期共 7 条「使用了」记录 + 1 条未使用（不计入）
    now = datetime.now(SH)
    for i, days_ago in enumerate([0, 0, 1, 1, 2, 2, 2]):
        t = local_dt(now - timedelta(days=days_ago))
        client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": t, "used": "1", "record_by": "妈妈"})
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_dt(now), "used": "0", "record_by": "妈妈"})

    assert balance_of(app) == 93  # 100 - 7
    html = client.get("/stats").get_data(as_text=True)
    # 日均 = 7/7 = 1.0 片；剩余 93 / 1 = 约 93 天
    assert "日均 1 片" in html and "近 7 天已用 7 片" in html
    assert "约 93 天" in html
    assert "低于预警" not in html
    # 未到预警 → 首页没有纸尿裤提醒
    assert "纸尿裤 ·" not in client.get("/").get_data(as_text=True)

    # 校准到 3 片 → 3 / 1 = 3 天 ≤ 阈值 3 → 统计卡标红 + 首页提醒条
    client.post("/stats/diaper/1/calibrate", data={"csrf_token": token, "pieces": "3", "record_by": "妈妈"}, follow_redirects=True)
    html = client.get("/stats").get_data(as_text=True)
    assert 'class="asset-card diaper warn"' in html and "低于预警 3 天" in html
    home = client.get("/").get_data(as_text=True)
    assert "纸尿裤 · 还够约 3 天" in home and "余 3 片 · 低于预警 3 天" in home and 'href="/stats"' in home


def test_negative_stock_is_allowed_and_flagged(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    client.post("/records/diaper", data={"csrf_token": token, "status": "dirty", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert balance_of(app) == -2
    html = client.get("/stats").get_data(as_text=True)
    assert "库存不足 · 缺 2 片" in html and 'class="asset-card diaper warn"' in html
    home = client.get("/").get_data(as_text=True)
    assert "纸尿裤 · 缺 2 片" in home


# ------------------------------------------------------------
# 老库迁移：旧「排泄记录」表清空重建为尿布表，新资产表自动建好
# ------------------------------------------------------------
def test_old_diaper_table_is_cleared_and_rebuilt(tmp_path):
    db_path = tmp_path / "feeding.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE diaper_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            time TEXT NOT NULL,
            kind TEXT NOT NULL,
            amount TEXT NOT NULL DEFAULT '',
            consistency TEXT NOT NULL DEFAULT '',
            color TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            record_by TEXT NOT NULL,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        CREATE TABLE diaper_skus (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            name TEXT NOT NULL DEFAULT '纸尿裤',
            price_cents INTEGER,
            low_days_threshold INTEGER NOT NULL DEFAULT 3,
            active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute(
        "INSERT INTO diaper_logs (time, kind, amount, consistency, color, note, record_by, created_at, updated_at) "
        "VALUES ('2026-12-28T04:00:00Z', 'poop', '中', '糊状', '黄', '', '妈妈', '', '')"
    )
    conn.execute(
        "INSERT INTO diaper_skus (name, price_cents, low_days_threshold, active, created_at, updated_at) "
        "VALUES ('纸尿裤', 120, 3, 1, '', '')"
    )
    conn.commit()
    conn.close()

    init_db(db_path, SCHEMA_PATH)
    conn = connect(db_path)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(diaper_logs)")}
        assert {"status", "color", "consistency", "contents", "used_diaper", "events"} <= cols
        assert "kind" not in cols and "amount" not in cols
        # 旧排泄记录按拍板清空
        assert conn.execute("SELECT COUNT(*) AS n FROM diaper_logs").fetchone()["n"] == 0
        # 新表建好
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"diaper_skus", "diaper_events"} <= tables
        # 纸尿裤商品表补上「每包片数 / 每包价格」两列；旧的每片价没有换算依据置空
        sku_cols = {r["name"] for r in conn.execute("PRAGMA table_info(diaper_skus)")}
        assert {"pieces_per_pack", "pack_price_cents"} <= sku_cols
        sku = conn.execute("SELECT * FROM diaper_skus").fetchone()
        assert sku["pieces_per_pack"] == 0 and sku["pack_price_cents"] is None and sku["price_cents"] is None
    finally:
        conn.close()

    # 再次启动不会重复重建 / 报错
    init_db(db_path, SCHEMA_PATH)
    conn = connect(db_path)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(diaper_logs)")}
        assert "status" in cols
    finally:
        conn.close()
