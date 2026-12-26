"""口令登录、首次设置家庭口令与退出登录。"""

from __future__ import annotations

import time

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from .db import get_db
from .helpers import csrf_token, get_setting, set_setting

bp = Blueprint("auth", __name__)

MIN_PASSCODE_LEN = 4


def _has_passcode() -> bool:
    """是否已经设置过家庭口令（settings.passcode_hash 存在且非空）。"""
    return bool(get_setting("passcode_hash"))


def _mark_logged_in() -> None:
    """登录成功：重建会话（防会话固定）并设为长期有效（约 1 年）。"""
    session.clear()
    session["auth"] = True
    session["_csrf"] = csrf_token()
    session.permanent = True


def _redirect_after_login():
    """登录后统一进入清单页（M1 现在就能用）。"""
    return redirect(url_for("main.lists"))


@bp.route("/login", methods=["GET", "POST"])
def login():
    """共享口令登录页：已设置口令才可登录，未设置则先去首次设置页。"""
    if session.get("auth"):
        return redirect(url_for("main.lists"))
    if not _has_passcode():
        return redirect(url_for("auth.setup"))

    error = None
    error_field = None
    if request.method == "POST":
        passcode = request.form.get("passcode", "").strip()
        stored = get_setting("passcode_hash", "") or ""
        if passcode and check_password_hash(stored, passcode):
            _mark_logged_in()
            return _redirect_after_login()
        # 登录失败稍作延迟，降低在线爆破速度
        time.sleep(0.3)
        error = "口令不对，再试一次。忘记的话问家里设口令的人。"
        error_field = "passInput"
    return render_template("login.html", mode="login", error=error, error_field=error_field)


@bp.route("/setup", methods=["GET", "POST"])
def setup():
    """首次启动：设置家庭共享口令（不写入任何明文文件或日志）。"""
    if _has_passcode():
        return redirect(url_for("auth.login"))

    error = None
    error_field = None
    if request.method == "POST":
        passcode = request.form.get("passcode", "").strip()
        confirm = request.form.get("confirm", "").strip()
        if len(passcode) < MIN_PASSCODE_LEN:
            error = f"口令至少 {MIN_PASSCODE_LEN} 位。"
            error_field = "passInput"
        elif passcode != confirm:
            error = "两次输入的口令不一致。"
            error_field = "confirmInput"
        else:
            # 口令只存哈希；数据库文件在宿主机 data/ 目录（gitignore）
            set_setting("passcode_hash", generate_password_hash(passcode))
            get_db().commit()
            _mark_logged_in()
            flash("家庭口令已设置，欢迎使用。", "ok")
            return _redirect_after_login()
    return render_template("login.html", mode="setup", error=error, error_field=error_field)


@bp.route("/logout", methods=["POST"])
def logout():
    """退出登录：清空会话后回到登录页。"""
    session.clear()
    return redirect(url_for("auth.login"))
