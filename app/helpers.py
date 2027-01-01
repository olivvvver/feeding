"""通用小工具：上海时区格式化、settings 读写、CSRF 校验、安全跳转。"""

from __future__ import annotations

import hmac
import json
import re
import secrets
from datetime import datetime, timezone
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from flask import abort, current_app, flash, g, request, session

from .db import get_db, utc_now

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 数量与单价输入的格式：最多 5 位整数 + 2 位小数（数量）；最多 7 位整数 + 2 位小数（单价）
_QTY_RE = re.compile(r"^\d{1,5}(?:\.\d{1,2})?$")
_PRICE_RE = re.compile(r"^\d{1,7}(?:\.\d{1,2})?$")


# ------------------------------------------------------------
# 数量与金额
# ------------------------------------------------------------
def parse_qty(text: str | None) -> float | None:
    """把数量输入框文本解析为数字；空返回 None，非法抛 ValueError。"""
    s = (text or "").strip()
    if not s:
        return None
    if not _QTY_RE.match(s):
        raise ValueError("数量要填数字，最多两位小数")
    value = float(s)
    if value <= 0:
        raise ValueError("数量要大于 0")
    return value


def parse_price_cents(text: str | None) -> int | None:
    """把单价（元）输入框文本解析为分；空返回 None，非法抛 ValueError。"""
    s = (text or "").strip().replace("¥", "").replace("￥", "")
    if not s:
        return None
    if not _PRICE_RE.match(s):
        raise ValueError("单价要填数字（元），最多两位小数")
    try:
        return int((Decimal(s) * 100).to_integral_value(rounding=ROUND_HALF_UP))
    except InvalidOperation as exc:  # 理论上正则已挡住
        raise ValueError("单价要填数字（元），最多两位小数") from exc


def qty_text(qty: float | None) -> str:
    """数量数字转展示文本：2.0 → 2，0.5 → 0.5；空返回空串。"""
    if qty is None:
        return ""
    return format(Decimal(str(qty)).normalize(), "f")


def yuan_text(cents: int | None) -> str:
    """分转展示文本：12800 → 128，1250 → 12.5；空返回空串。"""
    if cents is None:
        return ""
    value = (Decimal(int(cents)) / 100).quantize(Decimal("0.01"))
    text = f"{value:.2f}"
    return text.rstrip("0").rstrip(".") or "0"


def item_amount_cents(price_cents: int | None, qty: float | None) -> int | None:
    """条目小计（分）= 单价 × 数量；没填单价返回 None，没填数量按 1 计。"""
    if price_cents is None:
        return None
    q = Decimal(str(qty if qty is not None else 1))
    return int((Decimal(int(price_cents)) * q).to_integral_value(rounding=ROUND_HALF_UP))


# ------------------------------------------------------------
# 时间
# ------------------------------------------------------------
def parse_utc(value: str | None) -> datetime | None:
    """把库里的 UTC ISO 8601 字符串解析为带时区的 datetime；空值返回 None。"""
    if not value:
        return None
    text = value.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt


def to_shanghai(dt: datetime) -> datetime:
    """把任意带时区时间转换为 Asia/Shanghai 本地时间。"""
    return dt.astimezone(SHANGHAI)


def fmt_dt(value: str | None, with_time: bool = True) -> str:
    """库内 UTC 时间 → 上海本地展示：今天显示 HH:MM，其他日期显示 M月D日 HH:MM。"""
    dt = parse_utc(value)
    if dt is None:
        return ""
    local = to_shanghai(dt)
    now = datetime.now(SHANGHAI)
    same_day = local.date() == now.date()
    if with_time:
        if same_day:
            return local.strftime("%H:%M")
        return f"{local.month}月{local.day}日 {local.strftime('%H:%M')}"
    if same_day:
        return "今天"
    return f"{local.month}月{local.day}日"


def flash_field(dialog: str, field: str, message: str, value: str | None = None) -> None:
    """字段级校验失败：带弹窗 id 与输入框 id，重定向后在对应输入框下方用行内样式提示。

    value 用于回填用户刚输入的非敏感内容（清单名、记录人称呼）；口令绝不回填。
    """
    data = {"dialog": dialog, "field": field, "msg": message}
    if value:
        data["value"] = value
    flash(data, "field-error")


