"""资产库多商品（奶粉 / 纸尿裤）+ 默认扣减 + 转奶阶段 回归测试。"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime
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
    """走一遍首次设置口令流程。"""
    html = client.get("/setup").get_data(as_text=True)
    client.post("/setup", data={"csrf_token": csrf_of(html), "passcode": "123456", "confirm": "123456"})
    return client


def token_of(client, path="/") -> str:
    return csrf_of(client.get(path).get_data(as_text=True))


def local_now() -> str:
    return datetime.now(SH).strftime("%Y-%m-%dT%H:%M")


def db_of(app):
    return connect(app.config["DB_PATH"])


def latest_id(app, table, where=""):
    """取某表最新一行 id。"""
    db = db_of(app)
    try:
        sql = f"SELECT id FROM {table} {where} ORDER BY id DESC LIMIT 1"
        return db.execute(sql).fetchone()["id"]
    finally:
        db.close()


def milk_stock(app, pid):
    """返回某款奶粉 (当前开罐余量, 未开封罐数)。"""
    db = db_of(app)
    try:
        opened = db.execute(
            "SELECT remaining_grams FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
            (pid,),
        ).fetchone()
        sealed = db.execute(
            "SELECT COUNT(*) AS n FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (pid,)
        ).fetchone()["n"]
        return (float(opened["remaining_grams"]) if opened else None, int(sealed))
    finally:
        db.close()


def diaper_stock(app, sku_id):
    """某款纸尿裤当前余片。"""
    db = db_of(app)
    try:
        return int(
            db.execute("SELECT COALESCE(SUM(pieces), 0) AS n FROM diaper_events WHERE sku_id = ?", (sku_id,)).fetchone()["n"]
        )
    finally:
        db.close()


# ------------------------------------------------------------
# 奶粉：商品管理、默认扣减、按勺扣减、转奶阶段
# ------------------------------------------------------------
def test_milk_stage_pick_and_default_grams(client, app):
    """段位：只接受 1段/2段/3段（或留空），页面渲染为单选胶囊；每罐克数留空默认 800。"""
    setup_and_login(client)
    token = token_of(client, "/stats")
    html = client.get("/stats").get_data(as_text=True)
    assert "stage-pick" in html and 'data-stage="1段"' in html and 'data-stage="2段"' in html and 'data-stage="3段"' in html
    assert 'id="mnGrams" name="can_grams"' in html and 'value="800"' in html

    # 段位可不选；每罐克数留空 → 后端默认 800；罐数不填 → 默认 1 罐并直接入库
    client.post("/stats/milk/new", data={"csrf_token": token, "name": "奶粉无段位", "stage": "", "can_grams": "", "price": ""})
    # 带空格的「2 段」也归一；非法值（4段）丢弃为空
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "奶粉二段", "stage": "2 段", "can_grams": "900", "price": ""})
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "奶粉乱填", "stage": "4段", "can_grams": "850", "price": ""})
    db = db_of(app)
    rows = {r["name"]: r for r in db.execute("SELECT * FROM milk_products").fetchall()}
    assert rows["奶粉无段位"]["stage"] == "" and rows["奶粉无段位"]["can_grams"] == 800.0
    # 默认 1 罐入库：1 个未开封罐 + 1 条初始入库流水
    sealed = db.execute("SELECT COUNT(*) AS n FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (rows["奶粉无段位"]["id"],)).fetchone()["n"]
    assert sealed == 1
    ev = db.execute("SELECT * FROM milk_events WHERE product_id = ? ORDER BY id LIMIT 1", (rows["奶粉无段位"]["id"],)).fetchone()
    assert ev["kind"] == "stock_in" and ev["cans"] == 1 and ev["grams"] == 800.0 and "添加商品时入库 1 罐" in ev["note"]
    assert rows["奶粉二段"]["stage"] == "2段" and rows["奶粉二段"]["can_grams"] == 900.0
    assert rows["奶粉乱填"]["stage"] == "" and rows["奶粉乱填"]["can_grams"] == 850.0
    db.close()

    # 设置里改成 3段 / 每罐留空也回落 800
    pid = rows["奶粉二段"]["id"]
    client.post(f"/stats/milk/{pid}/settings", data={
        "csrf_token": token, "name": "奶粉二段", "stage": "3段", "can_grams": "", "price": "",
        "scoop_ml": "30", "scoop_grams": "4.5", "open_shelf_days": "28", "open_shelf_warn_days": "3",
        "low_can_threshold": "1", "low_days_threshold": "3",
    })
    db = db_of(app)
    row = db.execute("SELECT * FROM milk_products WHERE id = ?", (pid,)).fetchone()
    assert row["stage"] == "3段" and row["can_grams"] == 800.0
    db.close()


def test_milk_product_create_default_and_settings(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "爱他美 1 段", "stage": "1 段", "can_grams": "800", "price": "300"})
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "诺优能 2 段", "stage": "2 段", "can_grams": "900", "price": "260"})

    db = db_of(app)
    ps = db.execute("SELECT * FROM milk_products ORDER BY id").fetchall()
    assert [p["name"] for p in ps] == ["爱他美 1 段", "诺优能 2 段"]
    # 3.9 默认值：每勺 30ml / 4.5g、开罐 28 天、临期 3 天、剩罐 1、天数 3
    assert ps[0]["scoop_ml"] == 30 and ps[0]["scoop_grams"] == 4.5
    assert ps[0]["open_shelf_days"] == 28 and ps[0]["open_shelf_warn_days"] == 3
    assert ps[0]["low_can_threshold"] == 1 and ps[0]["low_days_threshold"] == 3
    # 第一篇添加的自动成为默认
    default_id = int(db.execute("SELECT value FROM settings WHERE key = 'default_milk_id'").fetchone()["value"])
    assert default_id == ps[0]["id"]
    pid = ps[0]["id"]
    db.close()

    html = client.get("/stats").get_data(as_text=True)
    assert "爱他美 1 段" in html and "诺优能 2 段" in html and "默认" in html and "还没有流水" in html

    # 改设置：冲调规则 / 阈值 / 价格
    r = client.post(
        f"/stats/milk/{pid}/settings",
        data={
            "csrf_token": token, "name": "爱他美 1 段", "stage": "1 段", "can_grams": "800", "price": "320",
            "scoop_ml": "30", "scoop_grams": "4.5", "open_shelf_days": "30", "open_shelf_warn_days": "5",
            "low_can_threshold": "2", "low_days_threshold": "7",
        },
        follow_redirects=True,
    )
    assert "已保存 · 爱他美 1 段" in r.get_data(as_text=True)
    db = db_of(app)
    p = db.execute("SELECT * FROM milk_products WHERE id = ?", (pid,)).fetchone()
    assert p["price_cents"] == 32000 and p["open_shelf_days"] == 30 and p["low_can_threshold"] == 2 and p["low_days_threshold"] == 7
    db.close()


def test_milk_deduction_ceil_edit_breast_delete_undo(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "爱他美 1 段", "stage": "1 段", "can_grams": "800", "price": "300"})
    pid = latest_id(app, "milk_products")
    # 入库 1 罐
    r = client.post(f"/stats/milk/{pid}/intake", data={"csrf_token": token, "cans": "1", "price": "300"}, follow_redirects=True)
    assert "已入库 1 罐" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (None, 1)

    # 非转奶阶段：配方奶 130 ml → ceil(130/30)=5 勺 = 22.5 g，自动开罐扣减
    r = client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "130", "time": local_now(), "record_by": "妈妈"}, follow_redirects=True)
    html = r.get_data(as_text=True)
    assert "已记录 · 奶粉 130 ml · 爱他美 1 段 扣 5 勺" in html
    assert milk_stock(app, pid) == (777.5, 0)
    db = db_of(app)
    feed = db.execute("SELECT * FROM feed_logs").fetchone()
    assert feed["milk_product_id"] == pid
    ev = db.execute("SELECT * FROM milk_events WHERE kind = 'consume'").fetchone()
    assert ev["scoops"] == 5 and ev["grams"] == 22.5 and ev["feed_log_id"] == feed["id"] and ev["cost_cents"] == 844
    fid = feed["id"]
    db.close()

    # 改奶量 130 → 90：3 勺 = 13.5 g（旧扣减退回再重扣）
    r = client.post(f"/records/feed/{fid}", data={"csrf_token": token, "type": "formula", "amount_ml": "90", "time": local_now(), "record_by": "妈妈"}, follow_redirects=True)
    assert "已更新 · 奶粉 90 ml · 爱他美 1 段 扣 3 勺" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (786.5, 0)

    # 改成母乳：退回全部扣减，记录不再关联奶粉
    r = client.post(f"/records/feed/{fid}", data={"csrf_token": token, "type": "breast_milk", "amount_ml": "90", "time": local_now(), "record_by": "妈妈"}, follow_redirects=True)
    assert "已更新 · 母乳 90 ml" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (800.0, 0)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM milk_events WHERE kind = 'consume'").fetchone()["n"] == 0
    assert db.execute("SELECT milk_product_id FROM feed_logs WHERE id = ?", (fid,)).fetchone()["milk_product_id"] is None
    db.close()

    # 改回奶粉 + 删除 → 退回扣减
    client.post(f"/records/feed/{fid}", data={"csrf_token": token, "type": "formula", "amount_ml": "60", "time": local_now(), "record_by": "妈妈"})
    assert milk_stock(app, pid) == (791.0, 0)  # 2 勺 = 9 g
    r = client.post(f"/records/feed/{fid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除喂奶记录 · 已退回奶粉扣减" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (800.0, 0)

    # 新建后撤销（undo）→ 退回扣减、商品流水删掉
    r = client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "60", "time": local_now(), "record_by": "妈妈"}, follow_redirects=True)
    assert "扣 2 勺" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (791.0, 0)
    r = client.post("/records/undo", data={"csrf_token": token}, follow_redirects=True)
    assert "已撤销" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (800.0, 0)
    db = db_of(app)
    assert db.execute("SELECT COUNT(*) AS n FROM feed_logs").fetchone()["n"] == 0
    db.close()


def test_transition_mode_selection_and_default_keeping(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "旧奶粉 A", "stage": "1 段", "can_grams": "800", "price": "300"})
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "新奶粉 B", "stage": "2 段", "can_grams": "800", "price": "320"})
    db = db_of(app)
    ids = [r["id"] for r in db.execute("SELECT id FROM milk_products ORDER BY id").fetchall()]
    pa, pb = ids
    db.close()
    # 入库两款各 1 罐
    client.post(f"/stats/milk/{pa}/intake", data={"csrf_token": token, "cans": "1", "price": "300"})
    client.post(f"/stats/milk/{pb}/intake", data={"csrf_token": token, "cans": "1", "price": "320"})

    # 平时：不传 milk_product_id，扣默认款 A
    client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "60", "time": local_now(), "record_by": "妈妈"})
    assert milk_stock(app, pa) == (791.0, 0) and milk_stock(app, pb) == (None, 1)

    # 开启转奶阶段
    r = client.post("/stats/asset-settings", data={"csrf_token": token, "transition": "1"}, follow_redirects=True)
    assert "已开启转奶阶段" in r.get_data(as_text=True)
    html = client.get("/").get_data(as_text=True)
    assert 'data-milk-transition="1"' in html and "旧奶粉 A" in html and "新奶粉 B" in html

    # 转奶阶段：选 B 记录 → 扣 B
    r = client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "90", "time": local_now(), "milk_product_id": str(pb), "record_by": "妈妈"}, follow_redirects=True)
    assert "新奶粉 B 扣 3 勺" in r.get_data(as_text=True)
    assert milk_stock(app, pa) == (791.0, 0) and milk_stock(app, pb) == (786.5, 0)

    # 平时也能正确切默认：把默认切到 B，关闭转奶阶段
    client.post("/stats/asset-settings", data={"csrf_token": token, "default_milk_id": str(pb)}, follow_redirects=True)
    client.post("/stats/asset-settings", data={"csrf_token": token, "transition": "0"}, follow_redirects=True)

    # 新建配方奶 → 扣默认 B
    client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "30", "time": local_now(), "record_by": "妈妈"})
    assert milk_stock(app, pb) == (782.0, 0)  # 1 勺 = 4.5 g

    # 编辑此前那条扣 A 的旧记录（平时不传商品）→ 保持原扣减商品 A，不迁到默认 B
    db = db_of(app)
    old_feed = db.execute("SELECT * FROM feed_logs WHERE milk_product_id = ? ORDER BY id LIMIT 1", (pa,)).fetchone()
    db.close()
    r = client.post(f"/records/feed/{old_feed['id']}", data={"csrf_token": token, "type": "formula", "amount_ml": "60", "time": local_now(), "note": "改备注"}, follow_redirects=True)
    assert "已更新 · 奶粉 60 ml" in r.get_data(as_text=True)
    assert milk_stock(app, pa) == (791.0, 0)  # 只改备注：扣减不动，A 库存不变；B 也不受影响
    assert milk_stock(app, pb) == (782.0, 0)
    db = db_of(app)
    assert db.execute("SELECT milk_product_id FROM feed_logs WHERE id = ?", (old_feed["id"],)).fetchone()["milk_product_id"] == pa
    db.close()


def test_milk_open_calibrate_toggle_delete_and_negative_stock(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "奶粉 A", "stage": "", "can_grams": "800", "price": "300"})
    pid = latest_id(app, "milk_products")

    # 没库存时照常记喂奶 → 当前罐扣成负数（缺口）
    r = client.post("/records/feed", data={"csrf_token": token, "type": "formula", "amount_ml": "60", "time": local_now(), "record_by": "妈妈"}, follow_redirects=True)
    assert "扣 2 勺" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (-9.0, 0)
    html = client.get("/stats").get_data(as_text=True)
    assert "缺货" in html
    home = client.get("/").get_data(as_text=True)
    assert "奶粉 · 奶粉 A 缺货" in home

    # 入库 2 罐；手动开一罐 → 结转到新罐并结转缺口（800 - 9 = 791）
    client.post(f"/stats/milk/{pid}/intake", data={"csrf_token": token, "cans": "2", "price": "300"})
    r = client.post(f"/stats/milk/{pid}/open", data={"csrf_token": token}, follow_redirects=True)
    assert "已开新罐 · 奶粉 A 当前罐 791 g" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (791.0, 1)
    # 没有未开封罐时再点开新罐 → 报错
    db = db_of(app)
    sealed = db.execute("SELECT id FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (pid,)).fetchall()
    for row in sealed:
        db.execute("DELETE FROM milk_cans WHERE id = ?", (row["id"],))
    db.commit()
    db.close()
    r = client.post(f"/stats/milk/{pid}/open", data={"csrf_token": token}, follow_redirects=True)
    assert "没有未开封的罐了" in r.get_data(as_text=True)

    # 校准：当前罐 500 g + 未开封 2 罐 → 总 2100 g
    r = client.post(f"/stats/milk/{pid}/calibrate", data={"csrf_token": token, "current_grams": "500", "sealed_cans": "2"}, follow_redirects=True)
    assert "已校准 · 奶粉 A" in r.get_data(as_text=True)
    assert milk_stock(app, pid) == (500.0, 2)
    db = db_of(app)
    cal = db.execute("SELECT * FROM milk_events WHERE kind = 'calibrate' ORDER BY id DESC LIMIT 1").fetchone()
    assert cal["cans"] == 2  # 未开封从 0 → 2
    db.close()

    # 加第二款并切默认；默认款不能停用
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "奶粉 B", "stage": "", "can_grams": "800", "price": "300"})
    pid_b = latest_id(app, "milk_products")
    client.post("/stats/asset-settings", data={"csrf_token": token, "default_milk_id": str(pid_b)}, follow_redirects=True)
    r = client.post(f"/stats/milk/{pid_b}/toggle", data={"csrf_token": token}, follow_redirects=True)
    assert "先把默认扣减切到另一款" in r.get_data(as_text=True)
    # 非默认款可停用；有流水/记录的不能删除只能停用
    r = client.post(f"/stats/milk/{pid}/toggle", data={"csrf_token": token}, follow_redirects=True)
    assert "已停用 · 奶粉 A" in r.get_data(as_text=True)
    r = client.post(f"/stats/milk/{pid}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "只能停用" in r.get_data(as_text=True)
    html = client.get("/stats").get_data(as_text=True)
    assert "已停用" in html and "奶粉 A" in html
    # 停用后不再进首页提醒
    assert "奶粉 · 奶粉 A" not in client.get("/").get_data(as_text=True)
    # 重新启用 + 无流水的新商品可删除
    client.post(f"/stats/milk/{pid}/toggle", data={"csrf_token": token}, follow_redirects=True)
    db = db_of(app)
    assert db.execute("SELECT active FROM milk_products WHERE id = ?", (pid,)).fetchone()["active"] == 1
    db.close()
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "奶粉 C", "stage": "", "can_grams": "800", "price": ""})
    pid_c = latest_id(app, "milk_products")
    r = client.post(f"/stats/milk/{pid_c}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除 · 奶粉 C" in r.get_data(as_text=True)


# ------------------------------------------------------------
# 尿布 / 纸尿裤：多款选择、默认扣减、换款与停用
# ------------------------------------------------------------
def test_diaper_multi_product_selection_and_default(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    # 默认纸尿裤（id=1）先入库 10 片
    client.post("/stats/diaper/1/intake", data={"csrf_token": token, "packs": "1", "pieces_per_pack": "10", "price": "20"})
    # 添加第二款并入库 5 片
    r = client.post("/stats/diaper/new", data={"csrf_token": token, "name": "一级帮 S 码", "pieces_per_pack": "5", "price": "10", "low_days_threshold": "3"}, follow_redirects=True)
    assert "已添加纸尿裤 · 一级帮 S 码" in r.get_data(as_text=True)
    did = latest_id(app, "diaper_skus")
    client.post(f"/stats/diaper/{did}/intake", data={"csrf_token": token, "packs": "1", "pieces_per_pack": "5", "price": "10"})
    assert diaper_stock(app, 1) == 10 and diaper_stock(app, did) == 5

    # 不传 sku_id → 扣默认纸尿裤（id=1）
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert "已扣 1 片（纸尿裤）" in r.get_data(as_text=True)
    assert diaper_stock(app, 1) == 9 and diaper_stock(app, did) == 5

    # 指定另一款 → 扣那一款
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "dirty", "time": local_now(), "used": "1", "sku_id": str(did), "record_by": "妈妈"}, follow_redirects=True)
    assert "已扣 1 片（一级帮 S 码）" in r.get_data(as_text=True)
    assert diaper_stock(app, 1) == 9 and diaper_stock(app, did) == 4
    html = client.get("/").get_data(as_text=True)
    assert "一级帮 S 码" in html and 'data-sku-id' not in html.split("diaperDialog")[0]  # 记录页表单里带选项

    # 编辑：换款 → 旧款退回、新款扣减
    db = db_of(app)
    log = db.execute("SELECT * FROM diaper_logs ORDER BY id DESC LIMIT 1").fetchone()
    assert log["sku_id"] == did
    log_id = log["id"]
    db.close()
    r = client.post(f"/records/diaper/{log_id}", data={"csrf_token": token, "status": "dirty", "time": local_now(), "used": "1", "sku_id": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert "已扣 1 片（纸尿裤）" in r.get_data(as_text=True)
    assert diaper_stock(app, 1) == 8 and diaper_stock(app, did) == 5

    # 改未使用 → 删流水，库存回到 9 / 5；再改回使用了但未传 sku_id → 回退到记录原款（默认）
    client.post(f"/records/diaper/{log_id}", data={"csrf_token": token, "status": "dirty", "time": local_now(), "used": "0", "record_by": "妈妈"})
    assert diaper_stock(app, 1) == 9 and diaper_stock(app, did) == 5
    db = db_of(app)
    assert db.execute("SELECT sku_id FROM diaper_logs WHERE id = ?", (log_id,)).fetchone()["sku_id"] is None
    db.close()

    # 切默认到新款：新建记录默认扣新款
    client.post("/stats/asset-settings", data={"csrf_token": token, "default_diaper_id": str(did)}, follow_redirects=True)
    r = client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": local_now(), "used": "1", "record_by": "妈妈"}, follow_redirects=True)
    assert "已扣 1 片（一级帮 S 码）" in r.get_data(as_text=True)
    assert diaper_stock(app, did) == 4 and diaper_stock(app, 1) == 9

    # 删除记录 → 退回当时那款
    db = db_of(app)
    last_log = db.execute("SELECT id, sku_id FROM diaper_logs ORDER BY id DESC LIMIT 1").fetchone()
    db.close()
    client.post(f"/records/diaper/{last_log['id']}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert diaper_stock(app, did) == 5

    # 默认款不能停用；非默认可停用且不再出现在录入选项
    r = client.post(f"/stats/diaper/{did}/toggle", data={"csrf_token": token}, follow_redirects=True)
    assert "先把默认扣减切到另一款" in r.get_data(as_text=True)
    client.post("/stats/asset-settings", data={"csrf_token": token, "default_diaper_id": "1"}, follow_redirects=True)
    r = client.post(f"/stats/diaper/{did}/toggle", data={"csrf_token": token}, follow_redirects=True)
    assert "已停用 · 一级帮 S 码" in r.get_data(as_text=True)
    html = client.get("/").get_data(as_text=True)
    # 停用款不在尿布弹层的可选项里（时间线里历史记录仍可显示名称）
    dialog_html = html.split('id="dpSkuRow"')[1].split("</div>")[0]
    assert "一级帮 S 码" not in dialog_html


def test_milk_and_diaper_reminders_use_product_names(client, app):
    setup_and_login(client)
    token = token_of(client, "/stats")
    client.post("/stats/diaper/1/intake", data={"csrf_token": token, "packs": "1", "pieces_per_pack": "100", "price": "100"})
    client.post("/stats/diaper/new", data={"csrf_token": token, "name": "一级帮 M 码", "pieces_per_pack": "50", "price": "80", "low_days_threshold": "3"})
    did = latest_id(app, "diaper_skus")

    # 第一款的「使用」记录铺满 3 天共 7 条 → 日均 1 片，100 片约 100 天
    db = db_of(app)
    now = datetime.now(SH)
    for days_ago in (0, 0, 1, 1, 2, 2, 2):
        t = (now.replace(hour=10, minute=0, second=0, microsecond=0)).strftime("%Y-%m-%dT%H:%M")
        if days_ago:
            from datetime import timedelta

            t = (now.replace(hour=10, minute=0, second=0, microsecond=0) - timedelta(days=days_ago)).strftime("%Y-%m-%dT%H:%M")
        client.post("/records/diaper", data={"csrf_token": token, "status": "wet", "time": t, "used": "1", "record_by": "妈妈"})
    db.close()
    # 新款只有 0 片 → 缺货提醒带品牌名；旧款 93 片无预警
    html = client.get("/").get_data(as_text=True)
    assert "纸尿裤 · 一级帮 M 码 缺 0 片" in html
    # 旧款校准到 3 片 → 约 3 天（日均 1）→ 低天数提醒
    client.post("/stats/diaper/1/calibrate", data={"csrf_token": token, "pieces": "3"}, follow_redirects=True)
    html = client.get("/").get_data(as_text=True)
    assert "纸尿裤 · 还够约 3 天" in html and "纸尿裤 · 一级帮 M 码 缺 0 片" in html

    # 奶粉：添加 + 入库 1 罐（未开封 1 罐 = 低于阈值? 默认 low_can=1 → sealed<=1 预警）
    client.post("/stats/milk/new", data={"csrf_token": token, "cans": "0", "name": "爱他美 1 段", "stage": "", "can_grams": "800", "price": ""})
    pid = latest_id(app, "milk_products")
    client.post(f"/stats/milk/{pid}/intake", data={"csrf_token": token, "cans": "1", "price": ""}, follow_redirects=True)
    html = client.get("/").get_data(as_text=True)
    assert "奶粉 · 爱他美 1 段 未开封仅剩 1 罐" in html


# ------------------------------------------------------------
# 老库迁移：补 milk_product_id / sku_id 列，现有纸尿裤设为默认
# ------------------------------------------------------------
def test_asset_multi_migration_adds_columns_and_default_diaper(tmp_path):
    db_path = tmp_path / "feeding.db"
    conn = sqlite3.connect(str(db_path))
    conn.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE caregivers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, sort INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE feed_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, feed_mode TEXT NOT NULL DEFAULT 'bottle',
            type TEXT NOT NULL, amount_ml INTEGER NOT NULL DEFAULT 0, nursing_side TEXT NOT NULL DEFAULT '',
            nursing_minutes INTEGER NOT NULL DEFAULT 0, note TEXT NOT NULL DEFAULT '', record_by TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE diaper_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT, time TEXT NOT NULL, status TEXT NOT NULL, color TEXT NOT NULL DEFAULT '',
            consistency TEXT NOT NULL DEFAULT '', contents TEXT NOT NULL DEFAULT '', used_diaper INTEGER NOT NULL DEFAULT 1,
            events TEXT NOT NULL DEFAULT '', note TEXT NOT NULL DEFAULT '', record_by TEXT NOT NULL,
            created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        CREATE TABLE diaper_skus (
            id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL DEFAULT '纸尿裤', pack_price_cents INTEGER,
            pieces_per_pack INTEGER NOT NULL DEFAULT 0, price_cents INTEGER, low_days_threshold INTEGER NOT NULL DEFAULT 3,
            active INTEGER NOT NULL DEFAULT 1, created_at TEXT NOT NULL, updated_at TEXT NOT NULL
        );
        """
    )
    conn.execute("INSERT INTO diaper_skus (name, pieces_per_pack, low_days_threshold, active, created_at, updated_at) VALUES ('纸尿裤', 60, 3, 1, '', '')")
    conn.commit()
    conn.close()

    init_db(db_path, SCHEMA_PATH)
    conn = connect(db_path)
    try:
        feed_cols = {r["name"] for r in conn.execute("PRAGMA table_info(feed_logs)")}
        diaper_cols = {r["name"] for r in conn.execute("PRAGMA table_info(diaper_logs)")}
        assert "milk_product_id" in feed_cols and "sku_id" in diaper_cols
        tables = {r["name"] for r in conn.execute("SELECT name FROM sqlite_master WHERE type = 'table'")}
        assert {"milk_products", "milk_cans", "milk_events"} <= tables
        # 现有唯一纸尿裤自动成为默认
        assert conn.execute("SELECT value FROM settings WHERE key = 'default_diaper_id'").fetchone()["value"] == "1"
    finally:
        conn.close()

    # 重复启动不报错
    init_db(db_path, SCHEMA_PATH)
