"""M1 回归测试：口令登录、清单、记录人、导出与备份。"""

from __future__ import annotations

import json
import os
import re
import time
from datetime import datetime, timedelta

import pytest

from app import backup, create_app
from app.db import connect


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
    assert resp.status_code == 302 and "/lists" in resp.headers["Location"]
    return client


def test_first_run_requires_setup_and_login_guard(app, client):
    # 未设置口令时访问首页 → 登录 → 首次设置
    resp = client.get("/lists")
    assert resp.status_code == 302 and "/login" in resp.headers["Location"]
    resp = client.get("/login")
    assert resp.status_code == 302 and "/setup" in resp.headers["Location"]
    # 未登录接口返回 401
    assert client.post("/api/items/1/toggle", json={"checked": True, "by": "爸爸"}).status_code == 401
    # 健康探针与 manifest 无需登录
    assert client.get("/healthz").status_code == 200
    assert client.get("/manifest.webmanifest").status_code == 200
    # 首页（record）未登录会被拦截
    assert client.get("/").status_code == 302


def test_setup_validations_and_login_logout(client):
    html = client.get("/setup").get_data(as_text=True)
    token = csrf_of(html)
    # 太短
    r = client.post("/setup", data={"csrf_token": token, "passcode": "123", "confirm": "123"})
    assert "至少 4 位" in r.get_data(as_text=True)
    # 两次不一致
    r = client.post("/setup", data={"csrf_token": token, "passcode": "123456", "confirm": "654321"})
    assert "不一致" in r.get_data(as_text=True)
    # 正常设置成功并自动登录
    r = client.post("/setup", data={"csrf_token": token, "passcode": "123456", "confirm": "123456"}, follow_redirects=True)
    assert r.status_code == 200
    assert "还没有清单" in r.get_data(as_text=True)
    # 再次访问 /setup 会回登录页
    r = client.get("/setup")
    assert r.status_code == 302 and "/login" in r.headers["Location"]

    # 退出登录（POST + CSRF）
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    r = client.post("/logout", data={"csrf_token": token})
    assert r.status_code == 302 and "/login" in r.headers["Location"]

    # 错误口令
    html = client.get("/login").get_data(as_text=True)
    token = csrf_of(html)
    r = client.post("/login", data={"csrf_token": token, "passcode": "wrong"})
    assert "口令不对" in r.get_data(as_text=True)
    # 正确口令
    r = client.post("/login", data={"csrf_token": token, "passcode": "123456"})
    assert r.status_code == 302 and "/lists" in r.headers["Location"]


def test_csrf_required_for_post(client):
    setup_and_login(client)
    r = client.post("/lists", data={"name": "没有 token"})
    assert r.status_code == 400


def test_seed_import_and_item_crud(app, client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    r = client.post("/lists/seed-import", data={"csrf_token": token}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "待产物资清单" in body and "产后爸爸必做" in body and "自定义" in body

    db = connect(app.config["DB_PATH"])
    lists = db.execute("SELECT id, name, is_seed FROM lists ORDER BY sort").fetchall()
    assert [l["name"] for l in lists] == ["待产物资清单", "产后爸爸必做", "自定义"]
    counts = [db.execute("SELECT COUNT(*) AS n FROM list_items WHERE list_id = ?", (l["id"],)).fetchone()["n"] for l in lists]
    assert counts == [25, 11, 0]
    # 再次导入不会重复创建
    r = client.post("/lists/seed-import", data={"csrf_token": token}, follow_redirects=True)
    assert "已经导入过" in r.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) AS n FROM lists").fetchone()["n"] == 3

    list_id = lists[0]["id"]
    # 添加条目（带分组、品牌型号、数量、单位、单价）
    r = client.post(
        f"/lists/{list_id}/items",
        data={"csrf_token": token, "title": "测试条目录", "category": "孕妈", "brand": "好孩子",
              "qty": "2", "unit": "包", "price": "12.5", "note": "备注"},
        follow_redirects=True,
    )
    assert "测试条目录" in r.get_data(as_text=True)
    item = db.execute("SELECT * FROM list_items WHERE title = ?", ("测试条目录",)).fetchone()
    assert item["category"] == "孕妈" and item["brand"] == "好孩子"
    assert item["qty"] == 2 and item["unit"] == "包" and item["price_cents"] == 1250 and item["note"] == "备注"
    assert "¥25" in r.get_data(as_text=True)  # 小计 = 12.5 × 2

    # 编辑条目
    r = client.post(
        f"/items/{item['id']}",
        data={"csrf_token": token, "title": "改过的名称", "category": "家里", "brand": "",
              "qty": "3", "unit": "个", "price": "10", "note": ""},
        follow_redirects=True,
    )
    assert "改过的名称" in r.get_data(as_text=True)
    item = db.execute("SELECT * FROM list_items WHERE id = ?", (item["id"],)).fetchone()
    assert item["category"] == "家里" and item["qty"] == 3 and item["price_cents"] == 1000

    # 非法单价 / 非法分组会被拒绝
    r = client.post(f"/items/{item['id']}", data={"csrf_token": token, "title": "x", "price": "abc"}, follow_redirects=True)
    assert "单价要填数字" in r.get_data(as_text=True)
    r = client.post(f"/items/{item['id']}", data={"csrf_token": token, "title": "x", "category": "乱写"}, follow_redirects=True)
    assert "分组只能选" in r.get_data(as_text=True)
    assert db.execute("SELECT title FROM list_items WHERE id = ?", (item["id"],)).fetchone()["title"] == "改过的名称"
    # 删除条目（二次确认在前端，后端只认真实 POST）
    r = client.post(f"/items/{item['id']}/delete", data={"csrf_token": token}, follow_redirects=True)
    assert "已删除条目" in r.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) AS n FROM list_items WHERE id = ?", (item["id"],)).fetchone()["n"] == 0

    # 新建清单
    r = client.post("/lists", data={"csrf_token": token, "name": "出院手续"}, follow_redirects=True)
    assert "出院手续" in r.get_data(as_text=True)
    db.close()


