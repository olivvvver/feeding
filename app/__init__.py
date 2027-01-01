"""喂养本 · Flask 应用工厂。

运行方式：
    gunicorn --bind 127.0.0.1:8898 --workers 2 --threads 4 "app:create_app()"

数据全部放在 DATA_DIR（容器内 /app/data，宿主机 ./data 挂载）：
    feeding.db       SQLite 主库（WAL）
    secret_key       会话签名密钥（首次启动自动生成，0600）
    backups/         每日自动备份（保留 14 天）
    uploads/         照片目录（预留，第二批使用）
"""

from __future__ import annotations

import hashlib
import json
import os
import secrets
from datetime import datetime, timedelta, timezone
from pathlib import Path

from flask import Flask, g, get_flashed_messages, jsonify, redirect, request, session, url_for

from . import auth, backup, helpers, main, records
from .db import close_db, connect, init_db
from .helpers import to_shanghai, wants_json

BASE_DIR = Path(__file__).resolve().parent.parent


def _env_flag(name: str, default: bool) -> bool:
    """读取布尔环境变量（1/true/yes 为真，0/false/no 为假）。"""
    raw = os.environ.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def _load_secret_key(data_dir: Path) -> str:
    """会话密钥：优先环境变量 SECRET_KEY，否则读取/生成 data/secret_key（不进仓库）。"""
    env_key = os.environ.get("SECRET_KEY")
    if env_key:
        return env_key
    path = data_dir / "secret_key"
    if path.exists():
        key = path.read_text(encoding="utf-8").strip()
        if key:
            return key
    key = secrets.token_hex(32)
    path.write_text(key, encoding="utf-8")
    os.chmod(path, 0o600)
    return key


def _compute_asset_version() -> str:
    """按 app.css / app.js 内容哈希生成静态资源版本号：文件一变版本号即变，旧缓存自动失效。"""
    static_dir = Path(__file__).resolve().parent / "static"
    digest = hashlib.sha256()
    for name in ("app.css", "app.js"):
        path = static_dir / name
        if path.exists():
            digest.update(path.read_bytes())
    return digest.hexdigest()[:12]


