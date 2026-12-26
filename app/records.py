"""M2 记录与健康模块：喂奶 / 睡眠 / 排泄 / 生长 / 疫苗 / 用药 + 首页站内提醒。

页面（服务端渲染）：
    /              记录页（今天；?date=YYYY-MM-DD 查看历史）
    /health        健康页（?view=growth|vax|med）
    /stats         统计页（资产库切片前的占位）

动作（POST 表单 + 重定向，刚保存的记录可在 toast 里撤销）：
    喂奶 / 睡眠 / 排泄 / 生长的增删改，用药与用药提醒，疫苗接种记录，宝宝生日，撤销入口。
时间：库内一律 UTC ISO 8601；表单提交的本地时间用 Asia/Shanghai 的 YYYY-MM-DDTHH:MM。
"""

from __future__ import annotations

import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .db import get_db, utc_now
from .helpers import safe_next, to_shanghai

bp = Blueprint("records", __name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 喂奶类型 / 排泄类型 / 生长指标（与 schema 注释一致）
FEED_TYPES = {"breast_milk": "母乳", "formula": "奶粉"}
DIAPER_KINDS = {"poop": "大便", "piss": "小便", "both": "大便 + 小便"}
DIAPER_AMOUNTS = ("少", "中", "多")
DIAPER_CONSISTENCIES = ("稀", "糊状", "成形")
DIAPER_COLORS = ("黄", "绿", "棕", "其他")
MED_INTERVALS = (4, 6, 8, 12, 24)
MED_QUICK = ("布洛芬混悬液", "对乙酰氨基酚滴剂", "维生素D3滴剂", "益生菌", "西甲硅油")
GROWTH_METRICS = {
    "weight": {"key": "weight", "label": "体重", "unit": "kg", "field": "weight_kg"},
    "height": {"key": "height", "label": "身长", "unit": "cm", "field": "height_cm"},
    "head": {"key": "head", "label": "头围", "unit": "cm", "field": "head_cm"},
}

# 国家免疫规划程序（2021 年版）内置 22 剂：id / 月龄标签 / 应种月龄 / 名称 / 剂次
VAX_PROGRAM = [
    {"id": "hepb1", "age": "出生", "months": 0, "name": "乙肝疫苗", "dose": 1},
    {"id": "bcg", "age": "出生", "months": 0, "name": "卡介苗", "dose": 1},
    {"id": "hepb2", "age": "1月龄", "months": 1, "name": "乙肝疫苗", "dose": 2},
    {"id": "ipv1", "age": "2月龄", "months": 2, "name": "脊灰灭活疫苗", "dose": 1},
    {"id": "ipv2", "age": "3月龄", "months": 3, "name": "脊灰灭活疫苗", "dose": 2},
    {"id": "dtap1", "age": "3月龄", "months": 3, "name": "百白破疫苗", "dose": 1},
    {"id": "bopv3", "age": "4月龄", "months": 4, "name": "脊灰减毒活疫苗", "dose": 3},
    {"id": "dtap2", "age": "4月龄", "months": 4, "name": "百白破疫苗", "dose": 2},
    {"id": "dtap3", "age": "5月龄", "months": 5, "name": "百白破疫苗", "dose": 3},
    {"id": "hepb3", "age": "6月龄", "months": 6, "name": "乙肝疫苗", "dose": 3},
    {"id": "mpsva1", "age": "6月龄", "months": 6, "name": "A群流脑多糖疫苗", "dose": 1},
    {"id": "mmr1", "age": "8月龄", "months": 8, "name": "麻腮风疫苗", "dose": 1},
    {"id": "jel1", "age": "8月龄", "months": 8, "name": "乙脑减毒活疫苗", "dose": 1},
    {"id": "mpsva2", "age": "9月龄", "months": 9, "name": "A群流脑多糖疫苗", "dose": 2},
    {"id": "dtap4", "age": "18月龄", "months": 18, "name": "百白破疫苗", "dose": 4},
    {"id": "mmr2", "age": "18月龄", "months": 18, "name": "麻腮风疫苗", "dose": 2},
    {"id": "hepal", "age": "18月龄", "months": 18, "name": "甲肝减毒活疫苗", "dose": 1},
    {"id": "jel2", "age": "2岁", "months": 24, "name": "乙脑减毒活疫苗", "dose": 2},
    {"id": "mpsvac1", "age": "3岁", "months": 36, "name": "A群C群流脑多糖疫苗", "dose": 1},
    {"id": "bopv4", "age": "4岁", "months": 48, "name": "脊灰减毒活疫苗", "dose": 4},
    {"id": "dt", "age": "6岁", "months": 72, "name": "白破疫苗", "dose": 1},
    {"id": "mpsvac2", "age": "6岁", "months": 72, "name": "A群C群流脑多糖疫苗", "dose": 2},
]
VAX_BY_ID = {it["id"]: it for it in VAX_PROGRAM}

# 撤销时允许直接删除的表（白名单，防注入）
UNDO_DELETE_TABLES = {
    "feed_logs",
    "sleep_sessions",
    "diaper_logs",
    "growth_logs",
    "med_logs",
    "vaccine_records",
    "med_reminders",
}


# ------------------------------------------------------------
# 时间与文本小工具
# ------------------------------------------------------------
def _now_utc() -> str:
    """当前 UTC 时间（ISO 8601，秒精度，Z 结尾）。"""
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _today_local() -> date:
    """上海时区的今天。"""
    return datetime.now(SHANGHAI).date()


def _parse_local(value: str | None) -> datetime | None:
    """解析表单提交的上海本地时间 YYYY-MM-DDTHH:MM → 带时区的 datetime；非法返回 None。"""
    text = (value or "").strip().replace(" ", "T")
    if len(text) == 16:
        try:
            return datetime.strptime(text, "%Y-%m-%dT%H:%M").replace(tzinfo=SHANGHAI)
        except ValueError:
            return None
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=SHANGHAI)
    return dt


