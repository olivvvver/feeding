"""待产物资分组 / 品牌型号·数量·单价 / 老库迁移 的回归测试。"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from app import create_app
from app.db import connect, init_db

SCHEMA_PATH = Path(__file__).resolve().parent.parent / "app" / "schema.sql"


def csrf_of(html: str) -> str:
    """从页面里取 CSRF token。"""
    m = re.search(r'name="csrf_token"\s+value="([^"]+)"', html) or re.search(
        r'name="csrf-token"\s+content="([^"]+)"', html
    )
    assert m, "页面里应该有 csrf token"
    return m.group(1)


def setup_and_login(client):
    """走一遍首次设置口令流程并导入种子清单。"""
    html = client.get("/setup").get_data(as_text=True)
    client.post("/setup", data={"csrf_token": csrf_of(html), "passcode": "123456", "confirm": "123456"})
    html = client.get("/lists").get_data(as_text=True)
    client.post("/lists/seed-import", data={"csrf_token": csrf_of(html)})
    return client


def _legacy_db(path: Path) -> None:
    """造一个改造前的老库：list_items 还是 quantity 文本列，含 20 条待产物品。"""
    conn = sqlite3.connect(str(path))
    conn.executescript(
        """
        CREATE TABLE settings (key TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE caregivers (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL UNIQUE, sort INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE lists (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL, sort INTEGER NOT NULL DEFAULT 0, is_seed INTEGER NOT NULL DEFAULT 0, created_at TEXT NOT NULL);
        CREATE TABLE list_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            list_id INTEGER NOT NULL,
            title TEXT NOT NULL,
            quantity TEXT NOT NULL DEFAULT '',
            note TEXT NOT NULL DEFAULT '',
            checked_at TEXT,
            checked_by TEXT NOT NULL DEFAULT '',
            sort INTEGER NOT NULL DEFAULT 0,
            created_at TEXT NOT NULL
        );
        """
    )
    conn.execute("INSERT INTO settings (key, value) VALUES ('seed_imported', '1')")
    conn.execute("INSERT INTO caregivers (name, sort, created_at) VALUES ('爸爸', 0, '2026-12-21T00:00:00Z')")
    conn.execute("INSERT INTO lists (name, sort, is_seed, created_at) VALUES ('待产物资清单', 0, 1, '2026-12-21T00:00:00Z')")
    conn.execute("INSERT INTO lists (name, sort, is_seed, created_at) VALUES ('产后爸爸必做', 1, 1, '2026-12-21T00:00:00Z')")
    legacy_items = [
        ("证件袋（身份证 / 医保卡 / 产检本）", "×1", "放待产包夹层"),
        ("吸奶器（双边电动）", "×1", "已到货，记得带配件"),
        ("NB 码纸尿裤", "×1 包", ""),
        ("产褥垫 60×90", "×2 包", ""),
        ("一次性内裤", "×2 包", ""),
        ("产妇卫生巾", "×2 包", ""),
        ("哺乳文胸", "×2", ""),
        ("包被", "×2", ""),
        ("湿巾（手口两用）", "×3 包", ""),
        ("防溢乳垫", "×1 盒", ""),
        ("月子服 / 出院衣服", "×1 套", ""),
        ("宝宝连体衣 52 码", "×4", ""),
        ("奶瓶（小容量）", "×2", ""),
        ("奶粉（小罐试用）", "×1", "先买小罐，看宝宝适应"),
        ("护臀膏", "×1", ""),
        ("婴儿指甲剪", "×1", ""),
        ("保温杯 + 吸管", "×1", "产房里给妈妈喝水"),
        ("充电器 + 充电宝", "×1", ""),
        ("防滑拖鞋", "×1 双", ""),
        ("毛巾 / 洗漱用品", "×1 套", ""),
    ]
    for i, (title, qty, note) in enumerate(legacy_items):
        conn.execute(
            "INSERT INTO list_items (list_id, title, quantity, note, sort, created_at) VALUES (1, ?, ?, ?, ?, '2026-12-21T00:00:00Z')",
            (title, qty, note, i),
        )
    conn.execute(
        "INSERT INTO list_items (list_id, title, quantity, sort, created_at) VALUES (2, '提前走一遍去医院的路', '', 0, '2026-12-21T00:00:00Z')"
    )
    conn.commit()
    conn.close()


def test_legacy_db_migration_splits_quantity_assigns_categories_and_adds_home_items(tmp_path):
    db_path = tmp_path / "feeding.db"
    _legacy_db(db_path)

    init_db(db_path, SCHEMA_PATH)
    conn = connect(db_path)
    try:
        cols = {r["name"] for r in conn.execute("PRAGMA table_info(list_items)")}
        assert "quantity" not in cols
        assert {"category", "brand", "qty", "unit", "price_cents"} <= cols

        rows = conn.execute(
            "SELECT title, category, qty, unit FROM list_items WHERE list_id = 1 ORDER BY id"
        ).fetchall()
        by_title = {r["title"]: r for r in rows}
        # 20 条老条目按标题归组，证件袋归「待产包」
        assert by_title["证件袋（身份证 / 医保卡 / 产检本）"]["category"] == "待产包"
        assert by_title["产褥垫 60×90"]["category"] == "产房"
        assert by_title["吸奶器（双边电动）"]["category"] == "孕妈"
        assert by_title["NB 码纸尿裤"]["category"] == "小宝宝"
        # 数量文本拆成 数字 + 单位
        assert by_title["产褥垫 60×90"]["qty"] == 2 and by_title["产褥垫 60×90"]["unit"] == "包"
        assert by_title["防溢乳垫"]["qty"] == 1 and by_title["防溢乳垫"]["unit"] == "盒"
        assert by_title["证件袋（身份证 / 医保卡 / 产检本）"]["qty"] == 1
        # 老库补上了「家里」分组的种子条目（5 条）
        home = [r for r in rows if r["category"] == "家里"]
        assert len(home) == 5
        assert len(rows) == 25
        # 另一份清单保持不分组
        other = conn.execute("SELECT category FROM list_items WHERE list_id = 2").fetchall()
        assert [r["category"] for r in other] == [""]
        # 清单类型：老库补 kind 列，待产物资清单=supply，其他=todo
        kinds = {r["name"]: r["kind"] for r in conn.execute("SELECT name, kind FROM lists")}
        assert kinds == {"待产物资清单": "supply", "产后爸爸必做": "todo"}
        # 老库补 updated_at（最近编辑时间）并用已有时间回填，不为空
        updated = {r["name"]: r["updated_at"] for r in conn.execute("SELECT name, updated_at FROM lists")}
        assert all(updated.values())
        assert updated["产后爸爸必做"] == "2026-12-21T00:00:00Z"
    finally:
        conn.close()

    # 再次启动不会重复迁移 / 重复插入
    init_db(db_path, SCHEMA_PATH)
    conn = connect(db_path)
    try:
        assert conn.execute("SELECT COUNT(*) AS n FROM list_items WHERE list_id = 1").fetchone()["n"] == 25
    finally:
        conn.close()


def test_grouped_lists_page_and_amount_totals(tmp_path, monkeypatch):
    monkeypatch.setenv("FEEDING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FEEDING_DISABLE_BACKUP", "1")
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret", "SESSION_COOKIE_SECURE": False})
    client = app.test_client()
    setup_and_login(client)

    html = client.get("/lists?list=1").get_data(as_text=True)
    for name in ["产房", "待产包", "孕妈", "小宝宝", "家里"]:
        assert f'data-group-head="{name}"' in html
    # 分组顺序固定：产房 → 待产包 → 孕妈 → 小宝宝 → 家里
    positions = [html.index(f'data-group-head="{n}"') for n in ["产房", "待产包", "孕妈", "小宝宝", "家里"]]
    assert positions == sorted(positions)
    assert "证件袋（身份证 / 医保卡 / 产检本）" in html
    assert 'id="itCatPick"' in html and 'id="itPrice"' in html and 'id="itBrand"' in html
    assert 'id="btnFabAdd"' in html and 'id="btnAddItem"' in html  # 悬浮＋与底部按钮都在

    # 给第一条（产褥垫）填单价 15 × 2 包 = 30 元，给另一条填单价 10（数量 1）不填单价则不计
    conn = connect(app.config["DB_PATH"])
    item = conn.execute("SELECT id FROM list_items WHERE title = '产褥垫 60×90'").fetchone()
    conn.close()
    token = csrf_of(html)
    client.post(
        f"/items/{item['id']}",
        data={"csrf_token": token, "title": "产褥垫 60×90", "category": "产房",
              "brand": "子初", "qty": "2", "unit": "包", "price": "15", "note": ""},
    )
    html = client.get("/lists?list=1").get_data(as_text=True)
    assert "¥30" in html and "¥15/包 × 2" in html
    assert "子初" in html
    assert 'id="amtTotal">¥30<' in html

    # 勾选这条：API 返回小计金额与分组统计
    r = client.post(
        f"/api/items/{item['id']}/toggle",
        json={"checked": True, "by": "妈妈"},
        headers={"X-CSRF-Token": token},
    )
    data = r.get_json()
    assert r.status_code == 200
    assert data["amount_total_cents"] == 3000 and data["amount_done_cents"] == 3000
    assert data["group"]["key"] == "产房" and data["group"]["done"] == 1
    html = client.get("/lists?list=1").get_data(as_text=True)
    assert 'id="amtDone">¥30<' in html

    # 爸爸必做清单不分组（没有分组头），条目弹层也退回简洁版：只有名称 + 备注
    html = client.get("/lists?list=2").get_data(as_text=True)
    assert 'data-group-head' not in html
    assert 'id="totalLine"' not in html
    assert 'id="itCatPick"' not in html and 'id="itPrice"' not in html and 'id="itBrand"' not in html
    assert 'id="itTitle"' in html and 'id="itNote"' in html
    assert 'id="btnFabAdd"' in html


def _chip_order(html: str) -> list[int]:
    """从清单页取顶部清单标签的顺序（按 data-list-id）。"""
    return [int(m) for m in re.findall(r'class="lchip[^"]*"[^>]*data-list-id="(\d+)"', html)]


def test_lists_sorted_by_last_edit_and_last_edited_opens_by_default(tmp_path, monkeypatch):
    monkeypatch.setenv("FEEDING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FEEDING_DISABLE_BACKUP", "1")
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret", "SESSION_COOKIE_SECURE": False})
    client = app.test_client()
    setup_and_login(client)

    conn = connect(app.config["DB_PATH"])
    ids = {r["name"]: r["id"] for r in conn.execute("SELECT id, name FROM lists")}
    item2 = conn.execute(
        "SELECT id FROM list_items WHERE list_id = ? ORDER BY sort, id LIMIT 1", (ids["产后爸爸必做"],)
    ).fetchone()
    item1 = conn.execute(
        "SELECT id FROM list_items WHERE list_id = ? ORDER BY sort, id LIMIT 1", (ids["待产物资清单"],)
    ).fetchone()
    conn.close()

    # 种子刚导入：三份清单编辑时间相同，按原顺序，默认打开第一份
    html = client.get("/lists").get_data(as_text=True)
    assert _chip_order(html) == [ids["待产物资清单"], ids["产后爸爸必做"], ids["自定义"]]
    assert f'id="todoList" data-list-id="{ids["待产物资清单"]}"' in html

    # 可控时钟：每次写操作前进一秒，模拟先后编辑
    clock = {"n": 0}

    def fake_now():
        clock["n"] += 1
        return (datetime.now(timezone.utc) + timedelta(seconds=clock["n"])).strftime("%Y-%m-%dT%H:%M:%SZ")

    monkeypatch.setattr("app.main.utc_now", fake_now)
    token = csrf_of(html)

    # 编辑「产后爸爸必做」的条目 → 它排最前，不带 list 参数进来默认打开它
    client.post(
        f"/items/{item2['id']}",
        data={"csrf_token": token, "title": "提前走一遍去医院的路", "note": "改过"},
    )
    html = client.get("/lists").get_data(as_text=True)
    assert _chip_order(html) == [ids["产后爸爸必做"], ids["待产物资清单"], ids["自定义"]]
    assert f'id="todoList" data-list-id="{ids["产后爸爸必做"]}"' in html
    assert "改过" in html

    # 勾选「待产物资清单」的条目 → 它排最前
    r = client.post(
        f"/api/items/{item1['id']}/toggle",
        json={"checked": True, "by": "妈妈"},
        headers={"X-CSRF-Token": token},
    )
    assert r.status_code == 200
    html = client.get("/lists").get_data(as_text=True)
    assert _chip_order(html) == [ids["待产物资清单"], ids["产后爸爸必做"], ids["自定义"]]
    assert f'id="todoList" data-list-id="{ids["待产物资清单"]}"' in html

    # 给「自定义」新增条目 → 它排最前，默认打开它
    client.post(
        f"/lists/{ids['自定义']}/items",
        data={"csrf_token": token, "title": "买婴儿床", "note": ""},
    )
    html = client.get("/lists").get_data(as_text=True)
    assert _chip_order(html) == [ids["自定义"], ids["待产物资清单"], ids["产后爸爸必做"]]
    assert f'id="todoList" data-list-id="{ids["自定义"]}"' in html
    assert "买婴儿床" in html

    # 删除「产后爸爸必做」的条目 → 它排最前
    client.post(f"/items/{item2['id']}/delete", data={"csrf_token": token})
    html = client.get("/lists").get_data(as_text=True)
    assert _chip_order(html) == [ids["产后爸爸必做"], ids["自定义"], ids["待产物资清单"]]
    assert f'id="todoList" data-list-id="{ids["产后爸爸必做"]}"' in html

    # 用 URL 指定看另一份：仍能正常切过去，且不改变排序
    html = client.get(f"/lists?list={ids['待产物资清单']}").get_data(as_text=True)
    assert f'id="todoList" data-list-id="{ids["待产物资清单"]}"' in html
    assert _chip_order(html) == [ids["产后爸爸必做"], ids["自定义"], ids["待产物资清单"]]


def test_todo_list_ignores_supply_fields_and_new_supply_list_works(tmp_path, monkeypatch):
    monkeypatch.setenv("FEEDING_DATA_DIR", str(tmp_path))
    monkeypatch.setenv("FEEDING_DISABLE_BACKUP", "1")
    app = create_app({"TESTING": True, "SECRET_KEY": "test-secret", "SESSION_COOKIE_SECURE": False})
    client = app.test_client()
    setup_and_login(client)
    html = client.get("/lists?list=2").get_data(as_text=True)
    token = csrf_of(html)

    # 待办清单（爸爸必做）：即使请求里带了物资字段也一律忽略，只存名称与备注
    client.post(
        "/lists/2/items",
        data={"csrf_token": token, "title": "练习拍嗝", "note": "每天两次",
              "category": "小宝宝", "brand": "某牌", "qty": "2", "unit": "个", "price": "9.9"},
    )
    conn = connect(app.config["DB_PATH"])
    row = conn.execute("SELECT * FROM list_items WHERE title = '练习拍嗝'").fetchone()
    assert row["category"] == "" and row["brand"] == "" and row["qty"] is None
    assert row["unit"] == "" and row["price_cents"] is None and row["note"] == "每天两次"
    conn.close()

    # 新建「物资清单」：可以填分组 / 品牌 / 数量 / 单价，页面带完整表单
    r = client.post("/lists", data={"csrf_token": token, "name": "宝宝用品采购", "kind": "supply"}, follow_redirects=True)
    assert "宝宝用品采购" in r.get_data(as_text=True)
    conn = connect(app.config["DB_PATH"])
    lst = conn.execute("SELECT id, kind FROM lists WHERE name = '宝宝用品采购'").fetchone()
    assert lst["kind"] == "supply"
    conn.close()

    html = client.get(f"/lists?list={lst['id']}").get_data(as_text=True)
    assert 'id="itCatPick"' in html and 'id="itPrice"' in html
    client.post(
        f"/lists/{lst['id']}/items",
        data={"csrf_token": token, "title": "奶瓶", "category": "小宝宝", "brand": "贝亲",
              "qty": "2", "unit": "个", "price": "68.5"},
    )
    conn = connect(app.config["DB_PATH"])
    row = conn.execute("SELECT * FROM list_items WHERE list_id = ?", (lst["id"],)).fetchone()
    assert row["category"] == "小宝宝" and row["brand"] == "贝亲"
    assert row["qty"] == 2 and row["unit"] == "个" and row["price_cents"] == 6850
    conn.close()
    html = client.get(f"/lists?list={lst['id']}").get_data(as_text=True)
    assert "¥137" in html  # 68.5 × 2 小计

    # 不指定 kind 的新建清单默认待办型
    client.post("/lists", data={"csrf_token": token, "name": "出院手续"})
    conn = connect(app.config["DB_PATH"])
    assert conn.execute("SELECT kind FROM lists WHERE name = '出院手续'").fetchone()["kind"] == "todo"
    conn.close()