def create_app(test_config: dict | None = None) -> Flask:
    """构建 Flask 应用：配置、建库、注册蓝图、登录保护与后台备份。"""
    app = Flask(__name__, instance_relative_config=False)

    data_dir = Path(os.environ.get("FEEDING_DATA_DIR", str(BASE_DIR / "data"))).resolve()
    data_dir.mkdir(parents=True, exist_ok=True)
    (data_dir / "uploads").mkdir(parents=True, exist_ok=True)

    app.config.update(
        DATA_DIR=str(data_dir),
        DB_PATH=str(data_dir / "feeding.db"),
        SCHEMA_PATH=str(Path(__file__).resolve().parent / "schema.sql"),
        SECRET_KEY=_load_secret_key(data_dir),
        SESSION_COOKIE_NAME="feeding_session",
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        # 生产（经 Cloudflare Tunnel 的 HTTPS）默认 Secure；本地 http 开发可用 FEEDING_COOKIE_SECURE=0 关掉
        SESSION_COOKIE_SECURE=_env_flag("FEEDING_COOKIE_SECURE", True),
        PERMANENT_SESSION_LIFETIME=timedelta(days=365),
        MAX_CONTENT_LENGTH=8 * 1024 * 1024,
        TEMPLATES_AUTO_RELOAD=False,
    )
    if test_config:
        app.config.update(test_config)
    # 静态资源版本号：按 CSS/JS 内容哈希自动生成，模板与 Service Worker 共用同一版本号
    if not (test_config and "ASSET_VERSION" in test_config):
        app.config["ASSET_VERSION"] = _compute_asset_version()
    app.json.ensure_ascii = False

    init_db(app.config["DB_PATH"], app.config["SCHEMA_PATH"])

    # 未登录拦截：除登录 / 首次设置 / 探针 / PWA 资源 / 静态文件外一律要求登录
    public_endpoints = {
        "auth.login",
        "auth.setup",
        "main.healthz",
        "main.manifest",
        "main.service_worker",
        "static",
    }

    @app.before_request
    def _require_login():
        """检查会话登录状态：页面请求跳登录，接口请求返回 401。"""
        if request.endpoint in public_endpoints:
            return None
        if session.get("auth"):
            return None
        if request.path.startswith("/api/"):
            return jsonify({"error": "未登录"}), 401
        return redirect(url_for("auth.login"))

    @app.teardown_appcontext
    def _close_db(exc):
        """请求结束关闭数据库连接。"""
        close_db(exc)

    @app.after_request
    def _security_headers(resp):
        """补充基础安全响应头；HTML 不缓存，避免退出后仍显示旧页面。"""
        resp.headers.setdefault("X-Content-Type-Options", "nosniff")
        resp.headers.setdefault("X-Frame-Options", "DENY")
        resp.headers.setdefault("Referrer-Policy", "same-origin")
        if resp.mimetype == "text/html":
            resp.headers["Cache-Control"] = "no-store"
        # 带版本号的 JS/CSS 可长期缓存；未带版本号的入口仍使用 Flask 默认缓存，避免发布后取到旧文件。
        if request.endpoint == "static" and request.args.get("v") == app.config["ASSET_VERSION"]:
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"
        return resp

    @app.after_request
    def _ajax_form_result(resp):
        """把 fetch 表单的 302 结果转成 JSON，省掉浏览器第二次整页跳转。"""
        if request.method != "POST" or not wants_json() or resp.status_code not in {301, 302, 303, 307, 308}:
            return resp
        messages = get_flashed_messages(with_categories=True)
        plain = [(cat, msg) for cat, msg in messages if cat != "field-error" or not isinstance(msg, dict)]
        field_errors = [msg for cat, msg in messages if cat == "field-error" and isinstance(msg, dict)]
        failed = any(cat in {"error", "field-error"} for cat, _ in messages)
        message = plain[-1][1] if plain else ""
        payload = {
            "ok": not failed,
            "message": message,
            "redirect": resp.headers.get("Location", "/"),
            "undo": bool(session.get("undo")),
            "field_errors": field_errors,
        }
        resp.set_data(json.dumps(payload, ensure_ascii=False))
        resp.status_code = 400 if failed else 200
        resp.content_type = "application/json"
        resp.headers.pop("Location", None)
        resp.headers["Cache-Control"] = "no-store"
        return resp

    @app.context_processor
    def _inject_layout():
        """给模板注入记录人名单、最近备份时间、宝宝生日、撤销入口与静态资源版本。"""
        asset_version = app.config["ASSET_VERSION"]
        if not session.get("auth"):
            return {"asset_version": asset_version}
        db = connect(app.config["DB_PATH"])
        try:
            caregivers = db.execute("SELECT id, name FROM caregivers ORDER BY sort, id").fetchall()
            baby = db.execute("SELECT birth_date, name FROM baby_profile WHERE id = 1").fetchone()
        finally:
            db.close()
        latest = backup.latest_backup(app)
        last_text = ""
        if latest is not None:
            mtime = datetime.fromtimestamp(latest.stat().st_mtime, timezone.utc)
            last_text = to_shanghai(mtime).strftime("%m月%d日 %H:%M")
        birth = baby["birth_date"] if baby and baby["birth_date"] else ""
        baby_name = (baby["name"] or "").strip() if baby and baby["name"] else ""
        undo = session.get("undo") or {}
        return {
            "caregivers": caregivers,
            "last_backup_text": last_text,
            "birth_date": birth,
            "baby_name": baby_name,
            "has_undo": bool(undo.get("op")),
            "asset_version": asset_version,
            "home_actions": helpers.get_home_actions(),
        }

    # 先注册登录拦截，再做 CSRF 校验（helpers.init_app 里挂 before_request）
    helpers.init_app(app)
    app.register_blueprint(auth.bp)
    app.register_blueprint(main.bp)
    app.register_blueprint(records.bp)

    @app.errorhandler(400)
    def _bad_request(err):
        """400（含 CSRF 失败）：接口回 JSON，页面回简短提示。"""
        msg = getattr(err, "description", "请求有误")
        if wants_json() or request.path.startswith("/api/"):
            return jsonify({"error": msg}), 400
        return f"<h1>请求有误</h1><p>{msg}</p>", 400

    @app.errorhandler(404)
    def _not_found(_err):
        """404：接口回 JSON，页面回简短提示。"""
        if wants_json() or request.path.startswith("/api/"):
            return jsonify({"error": "找不到"}), 404
        return "<h1>找不到这个页面</h1><p><a href='/lists'>回清单</a></p>", 404

    backup.init_app(app)
    return app
