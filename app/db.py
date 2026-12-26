"""SQLite 连接、建表与通用查询辅助。

时间一律以 UTC ISO 8601 字符串存库（形如 2026-12-21T04:00:00Z），
展示与「今天」边界判断统一在 helpers 里转 Asia/Shanghai。
"""

from __future__ import annotations

import re
import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g

from .seed import CATEGORIES, SEED_LISTS, SEED_TITLE_CATEGORY

# 旧库 quantity 文本（如 "×2 包"、"×1"）拆成数量数字 + 单位
_LEGACY_QTY_RE = re.compile(r"^\s*[×xX*]?\s*(\d+(?:\.\d+)?)\s*(.*)$")


def utc_now() -> str:
    """返回当前 UTC 时间的 ISO 8601 字符串（秒精度，带 Z 后缀）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def connect(db_path: str | Path) -> sqlite3.Connection:
    """打开一个 SQLite 连接并设置常用 PRAGMA（WAL、外键、忙等超时）。"""
    conn = sqlite3.connect(str(db_path), timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode = WAL")
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 5000")
    return conn


def get_db() -> sqlite3.Connection:
    """当前请求复用的数据库连接（请求结束由 close_db 关闭）。"""
    if "db" not in g:
        g.db = connect(current_app.config["DB_PATH"])
    return g.db


def close_db(_exc: BaseException | None = None) -> None:
    """关闭当前请求的数据库连接（注册为 teardown_appcontext）。"""
    db = g.pop("db", None)
    if db is not None:
        db.close()


def _split_legacy_quantity(text: str) -> tuple[float | None, str]:
    """把旧版自由文本数量（如 "×2 包"）拆成 (数量, 单位)；解析不出数字时按 1 + 原文处理。"""
    s = (text or "").strip()
    if not s:
        return None, ""
    m = _LEGACY_QTY_RE.match(s)
    if not m:
        return 1.0, s[:20]
    return float(m.group(1)), m.group(2).strip()[:20]


def _migrate_list_items(conn: sqlite3.Connection) -> None:
    """老库升级：清单条目增加 分组 / 品牌型号 / 数量数字 / 单位 / 单价 五列。

    仅在检测到旧列 quantity 时执行一次：
    1. 加新列；2. 把旧 quantity 文本拆成 qty + unit；
    3. 按种子标题给「待产物资清单」的条目补分组（证件袋归「待产包」）；
    4. 给「待产物资清单」补上「家里」分组条目；
    5. 删除旧列 quantity（SQLite 3.35+ 支持 DROP COLUMN，失败则保留但不再读写）。
    新库（schema.sql 已是新结构）直接跳过。
    """
    # gunicorn 多 worker 会同时启动：先拿写锁（BEGIN IMMEDIATE）再检查列，
    # 避免两个进程同时 ALTER TABLE 导致 duplicate column name
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(list_items)")}
        if "quantity" not in cols:
            conn.rollback()
            return
        new_cols = {
            "category": "TEXT NOT NULL DEFAULT ''",
            "brand": "TEXT NOT NULL DEFAULT ''",
            "qty": "REAL",
            "unit": "TEXT NOT NULL DEFAULT ''",
            "price_cents": "INTEGER",
        }
        for col, ddl in new_cols.items():
            if col not in cols:
                conn.execute(f"ALTER TABLE list_items ADD COLUMN {col} {ddl}")

        rows = conn.execute("SELECT id, list_id, title, quantity FROM list_items").fetchall()
        for row in rows:
            qty, unit = _split_legacy_quantity(row["quantity"])
            conn.execute(
                "UPDATE list_items SET qty = ?, unit = ? WHERE id = ?",
                (qty, unit, row["id"]),
            )

        # 只整理「待产物资清单」这一份种子清单；其他清单（爸爸必做 / 自定义）保持不分组
        target_lists = conn.execute(
            "SELECT id FROM lists WHERE name = ?", (SEED_LISTS[0]["name"],)
        ).fetchall()
        for lst in target_lists:
            items = conn.execute(
                "SELECT id, title, category FROM list_items WHERE list_id = ?", (lst["id"],)
            ).fetchall()
            for it in items:
                category = SEED_TITLE_CATEGORY.get(it["title"], "")
                if category and not it["category"]:
                    conn.execute("UPDATE list_items SET category = ? WHERE id = ?", (category, it["id"]))

            has_home = conn.execute(
                "SELECT 1 FROM list_items WHERE list_id = ? AND category = ? LIMIT 1",
                (lst["id"], "家里"),
            ).fetchone()
            if not has_home:
                max_sort = conn.execute(
                    "SELECT COALESCE(MAX(sort), -1) AS m FROM list_items WHERE list_id = ?",
                    (lst["id"],),
                ).fetchone()["m"]
                seed_home = [it for it in SEED_LISTS[0]["items"] if it["category"] == CATEGORIES[-1]]
                for i, it in enumerate(seed_home):
                    conn.execute(
                        "INSERT INTO list_items (list_id, category, title, brand, qty, unit, price_cents, note, sort, created_at) "
                        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                        (
                            lst["id"], it["category"], it["title"], it["brand"], it["qty"], it["unit"],
                            None if it["price"] is None else int(round(it["price"] * 100)),
                            it["note"], max_sort + 1 + i, utc_now(),
                        ),
                    )

        try:
            conn.execute("ALTER TABLE list_items DROP COLUMN quantity")
        except sqlite3.OperationalError:
            pass
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_list_kind(conn: sqlite3.Connection) -> None:
    """老库升级：lists 增加 kind 列（supply=物资清单 / todo=待办清单）。

    仅补列并把「待产物资清单」标成 supply；新库（schema.sql 已有 kind）直接跳过。
    与条目迁移一样用 BEGIN IMMEDIATE 拿写锁，避免多 worker 并发 ALTER。
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(lists)")}
        if "kind" in cols:
            conn.rollback()
            return
        conn.execute("ALTER TABLE lists ADD COLUMN kind TEXT NOT NULL DEFAULT 'todo'")
        conn.execute(
            "UPDATE lists SET kind = 'supply' WHERE name = ?",
            (SEED_LISTS[0]["name"],),
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def init_db(db_path: str | Path, schema_path: str | Path) -> None:
    """建表（IF NOT EXISTS，可重复执行）并写入初始配置与记录人。"""
    conn = connect(db_path)
    try:
        with open(schema_path, "r", encoding="utf-8") as f:
            conn.executescript(f.read())
        # 记录人默认名单（仅在表为空时写入）
        count = conn.execute("SELECT COUNT(*) AS n FROM caregivers").fetchone()["n"]
        if count == 0:
            now = utc_now()
            conn.executemany(
                "INSERT INTO caregivers (name, sort, created_at) VALUES (?, ?, ?)",
                [("爸爸", 0, now), ("妈妈", 1, now), ("奶奶", 2, now), ("爷爷", 3, now)],
            )
        _migrate_list_items(conn)
        _migrate_list_kind(conn)
        conn.commit()
    finally:
        conn.close()
