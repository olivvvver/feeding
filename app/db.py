"""SQLite 连接、建表与通用查询辅助。

时间一律以 UTC ISO 8601 字符串存库（形如 2026-12-21T04:00:00Z），
展示与「今天」边界判断统一在 helpers 里转 Asia/Shanghai。
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timezone
from pathlib import Path

from flask import current_app, g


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
        conn.commit()
    finally:
        conn.close()