def _to_utc_iso(dt: datetime) -> str:
    """带时区 datetime → 库内 UTC ISO 字符串。"""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def _local_dt(utc_iso: str | None) -> datetime | None:
    """库内 UTC ISO → 上海本地 datetime。"""
    if not utc_iso:
        return None
    text = utc_iso.strip()
    if text.endswith("Z"):
        text = text[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(text)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return to_shanghai(dt)


def _local_input(utc_iso: str | None) -> str:
    """库内 UTC 时间 → 表单/编辑用的上海本地串 YYYY-MM-DDTHH:MM。"""
    dt = _local_dt(utc_iso)
    return dt.strftime("%Y-%m-%dT%H:%M") if dt else ""


def _hhmm(utc_iso: str | None) -> str:
    """UTC 时间 → 上海时区 HH:MM。"""
    dt = _local_dt(utc_iso)
    return dt.strftime("%H:%M") if dt else ""


def _local_date(utc_iso: str | None) -> date | None:
    """UTC 时间 → 上海时区日期。"""
    dt = _local_dt(utc_iso)
    return dt.date() if dt else None


def _day_bounds_utc(day: date) -> tuple[str, str]:
    """某上海自然日的 [00:00, 次日 00:00) 对应的 UTC ISO 区间。"""
    start = datetime(day.year, day.month, day.day, tzinfo=SHANGHAI).astimezone(timezone.utc)
    end = (datetime(day.year, day.month, day.day, tzinfo=SHANGHAI) + timedelta(days=1)).astimezone(timezone.utc)
    return (
        start.strftime("%Y-%m-%dT%H:%M:%SZ"),
        end.strftime("%Y-%m-%dT%H:%M:%SZ"),
    )


def _dur_text(ms: float) -> str:
    """毫秒 → 中文时长（X 分钟 / X 小时 Y 分）。"""
    minutes = max(1, int(round(ms / 60000)))
    if minutes < 60:
        return f"{minutes} 分钟"
    h, r = divmod(minutes, 60)
    return f"{h} 小时 {r} 分" if r else f"{h} 小时"


def _span_text(start_iso: str, end_iso: str | None = None) -> str:
    """两个 UTC 时间的间隔中文描述（结束为空按现在算）。"""
    s = _local_dt(start_iso)
    e = _local_dt(end_iso) if end_iso else datetime.now(SHANGHAI)
    if not s or not e or e <= s:
        return "—"
    return _dur_text((e - s).total_seconds() * 1000)


def _rel_text(utc_iso: str | None) -> str:
    """UTC 时间 → 「X 分钟前 / X 小时前」相对描述（按现在算）。"""
    dt = _local_dt(utc_iso)
    if not dt:
        return "—"
    diff = (datetime.now(SHANGHAI) - dt).total_seconds() * 1000
    if diff < 60000:
        return "刚刚"
    m = int(round(diff / 60000))
    if m < 60:
        return f"{m} 分钟前"
    h, r = divmod(m, 60)
    if h < 24:
        return f"{h} 小时 {r} 分前" if r else f"{h} 小时前"
    return f"{h // 24} 天前"


def _rel_day_label(day: date) -> str:
    """日期相对今天的标签：今天 / 昨天 / 明天 / M月D日。"""
    delta = (day - _today_local()).days
    if delta == 0:
        return "今天"
    if delta == -1:
        return "昨天"
    if delta == 1:
        return "明天"
    return f"{day.month}月{day.day}日"


def _rel_day_of_utc(utc_iso: str | None) -> str:
    """UTC 时间 → 相对日期标签（今天 / 昨天 / 明天 / M月D日）。"""
    d = _local_date(utc_iso)
    return _rel_day_label(d) if d else ""


def _m_d_text(day: date) -> str:
    """日期 → M月D日。"""
    return f"{day.month}月{day.day}日"


def _weekday_text(day: date) -> str:
    """日期 → 周几。"""
    return "周" + "一二三四五六日"[day.weekday()]


def _fmt_date_short(ymd: str | None) -> str:
    """YYYY-MM-DD → M月D日；非法回原串。"""
    try:
        d = date.fromisoformat(ymd or "")
        return _m_d_text(d)
    except ValueError:
        return ymd or ""


# ------------------------------------------------------------
# 宝宝生日 / 月龄 / 疫苗计划
# ------------------------------------------------------------
def _get_birth() -> str | None:
    """读取宝宝出生日期（YYYY-MM-DD），未设置返回 None。"""
    row = get_db().execute("SELECT birth_date FROM baby_profile WHERE id = 1").fetchone()
    return row["birth_date"] if row and row["birth_date"] else None


def _set_birth(value: str | None) -> None:
    """写入/清空宝宝出生日期（单行 id=1）。"""
    db = get_db()
    now = utc_now()
    db.execute(
        "INSERT INTO baby_profile (id, birth_date, created_at, updated_at) VALUES (1, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET birth_date = excluded.birth_date, updated_at = excluded.updated_at",
        (value, now, now),
    )
    db.commit()


def _age_texts(birth: str | None) -> dict:
    """宝宝年龄展示：周龄行、天数、是否已出生。"""
    today = _today_local()
    if not birth:
        return {"set": False, "born": False, "age_line": "设置宝宝出生日期", "age_short": ""}
    try:
        bd = date.fromisoformat(birth)
    except ValueError:
        return {"set": False, "born": False, "age_line": "设置宝宝出生日期", "age_short": ""}
    days = (today - bd).days
    if days < 0:
        return {"set": True, "born": False, "age_line": f"预产 {bd.month}月{bd.day}日 · 还没出生", "age_short": ""}
    # 月龄按「满月」对齐：先算总月数，再扣掉还没到生日当天的那个月，剩余天数从对齐日算
    months_total = (today.year - bd.year) * 12 + (today.month - bd.month)
    anchor = _add_months(bd, months_total)
    if anchor > today:
        months_total -= 1
        anchor = _add_months(bd, months_total)
    rem_days = (today - anchor).days
    years, months = divmod(months_total, 12)
    if years > 0:
        short = f"{years} 岁 {months} 个月"
    elif months > 0:
        short = f"{months} 个月 {rem_days} 天"
    else:
        short = f"{max(rem_days, 0)} 天"
    return {
        "set": True,
        "born": True,
        "age_line": f"宝宝今天 {days // 7} 周 {days % 7} 天",
        "age_short": short,
        "birth_text": f"{bd.year}年{bd.month}月{bd.day}日",
    }


def _add_months(d: date, months: int) -> date:
    """日期加月龄（月末对齐：1 月 31 日 + 1 月 → 2 月 28/29 日）。"""
    y = d.year + (d.month - 1 + months) // 12
    m = (d.month - 1 + months) % 12 + 1
    last = (date(y + (m == 12), m % 12 + 1, 1) - timedelta(days=1)).day
    return date(y, m, min(d.day, last))


def _vax_plan(birth: str | None) -> dict:
    """按生日推算疫苗计划与每剂状态；未设置或未出生时不排计划。"""
    today = _today_local()
    info = _age_texts(birth)
    if not info["born"]:
        return {"active": False, "born": info["born"], "set": info["set"], "rows": [], "custom": [], "done": 0, "total": len(VAX_PROGRAM)}
    db = get_db()
    recs = db.execute("SELECT * FROM vaccine_records ORDER BY date, id").fetchall()
    by_item = {r["item_id"]: r for r in recs if r["item_id"]}
    bd = date.fromisoformat(birth)
    rows = []
    for it in VAX_PROGRAM:
        rec = by_item.get(it["id"])
        due = _add_months(bd, it["months"])
        if rec:
            st = {
                "key": "done",
                "chip": "已接种",
                "detail": f"已接种 · {_fmt_date_short(rec['date'])} · {rec['record_by']}" + (f" · {rec['site']}" if rec["site"] else ""),
            }
        else:
            n = (due - today).days
            if n < 0:
                st = {"key": "over", "chip": f"逾期 {-n} 天", "detail": f"应种 {_fmt_date_short(due.isoformat())}"}
            elif n == 0:
                st = {"key": "due", "chip": "今天", "detail": f"应种 {_fmt_date_short(due.isoformat())}"}
            elif n <= 7:
                st = {"key": "soon", "chip": f"{n} 天后", "detail": f"应种 {_fmt_date_short(due.isoformat())}"}
            else:
                st = {"key": "todo", "chip": "", "detail": f"应种 {_fmt_date_short(due.isoformat())}"}
        rows.append({"item": it, "st": st, "rec": dict(rec) if rec else None, "due": due.isoformat()})
    custom = [dict(r) for r in recs if not r["item_id"]]
    for c in custom:
        c["date_text"] = _fmt_date_short(c["date"])
    done = sum(1 for r in rows if r["st"]["key"] == "done")
    return {"active": True, "born": True, "set": True, "rows": rows, "custom": custom, "done": done, "total": len(VAX_PROGRAM)}


def _vax_due_reminders(birth: str | None, limit: int = 2) -> list[dict]:
    """到期 / 逾期 / 7 天内的未接种疫苗（逾期优先，最多 limit 条）。"""
    plan = _vax_plan(birth)
    if not plan["active"]:
        return []
    prio = {"over": 0, "due": 1, "soon": 2}
    due = [r for r in plan["rows"] if r["st"]["key"] in prio and not r["rec"]]
    due.sort(key=lambda r: (prio[r["st"]["key"]], r["due"]))
    out = []
    for r in due[:limit]:
        it = r["item"]
        chip = r["st"]["chip"]
        out.append(
            {
                "item_id": it["id"],
                "title": f"疫苗 · {it['name']} 第 {it['dose']} 剂",
                "desc": f"{it['age']} · {chip + ' · ' if chip else ''}{r['st']['detail']}",
                "warn": r["st"]["key"] == "over",
            }
        )
    return out


# ------------------------------------------------------------
# 记录人 / 撤销 / 小工具
# ------------------------------------------------------------
def _record_by() -> str:
    """取表单提交的记录人；不在名单内时回退到第一位记录人。"""
    names = [r["name"] for r in get_db().execute("SELECT name FROM caregivers ORDER BY sort, id").fetchall()]
    name = (request.form.get("record_by") or "").strip()
    if name in names:
        return name
    return names[0] if names else "爸爸"


def _ok(msg: str, default_next: str = "/", undo: dict | None = None):
    """成功提示 + 可选撤销登记 + 安全重定向。"""
    target = safe_next(default_next)
    if undo is not None:
        undo["next"] = target
        session["undo"] = undo
    else:
        session.pop("undo", None)
    flash(msg, "ok")
    return redirect(target)


def _err(msg: str, default_next: str = "/"):
    """错误提示 + 回跳（无撤销）。"""
    flash(msg, "error")
    return redirect(safe_next(default_next))


def _int_or_none(text: str | None, lo: int | None = None, hi: int | None = None) -> int | None:
    """解析整数（空 → None）；越界或非法抛 ValueError。"""
    raw = (text or "").strip()
    if raw == "":
        return None
    try:
        val = int(float(raw))
    except ValueError as exc:
        raise ValueError("数字格式不对") from exc
    if (lo is not None and val < lo) or (hi is not None and val > hi):
        raise ValueError("数字超出了范围")
    return val


def _float_or_none(text: str | None, lo: float = 0, hi: float = 500) -> float | None:
    """解析正数（保留两位小数，空 → None）；非法抛 ValueError。"""
    raw = (text or "").strip()
    if raw == "":
        return None
    try:
        val = float(raw)
    except ValueError as exc:
        raise ValueError("数字格式不对") from exc
    if not math.isfinite(val) or val < lo or val > hi:
        raise ValueError("数字超出了范围")
    return round(val, 2)


def _fmt_num(v: float | None) -> str:
    """数字展示：整数不带小数，其他最多两位。"""
    if v is None:
        return ""
    if float(v).is_integer():
        return str(int(v))
    return f"{v:.2f}".rstrip("0").rstrip(".")


def _get_row(table: str, rid: int):
    """按 id 取一行，不存在 404。"""
    row = get_db().execute(f"SELECT * FROM {table} WHERE id = ?", (rid,)).fetchone()
    if not row:
        abort(404)
    return row


def _delete_row(table: str, rid: int) -> None:
    """硬删除一行并提交。"""
    db = get_db()
    db.execute(f"DELETE FROM {table} WHERE id = ?", (rid,))
    db.commit()


# ------------------------------------------------------------
# 记录页
# ------------------------------------------------------------
def _rows_for_day(table: str, col: str, start_utc: str, end_utc: str):
    """按时间列取某天区间内的记录（UTC ISO 字符串可直接比较）。"""
    return get_db().execute(
        f"SELECT * FROM {table} WHERE {col} >= ? AND {col} < ? ORDER BY {col} DESC, id DESC",
        (start_utc, end_utc),
    ).fetchall()


def _sleeps_for_day(start_utc: str, end_utc: str):
    """取与某天区间有交叠的睡眠（含进行中，end_at 为 NULL）。"""
    return get_db().execute(
        "SELECT * FROM sleep_sessions WHERE start_at < ? AND (end_at IS NULL OR end_at > ?) ORDER BY start_at DESC, id DESC",
        (end_utc, start_utc),
    ).fetchall()


def _sleep_overlap_ms(row, day_start_dt: datetime, day_end_dt: datetime) -> float:
    """睡眠与某天本地区间的重叠毫秒数（按 00:00–24:00 裁剪）。"""
    s = _local_dt(row["start_at"])
    e = _local_dt(row["end_at"]) if row["end_at"] else datetime.now(SHANGHAI)
    if not s or not e:
        return 0
    lo = max(s, day_start_dt)
    hi = min(e, day_end_dt)
    return max(0.0, (hi - lo).total_seconds() * 1000)


def _record_page_context(view: date) -> dict:
    """组装记录页数据：状态卡、时间线、提醒条、睡眠按钮与头部日期。"""
    db = get_db()
    today = _today_local()
    is_today = view == today
    start_utc, end_utc = _day_bounds_utc(view)
    day_start_dt = datetime(view.year, view.month, view.day, tzinfo=SHANGHAI)
    day_end_dt = day_start_dt + timedelta(days=1)

    feeds = _rows_for_day("feed_logs", "time", start_utc, end_utc)
    diapers = _rows_for_day("diaper_logs", "time", start_utc, end_utc)
    meds = _rows_for_day("med_logs", "time", start_utc, end_utc)
    sleeps = _sleeps_for_day(start_utc, end_utc)

    # 进行中的睡眠（全局只有一条：end_at IS NULL 的最新一条）
    ongoing_row = db.execute(
        "SELECT * FROM sleep_sessions WHERE end_at IS NULL ORDER BY start_at DESC, id DESC LIMIT 1"
    ).fetchone()
    ongoing = None
    if ongoing_row:
        ongoing = {
            "id": ongoing_row["id"],
            "start_local": _local_input(ongoing_row["start_at"]),
            "start_hhmm": _hhmm(ongoing_row["start_at"]),
            "start_iso": ongoing_row["start_at"],
        }

    total_ml = sum(int(r["amount_ml"] or 0) for r in feeds)
    breast_ml = sum(int(r["amount_ml"] or 0) for r in feeds if r["type"] == "breast_milk")
    formula_ml = sum(int(r["amount_ml"] or 0) for r in feeds if r["type"] == "formula")
    poop = sum(1 for r in diapers if r["kind"] in ("poop", "both"))
    piss = sum(1 for r in diapers if r["kind"] in ("piss", "both"))

    # 状态卡
    status: dict = {}
    if is_today:
        now_iso = _now_utc()
        last_feed = next((r for r in feeds if r["time"] <= now_iso), None)
        last_wake = db.execute(
            "SELECT * FROM sleep_sessions WHERE end_at IS NOT NULL AND end_at <= ? ORDER BY end_at DESC, id DESC LIMIT 1",
            (now_iso,),
        ).fetchone()
        # 今日累计睡眠（含跨午夜部分按当日重叠时长计），用于状态卡第四格「今日睡眠」
        seg_ms_today = [m for m in (_sleep_overlap_ms(r, day_start_dt, day_end_dt) for r in sleeps) if m > 0]
        t_min = int(round(sum(seg_ms_today) / 60000))
        if not t_min:
            sleep_today_text = "—"
        elif t_min < 60:
            sleep_today_text = f"{t_min}分"
        else:
            th, tr = divmod(t_min, 60)
            sleep_today_text = f"{th}时{tr}分" if tr else f"{th}时"
        status = {
            "today": True,
            "last_feed_rel": _rel_text(last_feed["time"]) if last_feed else "—",
            "last_feed_sub": (
                f"{_hhmm(last_feed['time'])} · {FEED_TYPES.get(last_feed['type'], '喂奶')} {int(last_feed['amount_ml'] or 0)} ml · {last_feed['record_by'] or ''}".rstrip(" ·")
                if last_feed else "还没有记录"
            ),
            "last_feed_short": f"上次 {int(last_feed['amount_ml'] or 0)} ml" if last_feed else "母乳 · 奶粉",
            "last_wake_rel": _rel_text(last_wake["end_at"]) if last_wake else "—",
            "last_wake_dur": f"睡了 {_span_text(last_wake['start_at'], last_wake['end_at'])}" if last_wake else "—",
            "sleep_today_text": sleep_today_text,
            "total_ml": total_ml,
            "feed_count": len(feeds),
            "poop": poop,
            "piss": piss,
        }
    else:
        seg_ms = [m for m in (_sleep_overlap_ms(r, day_start_dt, day_end_dt) for r in sleeps) if m > 0]
        sleep_total = sum(seg_ms)
        sleep_longest = max(seg_ms) if seg_ms else 0
        status = {
            "today": False,
            "sleep_total": _dur_text(sleep_total) if sleep_total else "—",
            "sleep_count": len(seg_ms),
            "sleep_longest": _dur_text(sleep_longest) if sleep_longest else "—",
            "total_ml": total_ml,
            "breast_ml": breast_ml,
            "formula_ml": formula_ml,
            "feed_count": len(feeds),
            "poop": poop,
            "piss": piss,
        }

    # 时间线行（统一转成展示 + 编辑所需字段）
    tl = []
    for r in feeds:
        tl.append(
            {
                "kind": "feed",
                "sort": r["time"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "type": r["type"],
                "type_label": FEED_TYPES.get(r["type"], "喂奶"),
                "amount": int(r["amount_ml"] or 0),
                "note": r["note"] or "",
                "by": r["record_by"] or "",
            }
        )
    for r in sleeps:
        overlap = _sleep_overlap_ms(r, day_start_dt, day_end_dt)
        if overlap <= 0 and is_today and ongoing and r["id"] == ongoing["id"]:
            overlap = 1
        if overlap <= 0:
            continue
        is_ongoing = r["end_at"] is None
        # 今天的进行中睡眠在顶部单独显示（「正在睡…」），时间线里不重复
        if is_ongoing and is_today:
            continue
        tl.append(
            {
                "kind": "sleep",
                "sort": r["end_at"] or r["start_at"],
                "id": r["id"],
                "start_hhmm": _hhmm(r["start_at"]),
                "end_hhmm": "现在" if is_ongoing else _hhmm(r["end_at"]),
                "start_local": _local_input(r["start_at"]),
                "end_local": "" if is_ongoing else _local_input(r["end_at"]),
                "duration_text": "进行中" if is_ongoing else _duration_text_for_local(r["start_at"], r["end_at"]),
                "ongoing": is_ongoing,
                "note": r["note"] or "",
                "by": r["record_by"] or "",
            }
        )
    for r in diapers:
        details = " · ".join([x for x in (r["consistency"], r["color"], r["amount"]) if x])
        tl.append(
            {
                "kind": "diaper",
                "sort": r["time"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "dkind": r["kind"],
                "label": DIAPER_KINDS.get(r["kind"], "排泄"),
                "amount": r["amount"] or "",
                "consistency": r["consistency"] or "",
                "color": r["color"] or "",
                "details": details,
                "note": r["note"] or "",
                "by": r["record_by"] or "",
            }
        )
    for r in meds:
        tl.append(
            {
                "kind": "med",
                "sort": r["time"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "drug": r["drug"],
                "dose": r["dose"] or "",
                "note": r["note"] or "",
                "by": r["record_by"] or "",
            }
        )
    tl.sort(key=lambda x: (x["sort"], x["id"]), reverse=True)

    # 首页提醒条（仅今天视图）：进行中的用药提醒 + 到期/逾期/7 天内疫苗
    reminders = []
    if is_today:
        now = datetime.now(SHANGHAI)
        for r in db.execute("SELECT * FROM med_reminders WHERE active = 1 ORDER BY next_at, id").fetchall():
            nd = _local_dt(r["next_at"])
            diff_min = int(round((nd - now).total_seconds() / 60)) if nd else 0
            if diff_min >= 0:
                rel = "马上到时间" if diff_min < 1 else (f"还有 {diff_min} 分钟" if diff_min < 60 else f"还有 {diff_min // 60} 小时" + (f" {diff_min % 60} 分" if diff_min % 60 else ""))
            else:
                m = -diff_min
                rel = f"已超 {m} 分钟" if m < 60 else f"已超 {m // 60} 小时"
            reminders.append(
                {
                    "kind": "med",
                    "id": r["id"],
                    "title": f"用药/补剂 · {r['drug']}" + (f" {r['dose']}" if r["dose"] else ""),
                    "desc": f"下次 {_rel_day_of_utc(r['next_at'])} {_hhmm(r['next_at'])} · {rel}",
                }
            )
        for v in _vax_due_reminders(_get_birth()):
            reminders.append({"kind": "vax", **v})

    # 头部日期
    delta = (view - today).days
    if delta == 0:
        title = "今天"
        date_pill = f"今天 · {_m_d_text(view)}"
    elif delta == -1:
        title = "昨天"
        date_pill = f"昨天 · {_m_d_text(view)}"
    elif delta == -2:
        title = _m_d_text(view)
        date_pill = f"前天 · {_m_d_text(view)}"
    else:
        title = _m_d_text(view)
        date_pill = f"{_m_d_text(view)} · {_weekday_text(view)}"

    birth = _get_birth()
    return {
        "active_tab": "record",
        "view_date": view.isoformat(),
        "is_today": is_today,
        "is_yesterday": delta == -1,
        "title": title,
        "date_pill": date_pill,
        "view_md": _m_d_text(view),
        "view_weekday": _weekday_text(view),
        "prev_date": (view - timedelta(days=1)).isoformat(),
        "next_date": (view + timedelta(days=1)).isoformat() if view < today else None,
        "today_date": today.isoformat(),
        "age": _age_texts(birth),
        "birth": birth or "",
        "status": status,
        "timeline": tl,
        "timeline_title": "今日时间线" if is_today else f"{_m_d_text(view)}时间线",
        "timeline_count": len(tl) + (1 if (ongoing and is_today) else 0),
        "ongoing": ongoing if is_today else None,
        "reminders": reminders,
        "feed_types": FEED_TYPES,
        "diaper_kinds": DIAPER_KINDS,
        "diaper_amounts": DIAPER_AMOUNTS,
        "diaper_consistencies": DIAPER_CONSISTENCIES,
        "diaper_colors": DIAPER_COLORS,
        "med_intervals": MED_INTERVALS,
        "med_quick": MED_QUICK,
    }


def _duration_text_for_local(start_utc: str, end_utc: str | None) -> str:
    """UTC 起止时间 → 中文时长。"""
    s = _local_dt(start_utc)
    e = _local_dt(end_utc) if end_utc else datetime.now(SHANGHAI)
    if not s or not e or e <= s:
        return "—"
    return _dur_text((e - s).total_seconds() * 1000)


@bp.route("/")
def record():
    """记录页（今天或指定历史日期）。"""
    view = _today_local()
    raw = (request.args.get("date") or "").strip()
    if raw:
        try:
            view = date.fromisoformat(raw)
        except ValueError:
            view = _today_local()
    if view > _today_local():
        view = _today_local()
    return render_template("record.html", **_record_page_context(view))


@bp.route("/stats")
def stats():
    """统计页：资产库切片前的占位（后续补齐资产库与其他统计）。"""
    return render_template("stats.html", active_tab="stats")


# ------------------------------------------------------------
# 喂奶
# ------------------------------------------------------------
@bp.route("/records/feed", methods=["POST"])
def create_feed():
    """新增一条喂奶记录（类型 / 奶量 / 时间 / 备注）。"""
    ftype = request.form.get("type", "")
    if ftype not in FEED_TYPES:
        return _err("喂奶类型不对")
    try:
        amount = _int_or_none(request.form.get("amount_ml"), 1, 1000)
    except ValueError as exc:
        return _err(f"奶量不对：{exc}")
    if amount is None:
        return _err("奶量不能为空")
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return _err("时间格式不对")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, note, record_by, created_at, updated_at) "
        "VALUES (?, 'bottle', ?, ?, ?, ?, ?, ?)",
        (_to_utc_iso(dt), ftype, amount, note, _record_by(), now, now),
    )
    db.commit()
    target = f"/?date={dt.date().isoformat()}" if dt.date() != _today_local() else "/"
    return _ok(
        f"已记录 · {FEED_TYPES[ftype]} {amount} ml",
        default_next="/",
        undo={"op": "delete_row", "table": "feed_logs", "id": cur.lastrowid, "next": (request.form.get("next") or target)},
    )


@bp.route("/records/feed/<int:rid>", methods=["POST"])
def update_feed(rid: int):
    """编辑喂奶记录。"""
    _get_row("feed_logs", rid)
    ftype = request.form.get("type", "")
    if ftype not in FEED_TYPES:
        return _err("喂奶类型不对")
    try:
        amount = _int_or_none(request.form.get("amount_ml"), 1, 1000)
    except ValueError as exc:
        return _err(f"奶量不对：{exc}")
    if amount is None:
        return _err("奶量不能为空")
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return _err("时间格式不对")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    db.execute(
        "UPDATE feed_logs SET time = ?, type = ?, amount_ml = ?, note = ?, updated_at = ? WHERE id = ?",
        (_to_utc_iso(dt), ftype, amount, note, utc_now(), rid),
    )
    db.commit()
    return _ok(f"已更新 · {FEED_TYPES[ftype]} {amount} ml")


@bp.route("/records/feed/<int:rid>/delete", methods=["POST"])
def delete_feed(rid: int):
    """删除喂奶记录。"""
    _delete_row("feed_logs", rid)
    return _ok("已删除喂奶记录")


# ------------------------------------------------------------
# 睡眠
# ------------------------------------------------------------
@bp.route("/records/sleep/start", methods=["POST"])
def start_sleep():
    """开始睡眠计时（进行中的睡眠 end_at 为空）。"""
    db = get_db()
    exists = db.execute("SELECT id FROM sleep_sessions WHERE end_at IS NULL LIMIT 1").fetchone()
    if exists:
        flash("已经有一条正在计的睡眠。", "info")
        return redirect(safe_next("/"))
    now = utc_now()
    db.execute(
        "INSERT INTO sleep_sessions (start_at, end_at, note, record_by, created_at, updated_at) "
        "VALUES (?, NULL, '', ?, ?, ?)",
        (now, _record_by(), now, now),
    )
    db.commit()
    flash("开始计时，睡醒再点一下结束并记录。", "ok")
    return redirect(safe_next("/"))


@bp.route("/records/sleep/stop", methods=["POST"])
def stop_sleep():
    """结束正在进行的睡眠。"""
    db = get_db()
    row = db.execute("SELECT * FROM sleep_sessions WHERE end_at IS NULL ORDER BY start_at DESC, id DESC LIMIT 1").fetchone()
    if not row:
        flash("没有正在计的睡眠。", "info")
        return redirect(safe_next("/"))
    now = utc_now()
    db.execute("UPDATE sleep_sessions SET end_at = ?, updated_at = ? WHERE id = ?", (now, now, row["id"]))
    db.commit()
    return _ok(
        f"已记录 · 睡眠 {_span_text(row['start_at'], now)}",
        default_next="/",
        undo={"op": "sleep_reopen", "id": row["id"], "next": request.form.get("next") or "/"},
    )


@bp.route("/records/sleep", methods=["POST"])
def create_sleep():
    """手动补录一段睡眠（起止时间自动算时长）。"""
    s = _parse_local(request.form.get("start"))
    e = _parse_local(request.form.get("end"))
    if s is None or e is None:
        return _err("睡眠的开始 / 结束时间格式不对")
    if e <= s:
        if e.date() == s.date() and e.time() < s.time():
            e = e + timedelta(days=1)  # 跨午夜：结束按次日算
        else:
            return _err("结束时间要晚于开始时间")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO sleep_sessions (start_at, end_at, note, record_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
        (_to_utc_iso(s), _to_utc_iso(e), note, _record_by(), now, now),
    )
    db.commit()
    return _ok(
        f"已记录 · 睡眠 {_span_text(_to_utc_iso(s), _to_utc_iso(e))}",
        undo={"op": "delete_row", "table": "sleep_sessions", "id": cur.lastrowid},
    )


@bp.route("/records/sleep/<int:rid>", methods=["POST"])
def update_sleep(rid: int):
    """编辑睡眠记录（本地保存开始 / 结束 / 备注）。"""
    _get_row("sleep_sessions", rid)
    s = _parse_local(request.form.get("start"))
    e = _parse_local(request.form.get("end"))
    if s is None or e is None:
        return _err("睡眠的开始 / 结束时间格式不对")
    if e <= s:
        if e.date() == s.date() and e.time() < s.time():
            e = e + timedelta(days=1)
        else:
            return _err("结束时间要晚于开始时间")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    db.execute(
        "UPDATE sleep_sessions SET start_at = ?, end_at = ?, note = ?, updated_at = ? WHERE id = ?",
        (_to_utc_iso(s), _to_utc_iso(e), note, utc_now(), rid),
    )
    db.commit()
    return _ok(f"已更新 · 睡眠 {_span_text(_to_utc_iso(s), _to_utc_iso(e))}")


@bp.route("/records/sleep/<int:rid>/delete", methods=["POST"])
def delete_sleep(rid: int):
    """删除睡眠记录。"""
    _delete_row("sleep_sessions", rid)
    return _ok("已删除睡眠记录")


# ------------------------------------------------------------
# 排泄
# ------------------------------------------------------------
def _read_diaper_form() -> tuple[dict, str | None]:
    """读取并校验排泄表单。"""
    kind = request.form.get("kind", "")
    if kind not in DIAPER_KINDS:
        return {}, "排泄类型不对（大便 / 小便 / 都有）"
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return {}, "时间格式不对"
    amount = (request.form.get("amount") or "").strip()
    consistency = (request.form.get("consistency") or "").strip()
    color = (request.form.get("color") or "").strip()
    if kind == "piss":
        consistency, color = "", ""
    if amount and amount not in DIAPER_AMOUNTS:
        amount = ""
    if consistency and consistency not in DIAPER_CONSISTENCIES:
        consistency = ""
    if color and color not in DIAPER_COLORS:
        color = ""
    return {
        "kind": kind,
        "time": _to_utc_iso(dt),
        "amount": amount,
        "consistency": consistency,
        "color": color,
        "note": (request.form.get("note") or "").strip()[:200],
        "dt": dt,
    }, None


@bp.route("/records/diaper", methods=["POST"])
def create_diaper():
    """新增排泄记录（快记只带类型 + 当前时间；细节可选）。"""
    fields, err = _read_diaper_form()
    if err:
        return _err(err)
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO diaper_logs (time, kind, amount, consistency, color, note, record_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (fields["time"], fields["kind"], fields["amount"], fields["consistency"], fields["color"], fields["note"], _record_by(), now, now),
    )
    db.commit()
    target = f"/?date={fields['dt'].date().isoformat()}" if fields["dt"].date() != _today_local() else "/"
    return _ok(
        f"已记录 · {DIAPER_KINDS[fields['kind']]}",
        default_next="/",
        undo={"op": "delete_row", "table": "diaper_logs", "id": cur.lastrowid, "next": (request.form.get("next") or target)},
    )


@bp.route("/records/diaper/<int:rid>", methods=["POST"])
def update_diaper(rid: int):
    """编辑排泄记录。"""
    _get_row("diaper_logs", rid)
    fields, err = _read_diaper_form()
    if err:
        return _err(err)
    db = get_db()
    db.execute(
        "UPDATE diaper_logs SET time = ?, kind = ?, amount = ?, consistency = ?, color = ?, note = ?, updated_at = ? WHERE id = ?",
        (fields["time"], fields["kind"], fields["amount"], fields["consistency"], fields["color"], fields["note"], utc_now(), rid),
    )
    db.commit()
    return _ok(f"已更新 · {DIAPER_KINDS[fields['kind']]}")


@bp.route("/records/diaper/<int:rid>/delete", methods=["POST"])
def delete_diaper(rid: int):
    """删除排泄记录。"""
    _delete_row("diaper_logs", rid)
    return _ok("已删除排泄记录")


# ------------------------------------------------------------
# 生长测量
# ------------------------------------------------------------
@bp.route("/records/growth", methods=["POST"])
def create_growth():
    """新增身高体重测量（体重 / 身长 / 头围至少一项）。"""
    date_str = (request.form.get("date") or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        return _err("日期格式不对")
    try:
        weight = _float_or_none(request.form.get("weight_kg"), 0.5, 60)
        height = _float_or_none(request.form.get("height_cm"), 20, 150)
        head = _float_or_none(request.form.get("head_cm"), 20, 80)
    except ValueError as exc:
        return _err(f"测量值不对：{exc}")
    if weight is None and height is None and head is None:
        return _err("至少填一项：体重 / 身长 / 头围")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO growth_logs (date, weight_kg, height_cm, head_cm, note, record_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (date_str, weight, height, head, note, _record_by(), now, now),
    )
    db.commit()
    return _ok("已记录测量", default_next="/health?view=growth", undo={"op": "delete_row", "table": "growth_logs", "id": cur.lastrowid})


@bp.route("/records/growth/<int:rid>", methods=["POST"])
def update_growth(rid: int):
    """编辑生长测量。"""
    _get_row("growth_logs", rid)
    date_str = (request.form.get("date") or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        return _err("日期格式不对")
    try:
        weight = _float_or_none(request.form.get("weight_kg"), 0.5, 60)
        height = _float_or_none(request.form.get("height_cm"), 20, 150)
        head = _float_or_none(request.form.get("head_cm"), 20, 80)
    except ValueError as exc:
        return _err(f"测量值不对：{exc}")
    if weight is None and height is None and head is None:
        return _err("至少填一项：体重 / 身长 / 头围")
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    db.execute(
        "UPDATE growth_logs SET date = ?, weight_kg = ?, height_cm = ?, head_cm = ?, note = ?, updated_at = ? WHERE id = ?",
        (date_str, weight, height, head, note, utc_now(), rid),
    )
    db.commit()
    return _ok("已更新测量", default_next="/health?view=growth")


@bp.route("/records/growth/<int:rid>/delete", methods=["POST"])
def delete_growth(rid: int):
    """删除生长测量。"""
    _delete_row("growth_logs", rid)
    return _ok("已删除测量记录", default_next="/health?view=growth")


# ------------------------------------------------------------
# 用药记录与用药提醒
# ------------------------------------------------------------
@bp.route("/records/med", methods=["POST"])
def create_med():
    """新增用药记录；on 时按间隔生成一条定时提醒。"""
    drug = (request.form.get("drug") or "").strip()[:60]
    if not drug:
        return _err("药品 / 补剂名不能为空")
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return _err("时间格式不对")
    dose = (request.form.get("dose") or "").strip()[:60]
    note = (request.form.get("note") or "").strip()[:200]
    reminder_on = request.form.get("reminder") in ("1", "on", "true")
    interval = 6
    if reminder_on:
        try:
            interval = _int_or_none(request.form.get("interval_hours"), 1, 48) or 6
        except ValueError:
            interval = 6
        if interval not in MED_INTERVALS:
            interval = 6
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO med_logs (time, drug, dose, note, record_by, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
        (_to_utc_iso(dt), drug, dose, note, _record_by(), now, now),
    )
    rem_id = None
    if reminder_on:
        next_at = _to_utc_iso(dt + timedelta(hours=interval))
        rc = db.execute(
            "INSERT INTO med_reminders (drug, dose, interval_hours, next_at, active, created_at, updated_at) VALUES (?, ?, ?, ?, 1, ?, ?)",
            (drug, dose, interval, next_at, now, now),
        )
        rem_id = rc.lastrowid
    db.commit()
    msg = f"已记录 · {drug}" + (f" {dose}" if dose else "")
    if reminder_on:
        msg += f" · 下次 {_rel_day_of_utc(_to_utc_iso(dt + timedelta(hours=interval)))} {_hhmm(_to_utc_iso(dt + timedelta(hours=interval)))} 提醒"
    return _ok(
        msg,
        default_next="/health?view=med",
        undo={"op": "med_create", "log_id": cur.lastrowid, "reminder_id": rem_id},
    )


@bp.route("/records/med/<int:rid>", methods=["POST"])
def update_med(rid: int):
    """编辑用药记录。"""
    _get_row("med_logs", rid)
    drug = (request.form.get("drug") or "").strip()[:60]
    if not drug:
        return _err("药品 / 补剂名不能为空")
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return _err("时间格式不对")
    dose = (request.form.get("dose") or "").strip()[:60]
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    db.execute(
        "UPDATE med_logs SET time = ?, drug = ?, dose = ?, note = ?, updated_at = ? WHERE id = ?",
        (_to_utc_iso(dt), drug, dose, note, utc_now(), rid),
    )
    db.commit()
    return _ok(f"已更新 · {drug}" + (f" {dose}" if dose else ""))


@bp.route("/records/med/<int:rid>/delete", methods=["POST"])
def delete_med(rid: int):
    """删除用药记录。"""
    _delete_row("med_logs", rid)
    return _ok("已删除用药/补剂记录")


def _get_reminder(rid: int):
    """按 id 取一条用药提醒，不存在 404。"""
    return _get_row("med_reminders", rid)


@bp.route("/records/med-reminders/<int:rid>/take", methods=["POST"])
def take_reminder(rid: int):
    """已服：生成用药记录 + 下次时间从此刻顺延一个间隔（可撤销）。"""
    rem = _get_reminder(rid)
    db = get_db()
    now = utc_now()
    by = _record_by()
    cur = db.execute(
        "INSERT INTO med_logs (time, drug, dose, note, record_by, created_at, updated_at) VALUES (?, ?, ?, '', ?, ?, ?)",
        (now, rem["drug"], rem["dose"] or "", by, now, now),
    )
    next_at = _to_utc_iso(datetime.now(SHANGHAI) + timedelta(hours=int(rem["interval_hours"])))
    db.execute("UPDATE med_reminders SET next_at = ?, active = 1, updated_at = ? WHERE id = ?", (next_at, now, rid))
    db.commit()
    return _ok(
        f"已服 · {rem['drug']} · 下次 {_rel_day_of_utc(next_at)} {_hhmm(next_at)}",
        default_next="/",
        undo={"op": "med_take", "log_id": cur.lastrowid, "reminder_id": rid, "prev_next": rem["next_at"]},
    )


@bp.route("/records/med-reminders/<int:rid>/skip", methods=["POST"])
def skip_reminder(rid: int):
    """跳过这次：只顺延下次时间，不生成记录（可撤销）。"""
    rem = _get_reminder(rid)
    db = get_db()
    prev_dt = _local_dt(rem["next_at"]) or datetime.now(SHANGHAI)
    next_at = _to_utc_iso(prev_dt + timedelta(hours=int(rem["interval_hours"])))
    db.execute("UPDATE med_reminders SET next_at = ?, updated_at = ? WHERE id = ?", (next_at, utc_now(), rid))
    db.commit()
    return _ok(
        f"已跳过这次 · 下次 {_rel_day_of_utc(next_at)} {_hhmm(next_at)}",
        default_next="/",
        undo={"op": "med_skip", "reminder_id": rid, "prev_next": rem["next_at"]},
    )


@bp.route("/records/med-reminders/<int:rid>/stop", methods=["POST"])
def stop_reminder(rid: int):
    """停止提醒（可撤销）。"""
    rem = _get_reminder(rid)
    db = get_db()
    db.execute("UPDATE med_reminders SET active = 0, updated_at = ? WHERE id = ?", (utc_now(), rid))
    db.commit()
    return _ok(
        f"已停止提醒 · {rem['drug']}",
        default_next="/",
        undo={"op": "med_stop", "reminder_id": rid},
    )


# ------------------------------------------------------------
# 疫苗记录
# ------------------------------------------------------------
@bp.route("/records/vaccine", methods=["POST"])
def create_vaccine():
    """新增接种记录；规划内疫苗（item_id）锁定名称与剂次，且同一剂只保留一条。"""
    item_id = (request.form.get("item_id") or "").strip() or None
    date_str = (request.form.get("date") or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        return _err("接种日期格式不对", default_next="/health?view=vax")
    site = (request.form.get("site") or "").strip()[:80]
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    now = utc_now()
    if item_id:
        item = VAX_BY_ID.get(item_id)
        if not item:
            return _err("疫苗条目不在计划内", default_next="/health?view=vax")
        name, dose = item["name"], item["dose"]
        existing = db.execute("SELECT id FROM vaccine_records WHERE item_id = ? LIMIT 1", (item_id,)).fetchone()
        if existing:
            db.execute(
                "UPDATE vaccine_records SET date = ?, site = ?, note = ?, updated_at = ? WHERE id = ?",
                (date_str, site, note, now, existing["id"]),
            )
            db.commit()
            return _ok(f"已更新 · {name} 第 {dose} 剂", default_next="/health?view=vax")
        cur = db.execute(
            "INSERT INTO vaccine_records (item_id, name, dose_no, date, site, note, record_by, created_at, updated_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (item_id, name, dose, date_str, site, note, _record_by(), now, now),
        )
        db.commit()
        return _ok(
            f"已记录 · {name} 第 {dose} 剂",
            default_next="/health?view=vax",
            undo={"op": "delete_row", "table": "vaccine_records", "id": cur.lastrowid},
        )
    name = (request.form.get("name") or "").strip()[:60]
    if not name:
        return _err("先填疫苗名称", default_next="/health?view=vax")
    try:
        dose = _int_or_none(request.form.get("dose_no") or "1", 1, 10) or 1
    except ValueError:
        dose = 1
    cur = db.execute(
        "INSERT INTO vaccine_records (item_id, name, dose_no, date, site, note, record_by, created_at, updated_at) "
        "VALUES (NULL, ?, ?, ?, ?, ?, ?, ?, ?)",
        (name, dose, date_str, site, note, _record_by(), now, now),
    )
    db.commit()
    return _ok(
        f"已记录 · {name} 第 {dose} 剂",
        default_next="/health?view=vax",
        undo={"op": "delete_row", "table": "vaccine_records", "id": cur.lastrowid},
    )


@bp.route("/records/vaccine/<int:rid>", methods=["POST"])
def update_vaccine(rid: int):
    """编辑接种记录（规划内疫苗不允许改名称 / 剂次）。"""
    rec = _get_row("vaccine_records", rid)
    date_str = (request.form.get("date") or "").strip()
    try:
        date.fromisoformat(date_str)
    except ValueError:
        return _err("接种日期格式不对", default_next="/health?view=vax")
    site = (request.form.get("site") or "").strip()[:80]
    note = (request.form.get("note") or "").strip()[:200]
    db = get_db()
    if rec["item_id"]:
        db.execute(
            "UPDATE vaccine_records SET date = ?, site = ?, note = ?, updated_at = ? WHERE id = ?",
            (date_str, site, note, utc_now(), rid),
        )
    else:
        name = (request.form.get("name") or "").strip()[:60]
        if not name:
            return _err("先填疫苗名称", default_next="/health?view=vax")
        try:
            dose = _int_or_none(request.form.get("dose_no") or "1", 1, 10) or 1
        except ValueError:
            dose = 1
        db.execute(
            "UPDATE vaccine_records SET name = ?, dose_no = ?, date = ?, site = ?, note = ?, updated_at = ? WHERE id = ?",
            (name, dose, date_str, site, note, utc_now(), rid),
        )
    db.commit()
    return _ok("已更新接种记录", default_next="/health?view=vax")


@bp.route("/records/vaccine/<int:rid>/delete", methods=["POST"])
def delete_vaccine(rid: int):
    """删除接种记录。"""
    _delete_row("vaccine_records", rid)
    return _ok("已删除接种记录", default_next="/health?view=vax")


# ------------------------------------------------------------
# 宝宝出生日期
# ------------------------------------------------------------
@bp.route("/settings/birth-date", methods=["POST"])
def set_birth_date():
    """设置或清空宝宝出生日期（未出生可先不填）。"""
    action = request.form.get("action") or ""
    raw = (request.form.get("birth_date") or "").strip()
    if action == "clear" or raw == "":
        _set_birth(None)
        return _ok("已清空宝宝出生日期")
    try:
        d = date.fromisoformat(raw)
    except ValueError:
        return _err("出生日期格式不对")
    _set_birth(d.isoformat())
    flash(f"已设置宝宝出生日期：{d.year}年{d.month}月{d.day}日", "ok")
    session.pop("undo", None)
    return redirect(safe_next("/"))


# ------------------------------------------------------------
# 撤销（toast 的「撤销」按钮）
# ------------------------------------------------------------
@bp.route("/records/undo", methods=["POST"])
def undo():
    """撤销上一步创建 / 提醒操作（服务端会话里只保留最近一次）。"""
    payload = session.pop("undo", None)
    target = safe_next("/")
    if not payload:
        flash("没有可撤销的操作。", "info")
        return redirect(target)
    op = payload.get("op")
    db = get_db()
    now = utc_now()
    if op == "delete_row":
        table = payload.get("table")
        if table in UNDO_DELETE_TABLES:
            db.execute(f"DELETE FROM {table} WHERE id = ?", (payload.get("id"),))
    elif op == "sleep_reopen":
        db.execute("UPDATE sleep_sessions SET end_at = NULL, updated_at = ? WHERE id = ?", (now, payload.get("id")))
    elif op == "med_create":
        db.execute("DELETE FROM med_logs WHERE id = ?", (payload.get("log_id"),))
        if payload.get("reminder_id"):
            db.execute("DELETE FROM med_reminders WHERE id = ?", (payload.get("reminder_id"),))
    elif op == "med_take":
        db.execute("DELETE FROM med_logs WHERE id = ?", (payload.get("log_id"),))
        db.execute(
            "UPDATE med_reminders SET next_at = ?, updated_at = ? WHERE id = ?",
            (payload.get("prev_next"), now, payload.get("reminder_id")),
        )
    elif op == "med_skip":
        db.execute(
            "UPDATE med_reminders SET next_at = ?, updated_at = ? WHERE id = ?",
            (payload.get("prev_next"), now, payload.get("reminder_id")),
        )
    elif op == "med_stop":
        db.execute("UPDATE med_reminders SET active = 1, updated_at = ? WHERE id = ?", (now, payload.get("reminder_id")))
    db.commit()
    flash("已撤销。", "ok")
    next_url = payload.get("next") or target
    if not str(next_url).startswith("/") or str(next_url).startswith("//"):
        next_url = target
    return redirect(next_url)


# ------------------------------------------------------------
# 健康页
# ------------------------------------------------------------
def _chart_data(records: list[dict], metric_key: str) -> dict | None:
    """把某指标按日期排序，算出 SVG 折线图坐标（少于 2 个点返回 None）。"""
    m = GROWTH_METRICS[metric_key]
    pts = sorted(
        [(r["date"], r[m["field"]]) for r in records if r.get(m["field"]) is not None],
        key=lambda p: p[0],
    )
    if len(pts) < 2:
        return None
    W, H, L, R, T, B = 320.0, 168.0, 36.0, 18.0, 22.0, 28.0
    vals = [p[1] for p in pts]
    vmin, vmax = min(vals), max(vals)
    span = max(vmax - vmin, 0.5)
    vmin -= span * 0.3
    vmax += span * 0.3

    def X(i):
        return L + (W - L - R) * (i / (len(pts) - 1))

    def Y(v):
        return T + (H - T - B) * (1 - (v - vmin) / (vmax - vmin))

    grid = []
    for i in range(4):
        v = vmin + (vmax - vmin) * (i / 3)
        grid.append({"y": round(Y(v), 1), "label": _fmt_num(round(v, 1))})
    xy = [(round(X(i), 1), round(Y(p[1]), 1)) for i, p in enumerate(pts)]
    line = " ".join(f"{'M' if i == 0 else 'L'}{x} {y}" for i, (x, y) in enumerate(xy))
    area = f"{line} L{xy[-1][0]} {H - B} L{xy[0][0]} {H - B} Z"
    dots = [{"x": x, "y": y, "last": i == len(xy) - 1} for i, (x, y) in enumerate(xy)]
    last_v = pts[-1][1]
    return {
        "grid": grid,
        "line": line,
        "area": area,
        "dots": dots,
        "last_label": f"{_fmt_num(last_v)} {m['unit']}",
        "last_x": xy[-1][0] - 8,
        "last_y": xy[-1][1] - 12,
        "first_date": _fmt_date_short(pts[0][0]),
        "last_date": _fmt_date_short(pts[-1][0]),
        "L": L,
        "R": R,
        "B": B,
        "W": W,
        "H": H,
    }


def _health_context(view: str, metric: str) -> dict:
    """组装健康页数据：生长 / 疫苗 / 用药三段。"""
    db = get_db()
    if view not in ("growth", "vax", "med"):
        view = "growth"
    if metric not in GROWTH_METRICS:
        metric = "weight"
    birth = _get_birth()
    age = _age_texts(birth)

    # 生长
    rows = [dict(r) for r in db.execute("SELECT * FROM growth_logs ORDER BY date DESC, id DESC").fetchall()]
    if rows:
        latest = dict(rows[0])
        for k in ("weight_kg", "height_cm", "head_cm"):
            latest[k + "_text"] = _fmt_num(latest[k]) if latest[k] is not None else "—"
        latest["date_text"] = _fmt_date_short(latest["date"])
    else:
        latest = None
    growth_rows = []
    for r in rows:
        parts = []
        if r["weight_kg"] is not None:
            parts.append(f"体重 {_fmt_num(r['weight_kg'])}kg")
        if r["height_cm"] is not None:
            parts.append(f"身长 {_fmt_num(r['height_cm'])}cm")
        if r["head_cm"] is not None:
            parts.append(f"头围 {_fmt_num(r['head_cm'])}cm")
        growth_rows.append(
            {
                **r,
                "date_text": _fmt_date_short(r["date"]),
                "weight_in": _fmt_num(r["weight_kg"]),
                "height_in": _fmt_num(r["height_cm"]),
                "head_in": _fmt_num(r["head_cm"]),
                "values_text": " · ".join(parts),
            }
        )
    chart = _chart_data(rows, metric)

    # 疫苗
    vax = _vax_plan(birth)

    # 用药
    med_rows = []
    now = datetime.now(SHANGHAI)
    for r in db.execute("SELECT * FROM med_reminders WHERE active = 1 ORDER BY next_at, id").fetchall():
        nd = _local_dt(r["next_at"])
        diff_min = int(round((nd - now).total_seconds() / 60)) if nd else 0
        if diff_min >= 0:
            rel = "马上到时间" if diff_min < 1 else (f"还有 {diff_min} 分钟" if diff_min < 60 else f"还有 {diff_min // 60} 小时" + (f" {diff_min % 60} 分" if diff_min % 60 else ""))
        else:
            m = -diff_min
            rel = f"已超 {m} 分钟" if m < 60 else f"已超 {m // 60} 小时"
        med_rows.append(
            {
                **dict(r),
                "next_text": f"{_rel_day_of_utc(r['next_at'])} {_hhmm(r['next_at'])}",
                "rel_text": rel,
            }
        )
    med_logs = []
    for r in db.execute("SELECT * FROM med_logs ORDER BY time DESC, id DESC").fetchall():
        med_logs.append(
            {
                **dict(r),
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "day_label": _rel_day_of_utc(r["time"]),
            }
        )

    return {
        "active_tab": "health",
        "view": view,
        "metric": metric,
        "metrics": list(GROWTH_METRICS.values()),
        "birth": birth or "",
        "age": age,
        "latest": latest,
        "growth_rows": growth_rows,
        "chart": chart,
        "vax": vax,
        "med_reminders": med_rows,
        "med_logs": med_logs,
        "med_intervals": MED_INTERVALS,
        "med_quick": MED_QUICK,
        "vax_program": VAX_PROGRAM,
    }


@bp.route("/health")
def health():
    """健康页：生长 / 疫苗 / 用药。"""
    view = (request.args.get("view") or "growth").strip()
    metric = (request.args.get("metric") or "weight").strip()
    return render_template("health.html", **_health_context(view, metric))
