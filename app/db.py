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


def _migrate_list_updated_at(conn: sqlite3.Connection) -> None:
    """老库升级：lists 增加 updated_at（最近编辑时间），并用已有时间回填。

    回填取「清单创建时间 / 条目创建时间 / 条目勾选时间」三者中的最大值，
    近似出老数据的最近一次改动时间。新库（schema.sql 已有 updated_at）直接跳过。
    同样先拿写锁，避免多 worker 并发 ALTER。
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(lists)")}
        if "updated_at" in cols:
            conn.rollback()
            return
        conn.execute("ALTER TABLE lists ADD COLUMN updated_at TEXT NOT NULL DEFAULT ''")
        conn.execute(
            """
            UPDATE lists
            SET updated_at = MAX(
                created_at,
                COALESCE((SELECT MAX(created_at) FROM list_items i WHERE i.list_id = lists.id), ''),
                COALESCE((SELECT MAX(checked_at) FROM list_items i WHERE i.list_id = lists.id), '')
            )
            """
        )
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_diaper_logs_v2(conn: sqlite3.Connection) -> None:
    """老库升级：旧「排泄记录」表清空并重建为尿布记录新结构（2027-01-01 改版）。

    旧表列是 kind/amount/consistency/color（大便 / 小便 / 都有），新表是
    status/color/consistency/contents/used_diaper/events（湿 / 脏 / 混合）。
    按用户拍板：旧排泄记录直接清空，不迁移。仅在检测到旧表缺 status 列时重建一次。
    同样先拿写锁（BEGIN IMMEDIATE），避免多 worker 并发重建。
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(diaper_logs)")}
        if not cols or "status" in cols:
            conn.rollback()
            return
        conn.execute("DROP TABLE diaper_logs")
        conn.execute(
            """
            CREATE TABLE diaper_logs (
                id           INTEGER PRIMARY KEY AUTOINCREMENT,
                time         TEXT    NOT NULL,
                status       TEXT    NOT NULL,
                color        TEXT    NOT NULL DEFAULT '',
                consistency  TEXT    NOT NULL DEFAULT '',
                contents     TEXT    NOT NULL DEFAULT '',
                used_diaper  INTEGER NOT NULL DEFAULT 1,
                events       TEXT    NOT NULL DEFAULT '',
                note         TEXT    NOT NULL DEFAULT '',
                record_by    TEXT    NOT NULL,
                created_at   TEXT    NOT NULL,
                updated_at   TEXT    NOT NULL
            )
            """
        )
        conn.execute("CREATE INDEX IF NOT EXISTS idx_diaper_logs_time ON diaper_logs(time)")
        # 旧排泄记录的历史扣减流水（若存在）一并作废：它们指向已清空的旧记录
        conn.execute("DELETE FROM diaper_events WHERE diaper_log_id IS NOT NULL")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _migrate_diaper_pack_fields(conn: sqlite3.Connection) -> None:
    """老库升级：纸尿裤商品从「每片单价」改为「每包价格 + 每包片数」（2027-01-01 二次改版）。

    补 pack_price_cents / pieces_per_pack 两列；旧 price_cents 是每片价、与包价语义不同，
    没有换算依据，按空处理（用户重新填一次每包片数 + 每包价格即可）。新库直接跳过。
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        cols = {row["name"] for row in conn.execute("PRAGMA table_info(diaper_skus)")}
        if not cols or "pieces_per_pack" in cols:
            conn.rollback()
            return
        conn.execute("ALTER TABLE diaper_skus ADD COLUMN pack_price_cents INTEGER")
        conn.execute("ALTER TABLE diaper_skus ADD COLUMN pieces_per_pack INTEGER NOT NULL DEFAULT 0")
        conn.execute("UPDATE diaper_skus SET price_cents = NULL")
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, ddl: str) -> None:
    """给老库表补列（列已存在则跳过）；调用方负责事务。"""
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {ddl}")


def _migrate_baby_name(conn: sqlite3.Connection) -> None:
    """老库升级：baby_profile 加 name 列（宝宝名字，问候语用）。"""
    _ensure_column(conn, "baby_profile", "name", "TEXT")


def _migrate_asset_multi(conn: sqlite3.Connection) -> None:
    """老库升级：资产库多商品化（2027-01-01 第二轮改版）。

    1. feed_logs 加 milk_product_id（记录本次奶粉扣减的奶粉商品）；
    2. diaper_logs 加 sku_id（记录本次扣减的纸尿裤商品）；
    3. 把现有单商品纸尿裤设为默认（settings.default_diaper_id），现有奶粉为空。
    新库（schema.sql 已有列）直接跳过；用 BEGIN IMMEDIATE 拿写锁防并发。
    """
    conn.commit()
    conn.execute("BEGIN IMMEDIATE")
    try:
        _ensure_column(conn, "feed_logs", "milk_product_id", "INTEGER")
        _ensure_column(conn, "diaper_logs", "sku_id", "INTEGER")
        # 现有唯一一款纸尿裤自动作为默认扣减商品（仅在还没设默认且有纸尿裤商品时）
        has_default = conn.execute("SELECT 1 FROM settings WHERE key = 'default_diaper_id'").fetchone()
        if not has_default:
            sku = conn.execute("SELECT id FROM diaper_skus WHERE active = 1 ORDER BY id LIMIT 1").fetchone()
            if sku:
                conn.execute(
                    "INSERT INTO settings (key, value) VALUES ('default_diaper_id', ?)",
                    (str(sku["id"]),),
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
        _migrate_list_updated_at(conn)
        _migrate_diaper_logs_v2(conn)
        _migrate_diaper_pack_fields(conn)
        _migrate_asset_multi(conn)
        _migrate_baby_name(conn)
        conn.commit()
    finally:
        conn.close()