def test_toggle_item_api_sets_checked_by_and_time(app, client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    client.post("/lists/seed-import", data={"csrf_token": token})
    db = connect(app.config["DB_PATH"])
    item = db.execute("SELECT id, list_id FROM list_items ORDER BY id LIMIT 1").fetchone()

    # 勾选：需要记录人
    r = client.post(f"/api/items/{item['id']}/toggle", json={"checked": True}, headers={"X-CSRF-Token": token})
    assert r.status_code == 400
    # 记录人不在名单
    r = client.post(f"/api/items/{item['id']}/toggle", json={"checked": True, "by": "陌生人"}, headers={"X-CSRF-Token": token})
    assert r.status_code == 400
    # 正常勾选
    r = client.post(f"/api/items/{item['id']}/toggle", json={"checked": True, "by": "妈妈"}, headers={"X-CSRF-Token": token})
    data = r.get_json()
    assert r.status_code == 200 and data["checked"] is True and data["checked_by"] == "妈妈"
    assert data["done"] == 1 and data["total"] == 25 and data["checked_at_text"]
    row = db.execute("SELECT checked_at, checked_by FROM list_items WHERE id = ?", (item["id"],)).fetchone()
    assert row["checked_by"] == "妈妈" and row["checked_at"]

    # 取消勾选
    r = client.post(f"/api/items/{item['id']}/toggle", json={"checked": False, "by": "妈妈"}, headers={"X-CSRF-Token": token})
    assert r.get_json()["done"] == 0
    row = db.execute("SELECT checked_at, checked_by FROM list_items WHERE id = ?", (item["id"],)).fetchone()
    assert row["checked_at"] is None and row["checked_by"] == ""

    # 列表排序：勾选后沉底
    second = db.execute("SELECT id FROM list_items WHERE list_id = ? ORDER BY id LIMIT 1 OFFSET 1", (item["list_id"],)).fetchone()
    client.post(f"/api/items/{second['id']}/toggle", json={"checked": True, "by": "爸爸"}, headers={"X-CSRF-Token": token})
    html = client.get(f"/lists?list={item['list_id']}").get_data(as_text=True)
    # 第一条未勾选条目仍然在前（checked 的 second 在末尾）
    assert html.index("证件袋") < html.index("吸奶器")
    db.close()


def test_caregivers_add_delete_and_keep_last(app, client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    r = client.post("/caregivers", data={"csrf_token": token, "name": "外婆", "next": "/lists"}, follow_redirects=True)
    assert "外婆" in r.get_data(as_text=True)
    db = connect(app.config["DB_PATH"])
    names = [row["name"] for row in db.execute("SELECT name FROM caregivers ORDER BY sort")]
    assert names == ["爸爸", "妈妈", "奶奶", "爷爷", "外婆"]
    # 重名
    r = client.post("/caregivers", data={"csrf_token": token, "name": "外婆", "next": "/lists"}, follow_redirects=True)
    assert "已经有这个名字了" in r.get_data(as_text=True)
    # 删到只剩一个时不允许再删
    for cg in db.execute("SELECT id, name FROM caregivers WHERE name != '爸爸'").fetchall():
        client.post(f"/caregivers/{cg['id']}/delete", data={"csrf_token": token, "next": "/lists"})
    assert db.execute("SELECT COUNT(*) AS n FROM caregivers").fetchone()["n"] == 1
    last = db.execute("SELECT id FROM caregivers").fetchone()
    r = client.post(f"/caregivers/{last['id']}/delete", data={"csrf_token": token, "next": "/lists"}, follow_redirects=True)
    assert "至少保留一位记录人" in r.get_data(as_text=True)
    db.close()


def test_change_passcode_flow(client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    # 原口令错误
    r = client.post("/settings/passcode", data={"csrf_token": token, "old": "bad", "new": "abcdef", "confirm": "abcdef", "next": "/lists"}, follow_redirects=True)
    assert "原口令不对" in r.get_data(as_text=True)
    # 正常修改
    r = client.post("/settings/passcode", data={"csrf_token": token, "old": "123456", "new": "abcdef", "confirm": "abcdef", "next": "/lists"}, follow_redirects=True)
    assert "家庭口令已更新" in r.get_data(as_text=True)
    # 退出后用新口令登录，旧口令失效
    client.post("/logout", data={"csrf_token": token})
    html = client.get("/login").get_data(as_text=True)
    token = csrf_of(html)
    assert "口令不对" in client.post("/login", data={"csrf_token": token, "passcode": "123456"}).get_data(as_text=True)
    r = client.post("/login", data={"csrf_token": token, "passcode": "abcdef"})
    assert r.status_code == 302 and "/lists" in r.headers["Location"]


def test_delete_list_and_cascade_restore_seed_import(app, client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    client.post("/lists/seed-import", data={"csrf_token": token})
    db = connect(app.config["DB_PATH"])
    rows = db.execute("SELECT id, name FROM lists ORDER BY sort").fetchall()
    first_id = rows[0]["id"]

    # 删除第一份清单：清单与条目一起删掉，其他清单还在
    r = client.post(f"/lists/{first_id}/delete", data={"csrf_token": token}, follow_redirects=True)
    body = r.get_data(as_text=True)
    assert "已删除清单「待产物资清单」" in body and "产后爸爸必做" in body
    assert db.execute("SELECT COUNT(*) AS n FROM lists WHERE id = ?", (first_id,)).fetchone()["n"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM list_items WHERE list_id = ?", (first_id,)).fetchone()["n"] == 0
    assert db.execute("SELECT COUNT(*) AS n FROM lists").fetchone()["n"] == 2

    # 不存在的清单返回 404
    assert client.post(f"/lists/{first_id}/delete", data={"csrf_token": token}).status_code == 404

    # 删空后复位 seed_imported，空状态可以重新导入种子清单
    for row in db.execute("SELECT id FROM lists").fetchall():
        client.post(f"/lists/{row['id']}/delete", data={"csrf_token": token})
    assert db.execute("SELECT COUNT(*) AS n FROM lists").fetchone()["n"] == 0
    assert db.execute("SELECT value FROM settings WHERE key = 'seed_imported'").fetchone()["value"] == "0"
    body = client.get("/lists").get_data(as_text=True)
    assert "还没有清单" in body and "导入种子清单" in body
    r = client.post("/lists/seed-import", data={"csrf_token": token}, follow_redirects=True)
    assert "已导入三份种子清单" in r.get_data(as_text=True)
    assert db.execute("SELECT COUNT(*) AS n FROM lists").fetchone()["n"] == 3
    assert db.execute("SELECT COUNT(*) AS n FROM list_items").fetchone()["n"] == 36
    db.close()


def test_exports_exclude_secret_and_include_lists(app, client):
    setup_and_login(client)
    html = client.get("/lists").get_data(as_text=True)
    token = csrf_of(html)
    client.post("/lists/seed-import", data={"csrf_token": token})

    r = client.get("/export.json")
    assert r.status_code == 200 and "attachment" in r.headers["Content-Disposition"]
    data = json.loads(r.get_data(as_text=True))
    assert data["app"] == "喂养本"
    assert [l["name"] for l in data["lists"]] == ["待产物资清单", "产后爸爸必做", "自定义"]
    assert len(data["lists"][0]["items"]) == 25
    assert data["lists"][0]["items"][0]["category"] == "产房"
    raw = json.dumps(data, ensure_ascii=False)
    assert "passcode_hash" not in raw and "secret_key" not in raw

    r = client.get("/export.csv")
    assert r.status_code == 200
    text = r.get_data(as_text=True)
    assert text.startswith("\ufeff")
    assert "清单,分组,条目,品牌型号,数量,单位,单价(元),金额(元),备注,是否勾选,勾选人,勾选时间" in text
    assert "证件袋（身份证 / 医保卡 / 产检本）" in text


def test_backup_now_and_prune(app):
    db_path = app.config["DB_PATH"]
    backup_path = backup.backup_now(app)
    assert backup_path.exists()
    # 备份文件是完整的 SQLite 库，可查到 caregivers
    conn = connect(backup_path)
    names = [r["name"] for r in conn.execute("SELECT name FROM caregivers ORDER BY sort")]
    conn.close()
    assert names[0] == "爸爸"

    # 旧备份超过 14 天会被清理
    old = backup.backup_dir(app) / "feeding-20000101-000000.sqlite3"
    old.write_bytes(b"old")
    old_time = time.time() - 30 * 86400
    os.utime(old, (old_time, old_time))
    backup.prune_old_backups(app)
    assert not old.exists()
    assert backup_path.exists()
    assert backup.latest_backup(app) == backup_path


def test_export_requires_login(client):
    r = client.get("/export.json")
    assert r.status_code == 302 and "/login" in r.headers["Location"]