# ------------------------------------------------------------
# settings 键值配置
# ------------------------------------------------------------
def get_setting(key: str, default: str | None = None) -> str | None:
    """读取 settings 表中的配置值，不存在时返回 default。"""
    row = get_db().execute("SELECT value FROM settings WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else default


def set_setting(key: str, value: str) -> None:
    """写入或覆盖 settings 表中的配置值（调用方负责 commit）。"""
    get_db().execute(
        "INSERT INTO settings (key, value) VALUES (?, ?) "
        "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
        (key, value),
    )


# ------------------------------------------------------------
# 首页大按钮模块配置（显示与顺序）
# ------------------------------------------------------------
# 首页动作区五个模块的合法 key（与模板/JS 约定一致）
HOME_ACTION_KEYS = ("feed", "nursing", "sleep", "diaper", "activity")


def get_home_actions() -> dict:
    """读取首页模块配置（settings 键 home_actions）；缺失或非法时回退为全显、默认顺序。"""
    raw = get_setting("home_actions", "") or ""
    try:
        data = json.loads(raw)
    except ValueError:
        data = None
    order = data.get("order") if isinstance(data, dict) else None
    hidden = data.get("hidden") if isinstance(data, dict) else None
    if (
        not isinstance(order, list)
        or len(order) != len(HOME_ACTION_KEYS)
        or len(set(order)) != len(HOME_ACTION_KEYS)
        or not all(k in HOME_ACTION_KEYS for k in order)
    ):
        order = list(HOME_ACTION_KEYS)
    if not isinstance(hidden, list):
        hidden = []
    hidden = [k for k in hidden if k in HOME_ACTION_KEYS]
    return {"order": [str(k) for k in order], "hidden": [str(k) for k in hidden]}


# ------------------------------------------------------------
# CSRF
# ------------------------------------------------------------
def csrf_token() -> str:
    """取得（或生成）当前会话的 CSRF token，模板与表单通过它防跨站提交。"""
    token = session.get("_csrf")
    if not token:
        token = secrets.token_urlsafe(32)
        session["_csrf"] = token
    return token


def check_csrf() -> None:
    """校验 POST 请求的 CSRF token（表单字段或 X-CSRF-Token 头），不通过返回 400。"""
    sent = request.headers.get("X-CSRF-Token") or request.form.get("csrf_token") or ""
    expected = session.get("_csrf") or ""
    if not expected or not sent or not hmac.compare_digest(sent, expected):
        abort(400, description="CSRF 校验失败，请刷新页面后重试")


# ------------------------------------------------------------
# 跳转与请求辅助
# ------------------------------------------------------------
def safe_next(default: str = "/lists") -> str:
    """读取表单里的 next 跳转目标，只允许站内绝对路径（防开放重定向）。"""
    target = request.form.get("next") or request.args.get("next") or default
    if not target.startswith("/") or target.startswith("//"):
        return default
    parts = urlsplit(target)
    if parts.scheme or parts.netloc:
        return default
    return target


def wants_json() -> bool:
    """判断当前请求是否来自前端 fetch（需要 JSON 响应而不是重定向）。"""
    return request.headers.get("X-Requested-With") == "fetch" or request.path.startswith("/api/")


def current_list_id(default: int | None = None) -> int | None:
    """从查询串里取 list 参数并转成整数，非法值返回 default。"""
    raw = request.args.get("list")
    if raw and raw.isdigit():
        return int(raw)
    return default


def client_safe_next_fallback() -> str:
    """未提供 next 时的兜底路径（目前 M1 默认回清单页）。"""
    return "/lists"


# 供模板直接调用
def init_app(app) -> None:
    """把模板过滤器与上下文处理器挂到 Flask app 上。"""
    app.jinja_env.filters["fmt_dt"] = fmt_dt
    app.jinja_env.filters["fmt_day"] = lambda v: fmt_dt(v, with_time=False)
    app.jinja_env.filters["fmt_full"] = lambda v: fmt_dt(v, with_time=True)
    app.jinja_env.filters["yuan"] = yuan_text
    # 暴露给调试/模板的短时间函数
    app.jinja_env.globals["csrf_token"] = csrf_token

    @app.before_request
    def _load_request_helpers():
        """请求开始时准备审计时间（上海时区当前时间，供日志/扩展用）。"""
        g.now_local = datetime.now(SHANGHAI)

    @app.before_request
    def _verify_post_csrf():
        """所有 POST 请求统一做 CSRF 校验。"""
        if request.method == "POST":
            check_csrf()
