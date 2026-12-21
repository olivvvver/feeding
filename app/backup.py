"""SQLite 每日自动备份（保留 14 天）与备份文件查询。

* 备份目标：<DATA_DIR>/backups/feeding-YYYYMMDD-HHMMSS.sqlite3
* 触发方式：容器内后台线程每 5 分钟检查一次，上海时区 03:00 之后且当天还没备份就执行
* 多 worker 去重：用文件锁（fcntl.flock）保证同一时刻只有一个进程真正备份
* 手动触发：`flask --app "app:create_app" backup-now`
"""

from __future__ import annotations

import fcntl
import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta
from pathlib import Path

from .db import connect, utc_now
from .helpers import SHANGHAI

KEEP_DAYS = 14
BACKUP_PREFIX = "feeding-"


def backup_dir(app) -> Path:
    """返回备份目录（不存在则创建）。"""
    d = Path(app.config["DATA_DIR"]) / "backups"
    d.mkdir(parents=True, exist_ok=True)
    return d


def backup_now(app) -> Path:
    """用 SQLite 在线备份 API 生成一份一致性的数据库快照，并清理过期备份。"""
    dest_dir = backup_dir(app)
    stamp = datetime.now(SHANGHAI).strftime("%Y%m%d-%H%M%S")
    dest = dest_dir / f"{BACKUP_PREFIX}{stamp}.sqlite3"
    src = connect(app.config["DB_PATH"])
    dst = sqlite3.connect(str(dest))
    try:
        src.backup(dst)
        dst.commit()
    finally:
        dst.close()
        src.close()
    os.chmod(dest, 0o600)
    prune_old_backups(app)
    return dest


def prune_old_backups(app, keep_days: int = KEEP_DAYS) -> None:
    """删除超过保留期的旧备份（按文件修改时间）。"""
    cutoff = time.time() - keep_days * 86400
    for f in backup_dir(app).glob(f"{BACKUP_PREFIX}*.sqlite3"):
        try:
            if f.stat().st_mtime < cutoff:
                f.unlink()
        except OSError:
            pass


def latest_backup(app) -> Path | None:
    """返回最新一份备份文件，没有则返回 None。"""
    files = sorted(backup_dir(app).glob(f"{BACKUP_PREFIX}*.sqlite3"), key=lambda p: p.stat().st_mtime)
    return files[-1] if files else None


def _maybe_backup(app) -> None:
    """如果已过当天 03:00（上海时间）且今天还没备份，就执行一次备份。"""
    now = datetime.now(SHANGHAI)
    if now.hour < 3:
        return
    today = now.strftime("%Y%m%d")
    if any(f.name.startswith(f"{BACKUP_PREFIX}{today}-") for f in backup_dir(app).glob(f"{BACKUP_PREFIX}*.sqlite3")):
        return
    lock_path = Path(app.config["DATA_DIR"]) / ".backup.lock"
    try:
        with open(lock_path, "w") as lock:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return
            # 拿到锁后再确认一次，避免多个 worker 重复备份
            if any(f.name.startswith(f"{BACKUP_PREFIX}{today}-") for f in backup_dir(app).glob(f"{BACKUP_PREFIX}*.sqlite3")):
                return
            backup_now(app)
    except OSError:
        pass


def _scheduler_loop(app) -> None:
    """后台守护线程：每 5 分钟检查一次是否需要备份（异常只吞掉，不影响服务）。"""
    while True:
        try:
            _maybe_backup(app)
        except Exception:
            app.logger.exception("自动备份失败")
        time.sleep(300)


def init_app(app) -> None:
    """启动备份线程并注册 backup-now CLI 命令。"""
    if not app.config.get("TESTING") and os.environ.get("FEEDING_DISABLE_BACKUP") != "1":
        t = threading.Thread(target=_scheduler_loop, args=(app,), daemon=True, name="feeding-backup")
        t.start()

    @app.cli.command("backup-now")
    def backup_now_command():
        """立即执行一次数据库备份并打印输出路径。"""
        path = backup_now(app)
        print(path)
