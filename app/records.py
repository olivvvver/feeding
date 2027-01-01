"""M2 记录与健康模块：喂奶 / 睡眠 / 尿布 / 生长 / 疫苗 / 用药 + 首页站内提醒 + 纸尿裤资产。

页面（服务端渲染）：
    /              记录页（今天；?date=YYYY-MM-DD 查看历史）
    /health        健康页（?view=growth|vax|med|temp）
    /stats         统计页（资产库：奶粉 / 纸尿裤多商品、默认扣减、转奶阶段、成本、预警）

动作（POST 表单 + 重定向，刚保存的记录可在 toast 里撤销）：
    喂奶 / 睡眠 / 尿布 / 生长 / 体温的增删改，纸尿裤入库与校准与设置，
    用药与用药提醒，疫苗接种记录，宝宝生日，撤销入口。
时间：库内一律 UTC ISO 8601；表单提交的本地时间用 Asia/Shanghai 的 YYYY-MM-DDTHH:MM。
"""

from __future__ import annotations

import json
import math
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

from flask import (
    Blueprint,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)

from .db import get_db, utc_now
from .helpers import get_home_actions, get_setting, safe_next, set_setting, to_shanghai

bp = Blueprint("records", __name__)

SHANGHAI = ZoneInfo("Asia/Shanghai")

# 喂奶类型 / 尿布字段 / 生长指标（与 schema 注释一致）
FEED_TYPES = {"breast_milk": "母乳", "formula": "奶粉"}
# 尿布：排泄与状态（湿 / 脏 / 混合）
DIAPER_STATUS = {"wet": "小便 · 湿", "dirty": "大便 · 脏", "mixed": "小便+大便 · 混合"}
DIAPER_STATUS_SHORT = {"wet": "小便", "dirty": "大便", "mixed": "混合"}
# 尿布：尿色（仅「湿」）
URINE_COLORS = {"normal": "正常", "yellow": "黄色", "red": "红色", "tea": "茶色", "milky": "乳白色"}
# 尿布：便色（「脏」/「混合」），DOTS 为界面圆点色值
STOOL_COLORS = {
    "golden": "金黄",
    "yellow_green": "黄绿",
    "brown_yellow": "棕黄",
    "brown": "棕褐",
    "brown_green": "棕绿",
    "dark_green": "深绿",
    "black": "墨绿/黑",
    "dark_red": "暗红",
    "gray_white": "灰白",
    "green": "绿色",
}
STOOL_COLOR_DOTS = {
    "golden": "#E3B341",
    "yellow_green": "#B7B23C",
    "brown_yellow": "#BE8E3E",
    "brown": "#8A5A2B",
    "brown_green": "#7C7B3B",
    "dark_green": "#3E6B36",
    "black": "#2C2C2C",
    "dark_red": "#8E2E2E",
    "gray_white": "#D8D5CB",
    "green": "#4E8B3F",
}
# 尿布：大便性状（单选，仅「脏」/「混合」，默认软条状）
DIAPER_CONSISTENCIES = {
    "watery": "稀糊状",
    "egg_soup": "蛋花汤样",
    "thick": "粘稠",
    "soft_strip": "软条状",
    "hard": "干硬",
    "pellet": "羊粪蛋",
    "tarry": "柏油样",
    "soft": "软",
}
# 尿布：大便内容物（多选，仅「脏」/「混合」，默认不选）
DIAPER_CONTENTS = {"curd": "奶瓣", "bubble": "泡沫", "mucus": "粘液", "blood": "带血", "sour": "酸臭"}
# 尿布：事件（多选，仅「使用了」）
DIAPER_EVENTS = {"leak_piss": "漏尿", "leak_poop": "漏便"}
# 纸尿裤：流水类型中文
DIAPER_EVENT_KINDS = {"stock_in": "囤货入库", "consume": "记录扣减", "calibrate": "库存校准"}
# 纸尿裤：入库 / 校准片数上限（防误输入）
DIAPER_PIECES_MAX = 9999
# 奶粉段位（单选，可不选）
MILK_STAGES = ("1段", "2段", "3段")
# 奶粉每罐克数默认值（表单留空时后端也按此落库）
MILK_CAN_GRAMS_DEFAULT = 800.0
# 奶粉：流水类型中文
MILK_EVENT_KINDS = {"stock_in": "囤货入库", "open": "新开一罐", "consume": "喂奶扣减", "calibrate": "库存校准"}
# 资产库设置键（settings 表）
SETTING_MILK_TRANSITION = "milk_transition"     # 转奶阶段开关：1=开 / 0=关
SETTING_DEFAULT_MILK = "default_milk_id"        # 默认扣减奶粉商品 id
SETTING_DEFAULT_DIAPER = "default_diaper_id"    # 默认扣减纸尿裤商品 id
SETTING_ACTIVITY_CUSTOM = "activity_custom_items"  # 活动自定义常用项目（JSON 字符串数组）
SETTING_NURSING_ONGOING = "nursing_ongoing"  # 进行中的亲喂正计时（JSON：start_utc/side/by）
NURSING_SIDES = {"left": "左", "right": "右", "both": "左右"}  # 亲喂侧别标签
# 活动项目预设 14 项（自定义常用项存 settings，追加显示在后）
ACTIVITY_PRESET_ITEMS = (
    "黑白卡", "抬头练习", "翻身练习", "追视训练", "抓握训练",
    "亲子互动", "户外散步", "音乐律动", "公园遛弯", "推车出行",
    "户外晒太阳", "逛商场", "游乐场", "亲子游泳",
)
MED_INTERVALS = (4, 6, 8, 12, 24)
MED_QUICK = ("布洛芬混悬液", "对乙酰氨基酚滴剂", "维生素D3滴剂", "益生菌", "西甲硅油")
GROWTH_METRICS = {
    "weight": {"key": "weight", "label": "体重", "unit": "kg", "field": "weight_kg"},
    "height": {"key": "height", "label": "身长", "unit": "cm", "field": "height_cm"},
    "head": {"key": "head", "label": "头围", "unit": "cm", "field": "head_cm"},
}
TEMP_METHODS = ("耳温", "额温", "腋温", "肛温", "口温")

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
    "temp_logs",
    "med_logs",
    "vaccine_records",
    "med_reminders",
    "activity_logs",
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


def _is_night_feed(utc_iso: str | None) -> bool:
    """是否夜奶：上海本地时间 00:00–06:00（含 00:00，不含 06:00）。"""
    dt = _local_dt(utc_iso)
    return dt is not None and dt.hour < 6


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


def _get_baby_name() -> str | None:
    """读取宝宝名字，未设置返回 None。"""
    row = get_db().execute("SELECT name FROM baby_profile WHERE id = 1").fetchone()
    return (row["name"] or "").strip() or None if row else None


def _set_baby_name(name: str | None) -> None:
    """写入/清空宝宝名字（单行 id=1，与出生日期同一行）。"""
    db = get_db()
    now = utc_now()
    db.execute(
        "INSERT INTO baby_profile (id, name, created_at, updated_at) VALUES (1, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET name = excluded.name, updated_at = excluded.updated_at",
        (name, now, now),
    )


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
        return {"set": True, "born": False, "age_line": f"预产 {bd.month}月{bd.day}日 · 还没出生", "age_short": ""}    # 月龄按「满月」对齐：先算总月数，再扣掉还没到生日当天的那个月，剩余天数从对齐日算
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
        "age_line": f"{days // 7} 周 {days % 7} 天",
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


# ------------------------------------------------------------
# 尿布与纸尿裤资产（单商品、单一总库存）
# ------------------------------------------------------------
def _csv_pick(raw: str | None, allowed: dict) -> list[str]:
    """把逗号分隔的多选值拆成合法且去重的键列表（非法值直接丢弃）。"""
    out: list[str] = []
    for part in (raw or "").split(","):
        key = part.strip()
        if key in allowed and key not in out:
            out.append(key)
    return out


def _diaper_color_label(status: str, color: str) -> str:
    """按排泄状态取颜色中文：湿查尿色，脏 / 混合查便色。"""
    table = URINE_COLORS if status == "wet" else STOOL_COLORS
    return table.get(color or "", "")


def _diaper_display(r) -> dict:
    """把一行 diaper_logs 转成时间线与展示用的字段（标签、详情、标签列表）。"""
    status = r["status"]
    label = DIAPER_STATUS.get(status, "尿布")
    parts: list[str] = []
    color_label = _diaper_color_label(status, r["color"] or "")
    if color_label:
        parts.append(color_label)
    if status != "wet":
        cons_label = DIAPER_CONSISTENCIES.get(r["consistency"] or "", "")
        if cons_label:
            parts.append(cons_label)
        contents = [DIAPER_CONTENTS[k] for k in _csv_pick(r["contents"], DIAPER_CONTENTS)]
        if contents:
            parts.append("、".join(contents))
    used = bool(r["used_diaper"])
    event_labels = [DIAPER_EVENTS[k] for k in _csv_pick(r["events"], DIAPER_EVENTS)] if used else []
    return {
        "label": label,
        "details": " · ".join(parts),
        "event_labels": event_labels,
        "used": used,
        "used_text": "1" if used else "0",
    }


def _diaper_products(db=None, include_inactive: bool = False):
    """纸尿裤商品列表（默认只取在用，按 id 升序）。"""
    db = db or get_db()
    sql = "SELECT * FROM diaper_skus"
    if not include_inactive:
        sql += " WHERE active = 1"
    sql += " ORDER BY id"
    return db.execute(sql).fetchall()


def _diaper_by_id(db, sku_id):
    """按 id 取纸尿裤商品；不存在返回 None。"""
    try:
        sid = int(sku_id)
    except (TypeError, ValueError):
        return None
    return db.execute("SELECT * FROM diaper_skus WHERE id = ?", (sid,)).fetchone()


def _default_diaper(db=None, create: bool = True):
    """默认扣减的纸尿裤商品：设置里指向的在用商品 → 首款在用 →（create 时）自动建默认「纸尿裤」。

    非在用商品被停用后，若设置里还指着它，会自动改指第一款在用商品。
    """
    db = db or get_db()
    rows = _diaper_products(db)
    if not rows and create:
        now = utc_now()
        cur = db.execute(
            "INSERT INTO diaper_skus (name, pieces_per_pack, low_days_threshold, active, created_at, updated_at) "
            "VALUES ('纸尿裤', 0, 3, 1, ?, ?)",
            (now, now),
        )
        db.commit()
        rows = _diaper_products(db)
    if not rows:
        return None
    ids = [r["id"] for r in rows]
    cur_raw = get_setting(SETTING_DEFAULT_DIAPER) or ""
    try:
        cur_id = int(cur_raw)
    except ValueError:
        cur_id = None
    if cur_id in ids:
        return next(r for r in rows if r["id"] == cur_id)
    pick = rows[0]
    set_setting(SETTING_DEFAULT_DIAPER, str(pick["id"]))
    db.commit()
    return pick


def _ensure_diaper_sku(db=None):
    """兼容旧调用：取默认扣减的纸尿裤商品（等价于 _default_diaper）。"""
    return _default_diaper(db, create=True)


def _diaper_balance(db, sku_id: int) -> int:
    """某纸尿裤商品当前总余片（流水求和，允许为负）。"""
    row = db.execute(
        "SELECT COALESCE(SUM(pieces), 0) AS n FROM diaper_events WHERE sku_id = ?", (sku_id,)
    ).fetchone()
    return int(row["n"] or 0)


def _yuan(cents: int) -> str:
    """分 → 人民币展示字符串（去掉多余的小数 0）。"""
    text = f"{cents / 100:.2f}"
    if text.endswith("0"):
        text = text[:-1]
    if text.endswith(".0"):
        text = text[:-2]
    return "¥" + text


def _price_cents_from_form(raw: str | None) -> int | None:
    """读取「元 / 片」单价文本 → 分（空 → None）；非法抛 ValueError。"""
    text = (raw or "").strip()
    if text == "":
        return None
    try:
        val = float(text)
    except ValueError as exc:
        raise ValueError("单价格式不对") from exc
    if not math.isfinite(val) or val < 0 or val > 9999:
        raise ValueError("单价超出范围")
    return int(round(val * 100))


def _per_piece_cents(pack_price_cents: int | None, pieces_per_pack: int | None) -> int | None:
    """每包价格 ÷ 每包片数 → 每片成本（分，四舍五入）；缺一项返回 None。"""
    if pack_price_cents is None or not pieces_per_pack or pieces_per_pack <= 0:
        return None
    return int(round(pack_price_cents / pieces_per_pack))


def _diaper_asset(db, sku) -> dict:
    """计算纸尿裤资产指标：余片、近 7 天已用与日均、剩余天数、预警、成本。"""
    pieces = _diaper_balance(db, sku["id"])
    today = _today_local()
    start_utc, _ = _day_bounds_utc(today - timedelta(days=6))
    _, end_utc = _day_bounds_utc(today)
    # 近 7 天只统计「使用了尿布」的记录（与扣减口径一致）
    rows = db.execute(
        "SELECT time FROM diaper_logs WHERE used_diaper = 1 AND time >= ? AND time < ?",
        (start_utc, end_utc),
    ).fetchall()
    used7 = len(rows)
    sample_days = len({_local_date(r["time"]) for r in rows})
    avg_daily = round(used7 / 7, 1) if sample_days >= 3 else None
    if avg_daily:
        days = max(0, int(math.floor(pieces / avg_daily))) if pieces > 0 else 0
    else:
        days = None
    threshold = int(sku["low_days_threshold"] or 3)
    low_days = days is not None and days <= threshold
    pack_price_cents = sku["pack_price_cents"]
    pieces_per_pack = int(sku["pieces_per_pack"] or 0)
    price_cents = _per_piece_cents(pack_price_cents, pieces_per_pack)
    has_price = price_cents is not None
    stock_value_text = _yuan(pieces * price_cents) if has_price and pieces > 0 else ""
    spent_row = db.execute(
        "SELECT COALESCE(SUM(-pieces * unit_price_cents), 0) AS n FROM diaper_events "
        "WHERE sku_id = ? AND kind = 'consume' AND unit_price_cents IS NOT NULL",
        (sku["id"],),
    ).fetchone()
    spent_cents = int(spent_row["n"] or 0)
    pct = 0
    if pieces > 0:
        # 进度条：当前余片占「当前余片 + 近 7 天已用」的比例，直观看到消耗水位
        total_ref = pieces + used7
        pct = int(round(pieces / total_ref * 100)) if total_ref > 0 else 0
    return {
        "sku_id": sku["id"],
        "name": sku["name"] or "纸尿裤",
        "pieces": pieces,
        "balance_text": f"{pieces} 片",
        "shortage": -pieces if pieces < 0 else 0,
        "used7": used7,
        "sample_days": sample_days,
        "avg_daily": avg_daily,
        "avg_text": _fmt_num(avg_daily) if avg_daily is not None else "—",
        "days": days,
        "days_text": str(days) if days is not None else "—",
        "low_days": low_days,
        "threshold": threshold,
        "has_price": has_price,
        "pack_price_text": _yuan(pack_price_cents) if has_price else "",
        "per_piece_text": f"¥{pack_price_cents / pieces_per_pack / 100:.2f}" if has_price else "",
        "pieces_per_pack": pieces_per_pack,
        "stock_value_text": stock_value_text,
        "spent_text": _yuan(spent_cents) if spent_cents else "",
        "pct": pct,
    }


def _diaper_event_rows(db, sku_id: int, limit: int = 30) -> list[dict]:
    """纸尿裤流水（最近 limit 条，含入库 / 扣减 / 校准）。"""
    out = []
    for e in db.execute(
        "SELECT * FROM diaper_events WHERE sku_id = ? ORDER BY time DESC, id DESC LIMIT ?",
        (sku_id, limit),
    ).fetchall():
        row = dict(e)
        row["kind_label"] = DIAPER_EVENT_KINDS.get(row["kind"], row["kind"])
        row["time_text"] = f"{_rel_day_of_utc(row['time'])} {_hhmm(row['time'])}"
        p = int(row["pieces"] or 0)
        row["pieces_text"] = f"+{p}" if p > 0 else str(p)
        row["price_text"] = _yuan(row["unit_price_cents"]) if row["unit_price_cents"] is not None else ""
        out.append(row)
    return out


# ------------------------------------------------------------
# 奶粉资产：多款商品、每款独立库存（当前开罐罐 + 未开封罐）
# ------------------------------------------------------------
def _milk_products(db=None, include_inactive: bool = False):
    """奶粉商品列表（默认只取在用，按 id 升序）。"""
    db = db or get_db()
    sql = "SELECT * FROM milk_products"
    if not include_inactive:
        sql += " WHERE active = 1"
    sql += " ORDER BY id"
    return db.execute(sql).fetchall()


def _milk_by_id(db, product_id):
    """按 id 取奶粉商品；不存在返回 None。"""
    try:
        pid = int(product_id)
    except (TypeError, ValueError):
        return None
    return db.execute("SELECT * FROM milk_products WHERE id = ?", (pid,)).fetchone()


def _default_milk(db=None):
    """默认扣减的奶粉商品：设置指向的在用商品 → 第一款在用；没有任何在用商品时返回 None。"""
    db = db or get_db()
    rows = _milk_products(db)
    if not rows:
        return None
    ids = [r["id"] for r in rows]
    cur_raw = get_setting(SETTING_DEFAULT_MILK) or ""
    try:
        cur_id = int(cur_raw)
    except ValueError:
        cur_id = None
    if cur_id in ids:
        return next(r for r in rows if r["id"] == cur_id)
    pick = rows[0]
    set_setting(SETTING_DEFAULT_MILK, str(pick["id"]))
    db.commit()
    return pick


def _milk_transition(db=None) -> bool:
    """当前是否处于转奶阶段（转奶阶段喂奶时手动选奶粉，否则扣默认款）。"""
    if db is not None:
        row = db.execute("SELECT value FROM settings WHERE key = ?", (SETTING_MILK_TRANSITION,)).fetchone()
        return bool(row and row["value"] == "1")
    return get_setting(SETTING_MILK_TRANSITION) == "1"


def _milk_total_grams(db, product) -> float:
    """某款奶粉总余量（克）= 当前开罐余量 + 未开封罐数 × 每罐克数；可为负（缺口）。"""
    can_grams = float(product["can_grams"] or 0)
    sealed = db.execute(
        "SELECT COUNT(*) AS n FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (product["id"],)
    ).fetchone()["n"]
    opened = db.execute(
        "SELECT remaining_grams FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
        (product["id"],),
    ).fetchone()
    current = float(opened["remaining_grams"]) if opened else 0.0
    return round(sealed * can_grams + current, 2)


def _milk_asset(db, p) -> dict:
    """计算某款奶粉的资产指标：余量、当前罐、近 7 天日均与剩余天数、开罐临期、成本、预警。"""
    can_grams = float(p["can_grams"] or 0)
    sealed = db.execute(
        "SELECT COUNT(*) AS n FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (p["id"],)
    ).fetchone()["n"]
    opened = db.execute(
        "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
        (p["id"],),
    ).fetchone()
    current_grams = float(opened["remaining_grams"]) if opened else 0.0
    total_grams = round(sealed * can_grams + current_grams, 2)
    today = _today_local()
    start_utc, _ = _day_bounds_utc(today - timedelta(days=6))
    _, end_utc = _day_bounds_utc(today)
    evs = db.execute(
        "SELECT time, grams FROM milk_events WHERE product_id = ? AND kind = 'consume' AND time >= ? AND time < ?",
        (p["id"], start_utc, end_utc),
    ).fetchall()
    used7 = round(sum(float(e["grams"] or 0) for e in evs), 1)
    sample_days = len({_local_date(e["time"]) for e in evs})
    avg_daily = round(used7 / 7, 1) if sample_days >= 3 else None
    if avg_daily:
        days = max(0, int(math.floor(total_grams / avg_daily))) if total_grams > 0 else 0
    else:
        days = None
    low_days = days is not None and days <= int(p["low_days_threshold"] or 3)
    low_cans = sealed <= int(p["low_can_threshold"] or 0)
    shelf_left = None
    near_expiry = False
    expired = False
    if opened is not None and opened["opened_at"]:
        od = _local_date(opened["opened_at"])
        if od:
            shelf_left = int(p["open_shelf_days"] or 28) - (today - od).days
            expired = shelf_left < 0
            near_expiry = shelf_left <= int(p["open_shelf_warn_days"] or 3)
    shortage = total_grams <= 0
    warn = shortage or low_days or low_cans or near_expiry or expired
    price_cents = p["price_cents"]
    has_price = price_cents is not None
    per_scoop_text = ""
    if has_price and can_grams > 0:
        per_scoop_text = f"¥{price_cents / can_grams * float(p['scoop_grams'] or 0) / 100:.2f}"
    stock_value_text = _yuan(int(round(total_grams / can_grams * price_cents))) if has_price and can_grams > 0 and total_grams > 0 else ""
    spent_row = db.execute(
        "SELECT COALESCE(SUM(cost_cents), 0) AS n FROM milk_events WHERE product_id = ? AND kind = 'consume' AND cost_cents IS NOT NULL",
        (p["id"],),
    ).fetchone()
    spent_cents = int(spent_row["n"] or 0)
    current_can_spent_text = ""
    if opened is not None and has_price and can_grams > 0:
        consumed = max(0.0, can_grams - current_grams)
        current_can_spent_text = _yuan(int(round(consumed / can_grams * price_cents)))
    pct = int(round(max(0.0, min(1.0, current_grams / can_grams)) * 100)) if can_grams > 0 else 0
    cans_equiv = round(total_grams / can_grams, 1) if can_grams > 0 else 0
    return {
        "product": p,
        "name": p["name"],
        "stage": p["stage"] or "",
        "can_grams": can_grams,
        "can_grams_text": _fmt_num(can_grams),
        "sealed": sealed,
        "opened": dict(opened) if opened else None,
        "current_grams": current_grams,
        "current_grams_text": _fmt_num(round(current_grams, 1)),
        "total_grams": total_grams,
        "total_grams_text": _fmt_num(round(total_grams, 1)),
        "cans_text": _fmt_num(max(0, cans_equiv)),
        "used7": used7,
        "used7_text": _fmt_num(used7),
        "avg_daily": avg_daily,
        "avg_text": _fmt_num(avg_daily) if avg_daily is not None else "—",
        "days": days,
        "days_text": str(days) if days is not None else "—",
        "low_days": low_days,
        "low_days_threshold": int(p["low_days_threshold"] or 3),
        "low_cans": low_cans,
        "low_can_threshold": int(p["low_can_threshold"] or 0),
        "shelf_left": shelf_left,
        "shelf_left_text": (str(shelf_left) if shelf_left is not None else "—"),
        "near_expiry": near_expiry,
        "expired": expired,
        "shortage": shortage,
        "shortage_grams": round(-total_grams, 1) if total_grams < 0 else 0,
        "warn": warn,
        "has_price": has_price,
        "price_text": _yuan(price_cents) if has_price else "",
        "per_scoop_text": per_scoop_text,
        "stock_value_text": stock_value_text,
        "current_can_spent_text": current_can_spent_text,
        "spent_text": _yuan(spent_cents) if spent_cents else "",
        "pct": pct,
        "opened_at_text": (f"{_rel_day_label(_local_date(opened['opened_at']))} {_hhmm(opened['opened_at'])}" if opened is not None and opened["opened_at"] else ""),
        "scoop_rule_text": f"每 {_fmt_num(float(p['scoop_ml'] or 30))} ml = 1 勺 = {_fmt_num(float(p['scoop_grams'] or 4.5))} g",
        "open_shelf_days": int(p["open_shelf_days"] or 28),
        "open_shelf_warn_days": int(p["open_shelf_warn_days"] or 3),
    }


def _milk_event_rows(db, product_id: int, limit: int = 30) -> list[dict]:
    """奶粉流水（最近 limit 条：入库 / 开罐 / 喂奶扣减 / 校准）。"""
    out = []
    for e in db.execute(
        "SELECT * FROM milk_events WHERE product_id = ? ORDER BY time DESC, id DESC LIMIT ?",
        (product_id, limit),
    ).fetchall():
        row = dict(e)
        row["kind_label"] = MILK_EVENT_KINDS.get(row["kind"], row["kind"])
        row["time_text"] = f"{_rel_day_of_utc(row['time'])} {_hhmm(row['time'])}"
        grams = float(row["grams"] or 0)
        scoops = float(row["scoops"] or 0)
        cans = int(row["cans"] or 0)
        if row["kind"] == "consume":
            row["num_text"] = f"−{_fmt_num(round(grams, 1))} g（{_fmt_num(scoops)} 勺）"
            row["num_sign"] = "out"
        elif row["kind"] == "stock_in":
            row["num_text"] = f"+{cans} 罐（{_fmt_num(round(grams, 1))} g）"
            row["num_sign"] = "in"
        elif row["kind"] == "open":
            row["num_text"] = f"{_fmt_num(round(grams, 1))} g"
            row["num_sign"] = "in"
        else:
            row["num_text"] = f"{'+' if grams >= 0 else ''}{_fmt_num(round(grams, 1))} g"
            row["num_sign"] = "in" if grams >= 0 else "out"
        row["cost_text"] = _yuan(int(row["cost_cents"])) if row.get("cost_cents") is not None else ""
        out.append(row)
    return out


def _milk_take_grams(db, product, grams: float, time_utc: str) -> int | None:
    """按勺扣减总克数：优先扣当前开罐；不足自动开下一罐未开封的罐（结转缺口）。

    没有未开封罐且无库存时允许扣成负数（不放回任何库存）；返回本次扣减落在的罐 id。
    """
    can_grams = float(product["can_grams"] or 0)
    current = db.execute(
        "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
        (product["id"],),
    ).fetchone()
    need = float(grams)
    can_id = None
    rem = 0.0
    if current is not None and float(current["remaining_grams"]) > 0:
        can_id = current["id"]
        rem = float(current["remaining_grams"])
    else:
        sealed = db.execute(
            "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'sealed' ORDER BY id LIMIT 1",
            (product["id"],),
        ).fetchone()
        if sealed is not None:
            deficit = min(0.0, float(current["remaining_grams"])) if current is not None else 0.0
            if current is not None:
                db.execute(
                    "UPDATE milk_cans SET status = 'finished', finished_at = ? WHERE id = ?",
                    (time_utc, current["id"]),
                )
            rem = round(can_grams + deficit, 2)
            db.execute(
                "UPDATE milk_cans SET status = 'opened', opened_at = ?, remaining_grams = ? WHERE id = ?",
                (time_utc, rem, sealed["id"]),
            )
            can_id = sealed["id"]
        else:
            if current is None:
                cur = db.execute(
                    "INSERT INTO milk_cans (product_id, status, remaining_grams, opened_at, created_at) VALUES (?, 'opened', 0, ?, ?)",
                    (product["id"], time_utc, utc_now()),
                )
                can_id = cur.lastrowid
                rem = 0.0
            else:
                can_id = current["id"]
                rem = float(current["remaining_grams"])
    new_rem = round(rem - need, 2)
    if abs(new_rem) < 0.005:
        db.execute(
            "UPDATE milk_cans SET remaining_grams = 0, status = 'finished', finished_at = ? WHERE id = ?",
            (time_utc, can_id),
        )
    else:
        db.execute("UPDATE milk_cans SET remaining_grams = ? WHERE id = ?", (new_rem, can_id))
    return can_id


def _milk_deduct_feed(db, product, feed_log_id: int, amount_ml: int, time_utc: str, record_by: str) -> dict:
    """按奶量扣减奶粉：勺数 = ceil(奶量 ÷ 每勺 ml)（最少 1 勺），克数 = 勺数 × 每勺克数。"""
    scoop_ml = float(product["scoop_ml"] or 30) or 30.0
    scoop_grams = float(product["scoop_grams"] or 4.5) or 4.5
    scoops = max(1, int(math.ceil(int(amount_ml) / scoop_ml)))
    grams = round(scoops * scoop_grams, 2)
    can_id = _milk_take_grams(db, product, grams, time_utc)
    cost_cents = None
    price = product["price_cents"]
    if price is not None and float(product["can_grams"] or 0) > 0:
        cost_cents = int(round(grams / float(product["can_grams"]) * int(price)))
    db.execute(
        "INSERT INTO milk_events (product_id, can_id, time, kind, scoops, grams, cans, cost_cents, feed_log_id, note, record_by, created_at) "
        "VALUES (?, ?, ?, 'consume', ?, ?, 0, ?, ?, '', ?, ?)",
        (product["id"], can_id, time_utc, scoops, grams, cost_cents, feed_log_id, record_by, utc_now()),
    )
    return {"scoops": scoops, "grams": grams, "cost_cents": cost_cents}


def _milk_revert_feed(db, feed_log_id: int) -> None:
    """撤销某条喂奶记录的奶粉扣减：删 consume 流水并把克数退回该款的当前罐。"""
    events = db.execute(
        "SELECT * FROM milk_events WHERE feed_log_id = ? AND kind = 'consume' ORDER BY id", (feed_log_id,)
    ).fetchall()
    for ev in events:
        grams = float(ev["grams"] or 0)
        db.execute("DELETE FROM milk_events WHERE id = ?", (ev["id"],))
        if grams <= 0:
            continue
        can = db.execute(
            "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
            (ev["product_id"],),
        ).fetchone()
        if can is None:
            can = db.execute(
                "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'finished' ORDER BY finished_at DESC, id DESC LIMIT 1",
                (ev["product_id"],),
            ).fetchone()
        if can is not None:
            new_rem = round(float(can["remaining_grams"]) + grams, 2)
            if can["status"] == "finished" and new_rem > 0:
                db.execute(
                    "UPDATE milk_cans SET remaining_grams = ?, status = 'opened', finished_at = NULL, opened_at = COALESCE(opened_at, ?) WHERE id = ?",
                    (new_rem, ev["time"], can["id"]),
                )
            else:
                db.execute("UPDATE milk_cans SET remaining_grams = ? WHERE id = ?", (new_rem, can["id"]))
        else:
            db.execute(
                "INSERT INTO milk_cans (product_id, status, remaining_grams, opened_at, created_at) VALUES (?, 'opened', ?, ?, ?)",
                (ev["product_id"], grams, ev["time"], utc_now()),
            )


def _stats_context() -> dict:
    """统计页上下文：奶粉 / 纸尿裤多款商品、各自资产指标与最近流水、默认扣减与转奶开关。"""
    db = get_db()
    default_diaper = _default_diaper(db, create=True)
    default_milk = _default_milk(db)
    milks = []
    inactive_milks = []
    for p in _milk_products(db, include_inactive=True):
        if p["active"]:
            milks.append(
                {
                    "product": dict(p),
                    "asset": _milk_asset(db, p),
                    "events": _milk_event_rows(db, p["id"]),
                    "is_default": bool(default_milk and default_milk["id"] == p["id"]),
                }
            )
        else:
            has_ev = bool(
                db.execute("SELECT 1 FROM milk_events WHERE product_id = ? LIMIT 1", (p["id"],)).fetchone()
                or db.execute("SELECT 1 FROM feed_logs WHERE milk_product_id = ? LIMIT 1", (p["id"],)).fetchone()
            )
            inactive_milks.append({"product": dict(p), "has_records": has_ev})
    diapers = []
    inactive_diapers = []
    for d in _diaper_products(db, include_inactive=True):
        if d["active"]:
            diapers.append(
                {
                    "sku": dict(d),
                    "asset": _diaper_asset(db, d),
                    "events": _diaper_event_rows(db, d["id"]),
                    "is_default": bool(default_diaper and default_diaper["id"] == d["id"]),
                }
            )
        else:
            has_ev = bool(
                db.execute("SELECT 1 FROM diaper_events WHERE sku_id = ? LIMIT 1", (d["id"],)).fetchone()
                or db.execute("SELECT 1 FROM diaper_logs WHERE sku_id = ? LIMIT 1", (d["id"],)).fetchone()
            )
            inactive_diapers.append({"sku": dict(d), "has_records": has_ev})
    return {
        "active_tab": "stats",
        "milk_transition": _milk_transition(db),
        "milk_stages": MILK_STAGES,
        "milks": milks,
        "inactive_milks": inactive_milks,
        "diapers": diapers,
        "inactive_diapers": inactive_diapers,
        "default_milk_id": default_milk["id"] if default_milk else None,
        "default_diaper_id": default_diaper["id"] if default_diaper else None,
        "milk_products": [dict(r) for r in _milk_products(db)],
        "diaper_products": [dict(r) for r in _diaper_products(db)],
    }


# ------------------------------------------------------------
# 活动记录辅助函数（项目列表清洗、自定义常用项存取、表单读取校验）
# ------------------------------------------------------------
def _clean_activity_names(raw) -> list[str]:
    """把 JSON 数组字符串或列表清洗为去重后的项目名列表（每项 ≤ 20 字，最多 10 项）。"""
    data = raw
    if isinstance(raw, str):
        text = raw.strip()
        if not text:
            return []
        try:
            data = json.loads(text)
        except ValueError:
            data = text.split(",")
    if not isinstance(data, list):
        return []
    out: list[str] = []
    for item in data:
        name = str(item or "").strip()[:20]
        if name and name not in out:
            out.append(name)
    return out[:10]


def _activity_custom_items() -> list[str]:
    """读取用户自定义的活动常用项目（排除与预设重名的项）。"""
    raw = get_setting(SETTING_ACTIVITY_CUSTOM, "[]") or "[]"
    names = _clean_activity_names(raw)
    return [n for n in names[:30] if n not in ACTIVITY_PRESET_ITEMS]


def _read_activity_form() -> tuple[dict, str | None]:
    """读取并校验补录 / 编辑活动表单。

    规则（Q6）：
    * 时长（分钟，1~1440）是唯一真源，必填；
    * 结束时间可空：空则存 NULL（补录未填结束，不算进行中计时）；
    * 若填了结束时间且与「开始 + 时长」不一致，以时长为准自动对齐结束时间。
    """
    s = _parse_local(request.form.get("start"))
    if s is None:
        return {}, "请填写正确的开始时间"
    try:
        duration_min = _int_or_none(request.form.get("duration_min"), lo=1, hi=1440)
    except ValueError:
        duration_min = None
    if duration_min is None:
        return {}, "请填写活动时长（1～1440 分钟）"
    e_raw = (request.form.get("end") or "").strip()
    if e_raw:
        e_check = _parse_local(e_raw)
        if e_check is None:
            return {}, "结束时间格式不对"
        if e_check <= s:
            return {}, "结束时间要晚于开始时间（跨午夜请把开始改到昨天）"
    e_utc = _to_utc_iso(s + timedelta(minutes=duration_min)) if e_raw else None
    items = _clean_activity_names(request.form.get("items_json") or request.form.get("items"))
    if not items:
        return {}, "请至少选择一项活动项目"
    note = (request.form.get("note") or "").strip()[:200]
    return {
        "start_utc": _to_utc_iso(s),
        "end_utc": e_utc,
        "duration_min": duration_min,
        "items_json": json.dumps(items, ensure_ascii=False),
        "items_text": "、".join(items),
        "note": note,
    }, None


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
    temps = _rows_for_day("temp_logs", "time", start_utc, end_utc)
    # 生长测量与疫苗接种只有日期、没有具体时刻，按所选日期取当天全部
    day_str = view.isoformat()
    growths = [dict(r) for r in db.execute("SELECT * FROM growth_logs WHERE date = ? ORDER BY id DESC", (day_str,)).fetchall()]
    vaxes = [dict(r) for r in db.execute("SELECT * FROM vaccine_records WHERE date = ? ORDER BY id DESC", (day_str,)).fetchall()]
    sleeps = _sleeps_for_day(start_utc, end_utc)
    activities = _rows_for_day("activity_logs", "start_at", start_utc, end_utc)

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
    diaper_used = sum(1 for r in diapers if r["used_diaper"])
    diaper_wet = sum(1 for r in diapers if r["status"] in ("wet", "mixed"))
    diaper_dirty = sum(1 for r in diapers if r["status"] in ("dirty", "mixed"))
    # 状态卡汇总格：亲喂（次数与分钟）与活动（分钟与次数），跨进行中的不计入
    nursing_day = [r for r in feeds if (r["feed_mode"] or "bottle") == "nursing"]
    nursing_count = len(nursing_day)
    nursing_minutes_total = sum(int(r["nursing_minutes"] or 0) for r in nursing_day)
    activity_minutes_total = sum(int(r["duration_min"] or 0) for r in activities if r["duration_min"] is not None)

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
                (
                    f"{_hhmm(last_feed['time'])}{' · 夜奶' if _is_night_feed(last_feed['time']) else ''} · 母乳亲喂 · {NURSING_SIDES.get(last_feed['nursing_side'], '左')} {int(last_feed['nursing_minutes'] or 0)} 分钟 · {last_feed['record_by'] or ''}".rstrip(" ·")
                    if last_feed["feed_mode"] == "nursing"
                    else f"{_hhmm(last_feed['time'])}{' · 夜奶' if _is_night_feed(last_feed['time']) else ''} · {FEED_TYPES.get(last_feed['type'], '喂奶')} {int(last_feed['amount_ml'] or 0)} ml · {last_feed['record_by'] or ''}".rstrip(" ·")
                )
                if last_feed else "还没有记录"
            ),
            "last_feed_short": (f"上次亲喂 {int(last_feed['nursing_minutes'] or 0)} 分钟" if last_feed["feed_mode"] == "nursing" else f"上次 {int(last_feed['amount_ml'] or 0)} ml") if last_feed else "母乳 · 奶粉",
            "last_wake_rel": _rel_text(last_wake["end_at"]) if last_wake else "—",
            "last_wake_dur": f"睡了 {_span_text(last_wake['start_at'], last_wake['end_at'])}" if last_wake else "—",
            "sleep_today_text": sleep_today_text,
            "sleep_today_count": len(seg_ms_today),
            "total_ml": total_ml,
            "feed_count": len(feeds),
            "bottle_count": len(feeds) - nursing_count,
            "diaper_used": diaper_used,
            "diaper_wet": diaper_wet,
            "diaper_dirty": diaper_dirty,
            "nursing_count": nursing_count,
            "nursing_minutes_total": nursing_minutes_total,
            "activity_minutes_total": activity_minutes_total,
            "activity_count": len(activities),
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
            "diaper_used": diaper_used,
            "diaper_wet": diaper_wet,
            "diaper_dirty": diaper_dirty,
        }

    # 时间线行（统一转成展示 + 编辑所需字段）
    milk_names = {row["id"]: row["name"] for row in db.execute("SELECT id, name FROM milk_products").fetchall()}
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
                "feed_mode": r["feed_mode"] or "bottle",
                "nursing_side": r["nursing_side"] or "",
                "nursing_side_label": NURSING_SIDES.get(r["nursing_side"], "左"),
                "nursing_minutes": int(r["nursing_minutes"] or 0),
                "amount": int(r["amount_ml"] or 0),
                "night": _is_night_feed(r["time"]),
                "milk_product_id": r["milk_product_id"] or "",
                "milk_name": milk_names.get(r["milk_product_id"], "") if r["milk_product_id"] else "",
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
        disp = _diaper_display(r)
        tl.append(
            {
                "kind": "diaper",
                "sort": r["time"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "dstatus": r["status"],
                "dcolor": r["color"] or "",
                "dconsistency": r["consistency"] or "",
                "dcontents": r["contents"] or "",
                "dused": disp["used_text"],
                "dsku": r["sku_id"] or "",
                "devents": r["events"] or "",
                "label": disp["label"],
                "details": disp["details"],
                "used": disp["used"],
                "event_labels": disp["event_labels"],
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
    for r in temps:
        tl.append(
            {
                "kind": "temp",
                "sort": r["time"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["time"]),
                "time_local": _local_input(r["time"]),
                "temp": _fmt_num(r["temp_c"]),
                "temp_text": _fmt_num(r["temp_c"]),
                "method": r["method"] or "",
                "status": _temp_status(r["temp_c"]),
                "note": r["note"] or "",
                "by": r["record_by"] or "",
                "href": "/health?view=temp",
            }
        )
    for r in growths:
        parts = []
        if r["weight_kg"] is not None:
            parts.append(f"体重 {_fmt_num(r['weight_kg'])}kg")
        if r["height_cm"] is not None:
            parts.append(f"身长 {_fmt_num(r['height_cm'])}cm")
        if r["head_cm"] is not None:
            parts.append(f"头围 {_fmt_num(r['head_cm'])}cm")
        tl.append(
            {
                "kind": "growth",
                "sort": f"{day_str}T23:59:59Z",
                "id": r["id"],
                "time_hhmm": "全天",
                "date": r["date"],
                "weight": _fmt_num(r["weight_kg"]) if r["weight_kg"] is not None else "",
                "height": _fmt_num(r["height_cm"]) if r["height_cm"] is not None else "",
                "head": _fmt_num(r["head_cm"]) if r["head_cm"] is not None else "",
                "values_text": " · ".join(parts),
                "note": r["note"] or "",
                "by": r["record_by"] or "",
                "href": "/health?view=growth",
            }
        )
    for r in vaxes:
        tl.append(
            {
                "kind": "vax",
                "sort": f"{day_str}T23:59:59Z",
                "id": r["id"],
                "time_hhmm": "全天",
                "item_id": r["item_id"] or "",
                "name": r["name"],
                "dose_no": r["dose_no"],
                "age": VAX_BY_ID.get(r["item_id"], {}).get("age", "") if r["item_id"] else "",
                "date": r["date"],
                "site": r["site"] or "",
                "note": r["note"] or "",
                "by": r["record_by"] or "",
                "href": "/health?view=vax" + (f"&open={r['item_id']}" if r["item_id"] else ""),
            }
        )
    for r in activities:
        # 实时计时进行中的活动由首页卡片展示，不重复进时间线
        if r["end_at"] is None and r["duration_min"] is None:
            continue
        act_items = _clean_activity_names(r["items"])
        dur_min = int(r["duration_min"] or 0)
        time_range = (
            f"{_hhmm(r['start_at'])} – {_hhmm(r['end_at'])}" if r["end_at"] else f"{_hhmm(r['start_at'])} 开始"
        )
        tl.append(
            {
                "kind": "activity",
                "sort": r["end_at"] or r["start_at"],
                "id": r["id"],
                "time_hhmm": _hhmm(r["start_at"]),
                "start_local": _local_input(r["start_at"]),
                "end_local": _local_input(r["end_at"]) if r["end_at"] else "",
                "duration_min": dur_min,
                "duration_text": f"{dur_min} 分钟",
                "time_range_text": time_range,
                "act_items": act_items,
                "title_text": "、".join(act_items) if act_items else "活动",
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
        # 纸尿裤预警：各款最多 1 条，共最多 2 条（缺货优先，其次剩余天数低于阈值）
        diaper_rems = []
        for d in _diaper_products(db):
            da = _diaper_asset(db, d)
            name_part = "" if da["name"] == "纸尿裤" else f"{da['name']} "
            if da["pieces"] <= 0:
                diaper_rems.append(
                    {
                        "kind": "diaper",
                        "href": "/stats",
                        "title": f"纸尿裤 · {name_part}缺 {da['shortage']} 片",
                        "desc": "库存不足，记得囤货入库或校准",
                        "warn": True,
                        "prio": 0,
                    }
                )
            elif da["low_days"]:
                diaper_rems.append(
                    {
                        "kind": "diaper",
                        "href": "/stats",
                        "title": f"纸尿裤 · {name_part}还够约 {da['days']} 天",
                        "desc": f"余 {da['pieces']} 片 · 低于预警 {da['threshold']} 天",
                        "warn": True,
                        "prio": 1,
                    }
                )
        diaper_rems.sort(key=lambda x: x["prio"])
        reminders.extend(diaper_rems[:2])
        # 奶粉预警：各款最多 1 条，共最多 2 条（缺货 → 开罐超期 → 开罐临期 → 剩余天数 → 未开封罐数）
        milk_rems = []
        for p in _milk_products(db):
            ma = _milk_asset(db, p)
            item = None
            if ma["shortage"]:
                item = ("奶粉 · " + ma["name"] + " 缺货", "没有余量了，记得囤货入库或校准", 0)
            elif ma["expired"]:
                item = (f"奶粉 · {ma['name']} 开罐已超期", f"建议 {ma['open_shelf_days']} 天内喝完 · 已超 {-ma['shelf_left']} 天", 1)
            elif ma["near_expiry"]:
                item = (f"奶粉 · {ma['name']} 开罐临期", f"还剩 {ma['shelf_left']} 天到期", 2)
            elif ma["low_days"]:
                item = (f"奶粉 · {ma['name']} 还够约 {ma['days']} 天", f"余 {ma['cans_text']} 罐 · 低于预警 {ma['low_days_threshold']} 天", 3)
            elif ma["low_cans"]:
                item = (f"奶粉 · {ma['name']} 未开封仅剩 {ma['sealed']} 罐", f"低于预警 {ma['low_can_threshold']} 罐", 4)
            if item:
                milk_rems.append(
                    {"kind": "milk", "href": "/stats", "title": item[0], "desc": item[1], "warn": True, "prio": item[2]}
                )
        milk_rems.sort(key=lambda x: x["prio"])
        reminders.extend(milk_rems[:2])

    # 头部标题：问候语常驻（历史日期只影响时间线内容）；date_pill 保留日期信息
    baby_name = _get_baby_name()
    title = f"{baby_name}宝宝，你好" if baby_name else "小宝宝，你好"
    delta = (view - today).days
    if delta == 0:
        date_pill = f"今天 · {_m_d_text(view)}"
    elif delta == -1:
        date_pill = f"昨天 · {_m_d_text(view)}"
    elif delta == -2:
        date_pill = f"前天 · {_m_d_text(view)}"
    else:
        date_pill = f"{_m_d_text(view)} · {_weekday_text(view)}"

    birth = _get_birth()
    milk_default = _default_milk(db)
    diaper_default = _default_diaper(db, create=True)
    # 活动：实时计时中的活动（duration_min 为 NULL 且 end_at 为 NULL）与今日累计分钟
    activity_ongoing = None
    if is_today:
        act_row = db.execute(
            "SELECT * FROM activity_logs WHERE end_at IS NULL AND duration_min IS NULL "
            "ORDER BY start_at DESC, id DESC LIMIT 1"
        ).fetchone()
        if act_row:
            act_items = _clean_activity_names(act_row["items"])
            activity_ongoing = {
                "id": act_row["id"],
                "start_iso": act_row["start_at"],
                "start_hhmm": _hhmm(act_row["start_at"]),
                "items_text": "、".join(act_items),
            }
    activity_minutes_today = sum(int(r["duration_min"] or 0) for r in activities if r["duration_min"] is not None)
    # 亲喂：进行中的计时存 settings（不占 feed_logs 正式行，避免污染今日次数与统计）
    nursing_ongoing = None
    if is_today:
        raw_n = get_setting(SETTING_NURSING_ONGOING, "") or ""
        if raw_n:
            try:
                nd = json.loads(raw_n)
            except ValueError:
                nd = None
            if isinstance(nd, dict) and nd.get("start_utc") and nd.get("side") in ("left", "right"):
                nursing_ongoing = {
                    "start_iso": nd["start_utc"],
                    "start_hhmm": _hhmm(nd["start_utc"]),
                    "side": nd["side"],
                    "side_label": NURSING_SIDES[nd["side"]],
                }
    nursing_count_today = sum(1 for r in feeds if (r["feed_mode"] or "bottle") == "nursing")
    # 首页动作区模块顺序与显隐（settings 配置，隐藏的模块不渲染）
    ha_cfg = get_home_actions()
    action_cards = [{"key": k} for k in ha_cfg["order"] if k not in ha_cfg["hidden"]]
    # 今日小计五格：与首页模块共用显隐与顺序配置（仅今天视图；历史视图不带这些 key）
    stat_cells = []
    if is_today:
        _stat_map = {
            "feed": {"label": "奶量", "value": status["total_ml"], "unit": "ml", "sub": f"共 {status['bottle_count']} 次"},
            "diaper": {"label": "尿布", "value": status["diaper_used"], "unit": "片", "sub": f"小便 {status['diaper_wet']} · 大便 {status['diaper_dirty']}"},
            "sleep": {"label": "睡眠", "value": status["sleep_today_text"], "unit": "", "sub": f"共 {status['sleep_today_count']} 次", "dur": True},
            "nursing": {"label": "亲喂", "value": status["nursing_count"], "unit": "次", "sub": f"共 {status['nursing_minutes_total']} 分钟"},
            "activity": {"label": "活动", "value": status["activity_minutes_total"], "unit": "分", "sub": f"共 {status['activity_count']} 次"},
        }
        stat_cells = [_stat_map[k] for k in ha_cfg["order"] if k not in ha_cfg["hidden"] and k in _stat_map]
    return {
        "action_cards": action_cards,
        "stat_cells": stat_cells,
        "nursing_ongoing": nursing_ongoing,
        "nursing_count_today": nursing_count_today,
        "activity_ongoing": activity_ongoing,
        "activity_minutes_today": activity_minutes_today,
        "activity_preset_items": list(ACTIVITY_PRESET_ITEMS),
        "activity_custom_items": _activity_custom_items(),
        "active_tab": "record",
        "milk_options": [dict(r) for r in _milk_products(db)],
        "milk_transition": _milk_transition(db),
        "default_milk_id": milk_default["id"] if milk_default else None,
        "diaper_options": [dict(r) for r in _diaper_products(db)],
        "default_diaper_id": diaper_default["id"] if diaper_default else None,
        "view_date": view.isoformat(),
        "is_today": is_today,
        "is_yesterday": delta == -1,
        "title": title,
        "date_pill": date_pill,
        "date_nav_text": f"{_m_d_text(view)} {_weekday_text(view)}",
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
        "diaper_status": DIAPER_STATUS,
        "urine_colors": URINE_COLORS,
        "stool_colors": STOOL_COLORS,
        "stool_color_dots": STOOL_COLOR_DOTS,
        "diaper_consistencies": DIAPER_CONSISTENCIES,
        "diaper_contents": DIAPER_CONTENTS,
        "diaper_events": DIAPER_EVENTS,
        "med_intervals": MED_INTERVALS,
        "med_quick": MED_QUICK,
        "temp_methods": TEMP_METHODS,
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
    """统计页：纸尿裤资产库（单一总库存、扣减、剩余天数、成本、预警）。"""
    return render_template("stats.html", **_stats_context())


# ---------------- 纸尿裤商品（多款） ----------------
def _get_diaper(sku_id: int):
    """按 id 取纸尿裤商品，不存在 404。"""
    row = _diaper_by_id(get_db(), sku_id)
    if row is None:
        abort(404)
    return row


def _get_milk(pid: int):
    """按 id 取奶粉商品，不存在 404。"""
    row = _milk_by_id(get_db(), pid)
    if row is None:
        abort(404)
    return row


@bp.route("/stats/diaper/new", methods=["POST"])
def diaper_new():
    """新增一款纸尿裤商品（品牌 / 型号 + 每包片数 + 每包价 + 预警天数）。"""
    db = get_db()
    name = (request.form.get("name") or "").strip()[:30]
    if not name:
        return _err("纸尿裤名称不能为空", default_next="/stats")
    try:
        pieces_per_pack = _int_or_none(request.form.get("pieces_per_pack"), 1, 999)
        pack_price_cents = _price_cents_from_form(request.form.get("price"))
        low_days = _int_or_none(request.form.get("low_days_threshold") or "3", 1, 60) or 3
    except ValueError as exc:
        return _err(f"商品信息不对：{exc}", default_next="/stats")
    if pieces_per_pack is None:
        return _err("请填写每包片数（看包装上的片数）", default_next="/stats")
    per_piece = _per_piece_cents(pack_price_cents, pieces_per_pack)
    now = utc_now()
    cur = db.execute(
        "INSERT INTO diaper_skus (name, pack_price_cents, pieces_per_pack, price_cents, low_days_threshold, active, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, 1, ?, ?)",
        (name, pack_price_cents, pieces_per_pack, per_piece, low_days, now, now),
    )
    if not get_setting(SETTING_DEFAULT_DIAPER):
        set_setting(SETTING_DEFAULT_DIAPER, str(cur.lastrowid))
    db.commit()
    return _ok(f"已添加纸尿裤 · {name}", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/settings", methods=["POST"])
def diaper_settings(sku_id: int):
    """纸尿裤商品设置：名称 / 每包片数 / 每包价格（可空）/ 剩余天数预警阈值。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    name = (request.form.get("name") or "").strip()[:30]
    if not name:
        return _err("纸尿裤名称不能为空", default_next="/stats")
    try:
        pieces_per_pack = _int_or_none(request.form.get("pieces_per_pack"), 1, 999)
        pack_price_cents = _price_cents_from_form(request.form.get("price"))
        low_days = _int_or_none(request.form.get("low_days_threshold"), 1, 60)
    except ValueError as exc:
        return _err(f"设置不对：{exc}", default_next="/stats")
    if pieces_per_pack is None:
        return _err("请填写每包片数（看包装上的片数）", default_next="/stats")
    if low_days is None:
        return _err("天数预警不能为空", default_next="/stats")
    per_piece = _per_piece_cents(pack_price_cents, pieces_per_pack)
    db.execute(
        "UPDATE diaper_skus SET name = ?, pieces_per_pack = ?, pack_price_cents = ?, price_cents = ?, low_days_threshold = ?, updated_at = ? WHERE id = ?",
        (name, pieces_per_pack, pack_price_cents, per_piece, low_days, utc_now(), sku["id"]),
    )
    db.commit()
    return _ok(f"已保存 · {name}", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/intake", methods=["POST"])
def diaper_intake(sku_id: int):
    """某款纸尿裤囤货入库：按「包数 × 每包片数」换算总片数，每包价格折算每片成本。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    try:
        packs = _int_or_none(request.form.get("packs"), 1, 99)
        pieces_per_pack = _int_or_none(request.form.get("pieces_per_pack"), 1, 999)
        pack_price_cents = _price_cents_from_form(request.form.get("price"))
    except ValueError as exc:
        return _err(f"入库信息不对：{exc}", default_next="/stats")
    if packs is None:
        return _err("入库包数不能为空", default_next="/stats")
    if pieces_per_pack is None:
        return _err("请填写每包片数（看包装上的片数）", default_next="/stats")
    total = packs * pieces_per_pack
    if total > DIAPER_PIECES_MAX:
        return _err(f"一次入库不能超过 {DIAPER_PIECES_MAX} 片", default_next="/stats")
    per_piece = _per_piece_cents(pack_price_cents, pieces_per_pack)
    now = utc_now()
    db.execute(
        "INSERT INTO diaper_events (sku_id, time, kind, pieces, unit_price_cents, diaper_log_id, note, record_by, created_at) "
        "VALUES (?, ?, 'stock_in', ?, ?, NULL, ?, ?, ?)",
        (sku["id"], now, total, per_piece, f"{packs} 包 × {pieces_per_pack} 片", _record_by(), now),
    )
    db.execute(
        "UPDATE diaper_skus SET pieces_per_pack = ?, pack_price_cents = ?, price_cents = ?, updated_at = ? WHERE id = ?",
        (pieces_per_pack, pack_price_cents, per_piece, now, sku["id"]),
    )
    db.commit()
    after = _diaper_balance(db, sku["id"])
    return _ok(f"已入库 {packs} 包 × {pieces_per_pack} 片 = {total} 片 · {sku['name']} 当前 {after} 片", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/calibrate", methods=["POST"])
def diaper_calibrate(sku_id: int):
    """某款纸尿裤库存校准：直接改成实际总余片，差额记入流水。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    try:
        target = _int_or_none(request.form.get("pieces"), 0, DIAPER_PIECES_MAX)
    except ValueError as exc:
        return _err(f"校准片数不对：{exc}", default_next="/stats")
    if target is None:
        return _err("请填写当前总余片", default_next="/stats")
    current = _diaper_balance(db, sku["id"])
    delta = target - current
    if delta == 0:
        return _ok(f"库存没有变化（{target} 片）", default_next="/stats")
    now = utc_now()
    db.execute(
        "INSERT INTO diaper_events (sku_id, time, kind, pieces, unit_price_cents, diaper_log_id, note, record_by, created_at) "
        "VALUES (?, ?, 'calibrate', ?, NULL, NULL, ?, ?, ?)",
        (sku["id"], now, delta, f"校准 {current} → {target} 片", _record_by(), now),
    )
    db.commit()
    return _ok(f"已校准 · {sku['name']} 总余 {target} 片", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/default", methods=["POST"])
def diaper_set_default(sku_id: int):
    """把某款纸尿裤设为默认扣减款。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    if not sku["active"]:
        return _err("这款纸尿裤已停用，先启用再设为默认", default_next="/stats")
    set_setting(SETTING_DEFAULT_DIAPER, str(sku["id"]))
    db.commit()
    return _ok(f"默认扣减纸尿裤：{sku['name']}", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/toggle", methods=["POST"])
def diaper_toggle(sku_id: int):
    """启用 / 停用某款纸尿裤（至少保留一款在用；默认款不能直接停用）。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    if sku["active"]:
        active_rows = _diaper_products(db)
        if len(active_rows) <= 1:
            return _err("至少保留一款在用的纸尿裤", default_next="/stats")
        default_row = _default_diaper(db, create=False)
        if default_row is not None and default_row["id"] == sku["id"]:
            return _err("先把默认扣减切到另一款，再停用这款", default_next="/stats")
        db.execute("UPDATE diaper_skus SET active = 0, updated_at = ? WHERE id = ?", (utc_now(), sku["id"]))
        db.commit()
        return _ok(f"已停用 · {sku['name']}", default_next="/stats")
    db.execute("UPDATE diaper_skus SET active = 1, updated_at = ? WHERE id = ?", (utc_now(), sku["id"]))
    db.commit()
    return _ok(f"已启用 · {sku['name']}", default_next="/stats")


@bp.route("/stats/diaper/<int:sku_id>/delete", methods=["POST"])
def diaper_delete(sku_id: int):
    """删除某款纸尿裤（有流水或尿布记录引用时只能停用）。"""
    db = get_db()
    sku = _get_diaper(sku_id)
    has_ev = db.execute("SELECT 1 FROM diaper_events WHERE sku_id = ? LIMIT 1", (sku["id"],)).fetchone()
    has_log = db.execute("SELECT 1 FROM diaper_logs WHERE sku_id = ? LIMIT 1", (sku["id"],)).fetchone()
    if has_ev or has_log:
        return _err("这款纸尿裤已有流水或尿布记录，不能删除，只能停用", default_next="/stats")
    db.execute("DELETE FROM diaper_skus WHERE id = ?", (sku["id"],))
    if get_setting(SETTING_DEFAULT_DIAPER) == str(sku["id"]):
        set_setting(SETTING_DEFAULT_DIAPER, "")
    db.commit()
    return _ok(f"已删除 · {sku['name']}", default_next="/stats")


# ---------------- 奶粉商品（多款，3.9 口径） ----------------
def _clean_milk_stage(raw: str | None) -> str:
    """规范化段位：只接受 1段 / 2段 / 3段（容忍「1 段」带空格写法），其余（含空）返回空串。"""
    val = "".join((raw or "").split())
    return val if val in MILK_STAGES else ""


def _milk_form_number(raw: str | None, lo: float, hi: float, label: str) -> float:
    """读取必填数字字段（空或越界抛 ValueError）。"""
    val = _float_or_none(raw, lo, hi)
    if val is None:
        raise ValueError(f"{label}不能为空")
    return val


@bp.route("/stats/milk/new", methods=["POST"])
def milk_new():
    """新增一款奶粉商品（名称 / 段位 / 每罐克数 / 罐数 / 每罐价，其余用 3.9 默认值）。

    罐数默认 1 罐：添加时直接生成对应数量的未开封罐，并记一条初始入库流水（0 罐则只建商品不生成库存）。
    """
    db = get_db()
    name = (request.form.get("name") or "").strip()[:40]
    if not name:
        return _err("奶粉名称不能为空", default_next="/stats")
    stage = _clean_milk_stage(request.form.get("stage"))
    try:
        raw_grams = (request.form.get("can_grams") or "").strip()
        can_grams = (
            MILK_CAN_GRAMS_DEFAULT
            if raw_grams == ""
            else _milk_form_number(raw_grams, 1, 5000, "每罐克数")
        )
        price_cents = _price_cents_from_form(request.form.get("price"))
        cans = _int_or_none(request.form.get("cans"), 0, 50)
        if cans is None:
            cans = 1  # 罐数没填默认 1 罐
    except ValueError as exc:
        return _err(f"商品信息不对：{exc}", default_next="/stats")
    now = utc_now()
    cur = db.execute(
        "INSERT INTO milk_products (name, stage, can_grams, price_cents, scoop_ml, scoop_grams, open_shelf_days, open_shelf_warn_days, "
        "low_can_threshold, low_days_threshold, active, created_at, updated_at) VALUES (?, ?, ?, ?, 30, 4.5, 28, 3, 1, 3, 1, ?, ?)",
        (name, stage, can_grams, price_cents, now, now),
    )
    pid = cur.lastrowid
    if cans > 0:
        db.executemany(
            "INSERT INTO milk_cans (product_id, status, remaining_grams, created_at) VALUES (?, 'sealed', 0, ?)",
            [(pid, now) for _ in range(cans)],
        )
        db.execute(
            "INSERT INTO milk_events (product_id, can_id, time, kind, scoops, grams, cans, cost_cents, feed_log_id, note, record_by, created_at) "
            "VALUES (?, NULL, ?, 'stock_in', 0, ?, ?, NULL, NULL, ?, ?, ?)",
            (pid, now, round(cans * can_grams, 2), cans, f"添加商品时入库 {cans} 罐", _record_by(), now),
        )
    if not get_setting(SETTING_DEFAULT_MILK):
        set_setting(SETTING_DEFAULT_MILK, str(pid))
    db.commit()
    extra = f" · 入库 {cans} 罐" if cans > 0 else ""
    return _ok(f"已添加奶粉 · {name}{extra}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/settings", methods=["POST"])
def milk_settings(pid: int):
    """奶粉商品设置：名称 / 段位 / 每罐克数 / 每罐价 / 冲调规则 / 开罐天数 / 预警阈值。"""
    db = get_db()
    p = _get_milk(pid)
    name = (request.form.get("name") or "").strip()[:40]
    if not name:
        return _err("奶粉名称不能为空", default_next="/stats")
    stage = _clean_milk_stage(request.form.get("stage"))
    try:
        raw_grams = (request.form.get("can_grams") or "").strip()
        can_grams = (
            MILK_CAN_GRAMS_DEFAULT
            if raw_grams == ""
            else _milk_form_number(raw_grams, 1, 5000, "每罐克数")
        )
        price_cents = _price_cents_from_form(request.form.get("price"))
        scoop_ml = _milk_form_number(request.form.get("scoop_ml"), 1, 500, "每勺 ml")
        scoop_grams = _milk_form_number(request.form.get("scoop_grams"), 0.1, 100, "每勺克数")
        open_shelf_days = _int_or_none(request.form.get("open_shelf_days"), 1, 120)
        open_shelf_warn_days = _int_or_none(request.form.get("open_shelf_warn_days"), 0, 30)
        low_can_threshold = _int_or_none(request.form.get("low_can_threshold"), 0, 50)
        low_days_threshold = _int_or_none(request.form.get("low_days_threshold"), 1, 90)
    except ValueError as exc:
        return _err(f"设置不对：{exc}", default_next="/stats")
    if open_shelf_days is None or open_shelf_warn_days is None or low_can_threshold is None or low_days_threshold is None:
        return _err("开罐天数与预警阈值不能为空", default_next="/stats")
    db.execute(
        "UPDATE milk_products SET name = ?, stage = ?, can_grams = ?, price_cents = ?, scoop_ml = ?, scoop_grams = ?, "
        "open_shelf_days = ?, open_shelf_warn_days = ?, low_can_threshold = ?, low_days_threshold = ?, updated_at = ? WHERE id = ?",
        (name, stage, can_grams, price_cents, scoop_ml, scoop_grams, open_shelf_days, open_shelf_warn_days,
         low_can_threshold, low_days_threshold, utc_now(), p["id"]),
    )
    db.commit()
    return _ok(f"已保存 · {name}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/intake", methods=["POST"])
def milk_intake(pid: int):
    """某款奶粉囤货入库：加 N 罐未开封，每罐价（可空）写入商品当前单价。"""
    db = get_db()
    p = _get_milk(pid)
    try:
        cans = _int_or_none(request.form.get("cans"), 1, 50)
        price_cents = _price_cents_from_form(request.form.get("price"))
    except ValueError as exc:
        return _err(f"入库信息不对：{exc}", default_next="/stats")
    if cans is None:
        return _err("入库罐数不能为空", default_next="/stats")
    now = utc_now()
    can_grams = float(p["can_grams"] or 0)
    db.executemany(
        "INSERT INTO milk_cans (product_id, status, remaining_grams, created_at) VALUES (?, 'sealed', 0, ?)",
        [(p["id"], now) for _ in range(cans)],
    )
    db.execute(
        "INSERT INTO milk_events (product_id, can_id, time, kind, scoops, grams, cans, cost_cents, feed_log_id, note, record_by, created_at) "
        "VALUES (?, NULL, ?, 'stock_in', 0, ?, ?, NULL, NULL, ?, ?, ?)",
        (p["id"], now, round(cans * can_grams, 2), cans, f"入库 {cans} 罐", _record_by(), now),
    )
    db.execute("UPDATE milk_products SET price_cents = ?, updated_at = ? WHERE id = ?", (price_cents, now, p["id"]))
    db.commit()
    return _ok(f"已入库 {cans} 罐 · {p['name']}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/open", methods=["POST"])
def milk_open(pid: int):
    """手动新开一罐：把当前开罐结转（若有），从未开封罐里开一罐，开罐日=今天。"""
    db = get_db()
    p = _get_milk(pid)
    sealed = db.execute(
        "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'sealed' ORDER BY id LIMIT 1", (p["id"],)
    ).fetchone()
    if sealed is None:
        return _err("没有未开封的罐了，先囤货入库", default_next="/stats")
    now = utc_now()
    can_grams = float(p["can_grams"] or 0)
    opened = db.execute(
        "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
        (p["id"],),
    ).fetchone()
    deficit = 0.0
    if opened is not None:
        deficit = min(0.0, float(opened["remaining_grams"]))
        db.execute("UPDATE milk_cans SET status = 'finished', finished_at = ? WHERE id = ?", (now, opened["id"]))
    new_rem = round(can_grams + deficit, 2)
    db.execute(
        "UPDATE milk_cans SET status = 'opened', opened_at = ?, remaining_grams = ? WHERE id = ?",
        (now, new_rem, sealed["id"]),
    )
    db.execute(
        "INSERT INTO milk_events (product_id, can_id, time, kind, scoops, grams, cans, cost_cents, feed_log_id, note, record_by, created_at) "
        "VALUES (?, ?, ?, 'open', 0, ?, 0, NULL, NULL, ?, ?, ?)",
        (p["id"], sealed["id"], now, new_rem, f"新开一罐（{_fmt_num(can_grams)} g）", _record_by(), now),
    )
    db.commit()
    return _ok(f"已开新罐 · {p['name']} 当前罐 {_fmt_num(new_rem)} g", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/calibrate", methods=["POST"])
def milk_calibrate(pid: int):
    """某款奶粉库存校准：直接改成实际当前罐余量 + 未开封罐数，差额记流水。"""
    db = get_db()
    p = _get_milk(pid)
    try:
        target_current = _float_or_none(request.form.get("current_grams"), 0, 5000)
        target_sealed = _int_or_none(request.form.get("sealed_cans"), 0, 99)
    except ValueError as exc:
        return _err(f"校准数值不对：{exc}", default_next="/stats")
    if target_current is None or target_sealed is None:
        return _err("请填写当前罐余量与未开封罐数", default_next="/stats")
    target_current = round(target_current, 1)
    can_grams = float(p["can_grams"] or 0)
    old_total = _milk_total_grams(db, p)
    old_sealed = db.execute(
        "SELECT COUNT(*) AS n FROM milk_cans WHERE product_id = ? AND status = 'sealed'", (p["id"],)
    ).fetchone()["n"]
    opened = db.execute(
        "SELECT * FROM milk_cans WHERE product_id = ? AND status = 'opened' ORDER BY opened_at DESC, id DESC LIMIT 1",
        (p["id"],),
    ).fetchone()
    now = utc_now()
    if target_current > 0:
        if opened is not None:
            db.execute(
                "UPDATE milk_cans SET remaining_grams = ?, status = 'opened', finished_at = NULL WHERE id = ?",
                (target_current, opened["id"]),
            )
        else:
            db.execute(
                "INSERT INTO milk_cans (product_id, status, remaining_grams, opened_at, created_at) VALUES (?, 'opened', ?, ?, ?)",
                (p["id"], target_current, now, now),
            )
    elif opened is not None:
        db.execute(
            "UPDATE milk_cans SET remaining_grams = 0, status = 'finished', finished_at = ? WHERE id = ?",
            (now, opened["id"]),
        )
    if target_sealed < old_sealed:
        extra = db.execute(
            "SELECT id FROM milk_cans WHERE product_id = ? AND status = 'sealed' ORDER BY id DESC LIMIT ?",
            (p["id"], old_sealed - target_sealed),
        ).fetchall()
        for row in extra:
            db.execute("DELETE FROM milk_cans WHERE id = ?", (row["id"],))
    elif target_sealed > old_sealed:
        db.executemany(
            "INSERT INTO milk_cans (product_id, status, remaining_grams, created_at) VALUES (?, 'sealed', 0, ?)",
            [(p["id"], now) for _ in range(target_sealed - old_sealed)],
        )
    new_total = round(target_current + target_sealed * can_grams, 2)
    delta_grams = round(new_total - old_total, 2)
    delta_cans = target_sealed - old_sealed
    if delta_grams == 0 and delta_cans == 0:
        db.commit()
        return _ok("库存没有变化", default_next="/stats")
    db.execute(
        "INSERT INTO milk_events (product_id, can_id, time, kind, scoops, grams, cans, cost_cents, feed_log_id, note, record_by, created_at) "
        "VALUES (?, NULL, ?, 'calibrate', 0, ?, ?, NULL, NULL, ?, ?, ?)",
        (
            p["id"], now, delta_grams, delta_cans,
            f"校准 当前罐 {_fmt_num(round(old_total - old_sealed * can_grams, 1))} → {_fmt_num(target_current)} g，"
            f"未开封 {old_sealed} → {target_sealed} 罐",
            _record_by(), now,
        ),
    )
    db.commit()
    return _ok(f"已校准 · {p['name']}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/default", methods=["POST"])
def milk_set_default(pid: int):
    """把某款奶粉设为默认扣减款。"""
    db = get_db()
    p = _get_milk(pid)
    if not p["active"]:
        return _err("这款奶粉已停用，先启用再设为默认", default_next="/stats")
    set_setting(SETTING_DEFAULT_MILK, str(p["id"]))
    db.commit()
    return _ok(f"默认扣减奶粉：{p['name']}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/toggle", methods=["POST"])
def milk_toggle(pid: int):
    """启用 / 停用某款奶粉（至少保留一款在用；默认款不能直接停用）。"""
    db = get_db()
    p = _get_milk(pid)
    if p["active"]:
        active_rows = _milk_products(db)
        if len(active_rows) <= 1:
            return _err("至少保留一款在用的奶粉", default_next="/stats")
        default_row = _default_milk(db)
        if default_row is not None and default_row["id"] == p["id"]:
            return _err("先把默认扣减切到另一款，再停用这款", default_next="/stats")
        db.execute("UPDATE milk_products SET active = 0, updated_at = ? WHERE id = ?", (utc_now(), p["id"]))
        db.commit()
        return _ok(f"已停用 · {p['name']}", default_next="/stats")
    db.execute("UPDATE milk_products SET active = 1, updated_at = ? WHERE id = ?", (utc_now(), p["id"]))
    db.commit()
    return _ok(f"已启用 · {p['name']}", default_next="/stats")


@bp.route("/stats/milk/<int:pid>/delete", methods=["POST"])
def milk_delete(pid: int):
    """删除某款奶粉（有流水或喂奶记录引用时只能停用）。"""
    db = get_db()
    p = _get_milk(pid)
    has_ev = db.execute("SELECT 1 FROM milk_events WHERE product_id = ? LIMIT 1", (p["id"],)).fetchone()
    has_feed = db.execute("SELECT 1 FROM feed_logs WHERE milk_product_id = ? LIMIT 1", (p["id"],)).fetchone()
    if has_ev or has_feed:
        return _err("这款奶粉已有流水或喂奶记录，不能删除，只能停用", default_next="/stats")
    db.execute("DELETE FROM milk_cans WHERE product_id = ?", (p["id"],))
    db.execute("DELETE FROM milk_products WHERE id = ?", (p["id"],))
    if get_setting(SETTING_DEFAULT_MILK) == str(p["id"]):
        set_setting(SETTING_DEFAULT_MILK, "")
    db.commit()
    return _ok(f"已删除 · {p['name']}", default_next="/stats")


# ---------------- 资产设置：转奶阶段 + 默认扣减 ----------------
@bp.route("/stats/asset-settings", methods=["POST"])
def asset_settings():
    """资产设置：转奶阶段开关 / 默认扣减奶粉 / 默认扣减纸尿裤。"""
    db = get_db()
    msgs: list[str] = []
    if "transition" in request.form:
        val = (request.form.get("transition") or "").strip()
        if val not in ("0", "1"):
            return _err("转奶设置不对", default_next="/stats")
        set_setting(SETTING_MILK_TRANSITION, val)
        msgs.append("已开启转奶阶段：喂奶时选择奶粉" if val == "1" else "已关闭转奶阶段：配方奶扣默认奶粉")
    if request.form.get("default_milk_id"):
        try:
            mpid = int(request.form.get("default_milk_id"))
        except ValueError:
            return _err("默认扣减奶粉不对", default_next="/stats")
        mp = _milk_by_id(db, mpid)
        if mp is None or not mp["active"]:
            return _err("这款奶粉不在用，不能设为默认", default_next="/stats")
        set_setting(SETTING_DEFAULT_MILK, str(mpid))
        msgs.append(f"默认扣减奶粉：{mp['name']}")
    if request.form.get("default_diaper_id"):
        try:
            dpid = int(request.form.get("default_diaper_id"))
        except ValueError:
            return _err("默认扣减纸尿裤不对", default_next="/stats")
        dp = _diaper_by_id(db, dpid)
        if dp is None or not dp["active"]:
            return _err("这款纸尿裤不在用，不能设为默认", default_next="/stats")
        set_setting(SETTING_DEFAULT_DIAPER, str(dpid))
        msgs.append(f"默认扣减纸尿裤：{dp['name']}")
    db.commit()
    return _ok(" · ".join(msgs) if msgs else "没有变化", default_next="/stats")


# ------------------------------------------------------------
# 喂奶
# ------------------------------------------------------------
def _feed_product_selection(db, ftype: str, old_row=None):
    """决定本次喂奶扣减哪款奶粉：母乳 / 没有任何奶粉商品 → None；有表单选择用选择，否则默认款；编辑旧记录保持原扣减款。"""
    if ftype != "formula":
        return None
    active = _milk_products(db)
    by_id = {r["id"]: r for r in _milk_products(db, include_inactive=True)}
    active_ids = {r["id"] for r in active}
    chosen = None
    raw = (request.form.get("milk_product_id") or "").strip()
    if raw:
        try:
            picked = by_id.get(int(raw))
        except ValueError:
            picked = None
        if picked is not None and picked["id"] in active_ids:
            chosen = picked
    if old_row is not None and chosen is None and old_row["milk_product_id"]:
        chosen = by_id.get(old_row["milk_product_id"])
    if chosen is None:
        if not active:
            return None
        chosen = _default_milk(db)
    return chosen


@bp.route("/records/feed", methods=["POST"])
def create_feed():
    """新增一条喂奶记录（类型 / 奶量 / 时间 / 备注）；配方奶按所选或默认奶粉扣减。"""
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
    by = _record_by()
    time_utc = _to_utc_iso(dt)
    product = _feed_product_selection(db, ftype)
    cur = db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, milk_product_id, note, record_by, created_at, updated_at) "
        "VALUES (?, 'bottle', ?, ?, ?, ?, ?, ?, ?)",
        (time_utc, ftype, amount, product["id"] if product is not None else None, note, by, now, now),
    )
    rid = cur.lastrowid
    deduct_note = ""
    if product is not None:
        info = _milk_deduct_feed(db, product, rid, amount, time_utc, by)
        deduct_note = f" · {product['name']} 扣 {_fmt_num(info['scoops'])} 勺"
    db.commit()
    target = f"/?date={dt.date().isoformat()}" if dt.date() != _today_local() else "/"
    night_tag = " · 夜奶" if _is_night_feed(time_utc) else ""
    return _ok(
        f"已记录{night_tag} · {FEED_TYPES[ftype]} {amount} ml{deduct_note}",
        default_next="/",
        undo={"op": "delete_row", "table": "feed_logs", "id": rid, "next": (request.form.get("next") or target)},
    )


@bp.route("/records/feed/<int:rid>", methods=["POST"])
def update_feed(rid: int):
    """编辑喂奶记录；奶粉类型 / 奶量 / 所选商品变化时同步奶粉扣减流水。"""
    old = _get_row("feed_logs", rid)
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
    time_utc = _to_utc_iso(dt)
    product = _feed_product_selection(db, ftype, old_row=old)
    new_pid = product["id"] if product is not None else None
    changed = (
        old["type"] != ftype
        or int(old["amount_ml"] or 0) != amount
        or (old["milk_product_id"] or None) != new_pid
    )
    time_changed = old["time"] != time_utc
    db.execute(
        "UPDATE feed_logs SET time = ?, type = ?, amount_ml = ?, milk_product_id = ?, note = ?, updated_at = ? WHERE id = ?",
        (time_utc, ftype, amount, new_pid, note, utc_now(), rid),
    )
    deduct_note = ""
    if changed:
        _milk_revert_feed(db, rid)
        if product is not None:
            info = _milk_deduct_feed(db, product, rid, amount, time_utc, _record_by())
            deduct_note = f" · {product['name']} 扣 {_fmt_num(info['scoops'])} 勺"
    elif time_changed:
        db.execute(
            "UPDATE milk_events SET time = ? WHERE feed_log_id = ? AND kind = 'consume'", (time_utc, rid)
        )
    db.commit()
    night_tag = " · 夜奶" if _is_night_feed(time_utc) else ""
    return _ok(f"已更新{night_tag} · {FEED_TYPES[ftype]} {amount} ml{deduct_note}")


@bp.route("/records/feed/<int:rid>/delete", methods=["POST"])
def delete_feed(rid: int):
    """删除喂奶记录；配方奶已扣的奶粉自动退回。"""
    db = get_db()
    _get_row("feed_logs", rid)
    had_milk = bool(db.execute("SELECT 1 FROM milk_events WHERE feed_log_id = ? AND kind = 'consume' LIMIT 1", (rid,)).fetchone())
    _milk_revert_feed(db, rid)
    db.execute("DELETE FROM feed_logs WHERE id = ?", (rid,))
    db.commit()
    return _ok("已删除喂奶记录" + (" · 已退回奶粉扣减" if had_milk else ""))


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
# 活动（首页卡片实时正计时 + 弹层补录 / 编辑 + 自定义常用项目）
# ------------------------------------------------------------
@bp.route("/records/activity/start", methods=["POST"])
def start_activity():
    """开始活动正计时：写入一条 end_at 与 duration_min 均为 NULL 的进行中记录。"""
    items = _clean_activity_names(request.form.get("items_json") or request.form.get("items"))
    if not items:
        return _err("请先选择至少一项活动项目")
    db = get_db()
    exists = db.execute(
        "SELECT id FROM activity_logs WHERE end_at IS NULL AND duration_min IS NULL LIMIT 1"
    ).fetchone()
    target = request.form.get("next") or "/"
    if exists:
        return _ok("已经有一条正在进行的活动计时了。", default_next=target)
    now = utc_now()
    db.execute(
        "INSERT INTO activity_logs (start_at, end_at, duration_min, items, note, record_by, created_at, updated_at) "
        "VALUES (?, NULL, NULL, ?, '', ?, ?, ?)",
        (now, json.dumps(items, ensure_ascii=False), _record_by(), now, now),
    )
    db.commit()
    return _ok(f"已开始活动 · {'、'.join(items)}", default_next=target)


@bp.route("/records/activity/stop", methods=["POST"])
def stop_activity():
    """结束进行中的活动计时：写入结束时间与实际时长（不足 1 分钟按 1 分钟记）。"""
    db = get_db()
    row = db.execute(
        "SELECT * FROM activity_logs WHERE end_at IS NULL AND duration_min IS NULL "
        "ORDER BY start_at DESC, id DESC LIMIT 1"
    ).fetchone()
    target = request.form.get("next") or "/"
    if not row:
        return _ok("没有正在进行的活动。", default_next=target)
    now_dt = datetime.now(timezone.utc)
    start_dt = _local_dt(row["start_at"]) or now_dt
    minutes = max(1, round((now_dt - start_dt.astimezone(timezone.utc)).total_seconds() / 60))
    now = utc_now()
    db.execute(
        "UPDATE activity_logs SET end_at = ?, duration_min = ?, updated_at = ? WHERE id = ?",
        (now, minutes, now, row["id"]),
    )
    db.commit()
    return _ok(f"已记录 · 活动 {minutes} 分钟", default_next=target)


@bp.route("/records/activity", methods=["POST"])
def create_activity():
    """补录活动（使用完整表单：起止时间、时长、项目、备注）。"""
    data, err = _read_activity_form()
    if err:
        return _err(err)
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO activity_logs (start_at, end_at, duration_min, items, note, record_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        (data["start_utc"], data["end_utc"], data["duration_min"], data["items_json"], data["note"], _record_by(), now, now),
    )
    db.commit()
    return _ok(
        f"已记录 · 活动 {data['duration_min']} 分钟",
        default_next=request.form.get("next") or "/",
        undo={"op": "delete_row", "table": "activity_logs", "id": cur.lastrowid},
    )


@bp.route("/records/activity/<int:rid>", methods=["POST"])
def update_activity(rid: int):
    """编辑活动记录。"""
    _get_row("activity_logs", rid)
    data, err = _read_activity_form()
    if err:
        return _err(err)
    db = get_db()
    db.execute(
        "UPDATE activity_logs SET start_at = ?, end_at = ?, duration_min = ?, items = ?, note = ?, updated_at = ? WHERE id = ?",
        (data["start_utc"], data["end_utc"], data["duration_min"], data["items_json"], data["note"], utc_now(), rid),
    )
    db.commit()
    return _ok("已更新活动记录", default_next=request.form.get("next") or "/")


@bp.route("/records/activity/<int:rid>/delete", methods=["POST"])
def delete_activity(rid: int):
    """删除活动记录。"""
    _delete_row("activity_logs", rid)
    return _ok("已删除活动记录", default_next=request.form.get("next") or "/")


# ------------------------------------------------------------
# 母乳亲喂（复用 feed_logs 预留字段 + settings 暂存进行中计时）
# ------------------------------------------------------------
def _nursing_msg(side: str, minutes: int) -> str:
    """生成亲喂摘要文案，如「母乳亲喂 · 左 12 分钟」。"""
    label = NURSING_SIDES.get(side, "左")
    if side == "both":
        return f"母乳亲喂 · 左右 {minutes} 分钟"
    return f"母乳亲喂 · {label} {minutes} 分钟"


def _read_nursing_form() -> tuple[dict, str | None]:
    """读取并校验亲喂补录 / 编辑表单（开始时间 + 侧别 + 时长分钟 + 备注）。"""
    t = _parse_local(request.form.get("time"))
    if t is None:
        return {}, "请填写正确的开始时间"
    side = (request.form.get("nursing_side") or "").strip()
    if side not in NURSING_SIDES:
        return {}, "请选择亲喂侧别（左 / 右 / 左右）"
    try:
        duration_min = _int_or_none(request.form.get("duration_min"), lo=1, hi=1440)
    except ValueError:
        duration_min = None
    if duration_min is None:
        return {}, "请填写亲喂时长（1～1440 分钟）"
    note = (request.form.get("note") or "").strip()[:200]
    return {"time_utc": _to_utc_iso(t), "side": side, "duration_min": duration_min, "note": note}, None


def _get_nursing_ongoing() -> dict | None:
    """读取 settings 里暂存的进行中亲喂计时，非法数据视为无。"""
    raw = get_setting(SETTING_NURSING_ONGOING, "") or ""
    if not raw:
        return None
    try:
        nd = json.loads(raw)
    except ValueError:
        return None
    if isinstance(nd, dict) and nd.get("start_utc") and nd.get("side") in ("left", "right"):
        return nd
    return None


@bp.route("/records/nursing/start", methods=["POST"])
def start_nursing():
    """开始亲喂正计时：选左/右侧，计时暂存 settings，跨刷新与多设备同步。"""
    side = (request.form.get("side") or "").strip()
    target = request.form.get("next") or "/"
    if side not in ("left", "right"):
        return _err("请选择左侧或右侧开始亲喂")
    if _get_nursing_ongoing():
        return _ok("已经有一条正在进行的亲喂计时了。", default_next=target)
    set_setting(SETTING_NURSING_ONGOING, json.dumps({
        "start_utc": utc_now(), "side": side, "by": _record_by(),
    }, ensure_ascii=False))
    get_db().commit()
    return _ok(f"开始{NURSING_SIDES[side]}侧亲喂计时", default_next=target)


@bp.route("/records/nursing/stop", methods=["POST"])
def stop_nursing():
    """结束亲喂计时：正式写入 feed_logs（feed_mode=nursing），不足 1 分钟按 1 分钟记。"""
    target = request.form.get("next") or "/"
    nd = _get_nursing_ongoing()
    if not nd:
        return _ok("当前没有正在进行的亲喂。", default_next=target)
    now_dt = datetime.now(timezone.utc)
    start_dt = _local_dt(nd["start_utc"]) or now_dt
    minutes = max(1, round((now_dt - start_dt.astimezone(timezone.utc)).total_seconds() / 60))
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, nursing_side, nursing_minutes, "
        "milk_product_id, note, record_by, created_at, updated_at) "
        "VALUES (?, 'nursing', 'breast_milk', 0, ?, ?, NULL, '', ?, ?, ?)",
        (nd["start_utc"], nd["side"], minutes, nd.get("by") or _record_by(), now, now),
    )
    set_setting(SETTING_NURSING_ONGOING, "")
    db.commit()
    return _ok(
        f"已记录 · {_nursing_msg(nd['side'], minutes)}",
        default_next=target,
        undo={"op": "delete_row", "table": "feed_logs", "id": cur.lastrowid},
    )


@bp.route("/records/nursing", methods=["POST"])
def create_nursing():
    """补录母乳亲喂记录（不扣奶粉库存、奶量记 0 ml）。"""
    data, err = _read_nursing_form()
    if err:
        return _err(err)
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO feed_logs (time, feed_mode, type, amount_ml, nursing_side, nursing_minutes, "
        "milk_product_id, note, record_by, created_at, updated_at) "
        "VALUES (?, 'nursing', 'breast_milk', 0, ?, ?, NULL, ?, ?, ?, ?)",
        (data["time_utc"], data["side"], data["duration_min"], data["note"], _record_by(), now, now),
    )
    db.commit()
    return _ok(
        f"已记录 · {_nursing_msg(data['side'], data['duration_min'])}",
        default_next=request.form.get("next") or "/",
        undo={"op": "delete_row", "table": "feed_logs", "id": cur.lastrowid},
    )


@bp.route("/records/nursing/<int:rid>", methods=["POST"])
def update_nursing(rid: int):
    """编辑母乳亲喂记录（仅限 feed_mode=nursing 的行，不动瓶喂与奶粉库存）。"""
    old = _get_row("feed_logs", rid)
    if old["feed_mode"] != "nursing":
        return _err("这不是亲喂记录")
    data, err = _read_nursing_form()
    if err:
        return _err(err)
    db = get_db()
    db.execute(
        "UPDATE feed_logs SET time = ?, nursing_side = ?, nursing_minutes = ?, note = ?, updated_at = ? "
        "WHERE id = ?",
        (data["time_utc"], data["side"], data["duration_min"], data["note"], utc_now(), rid),
    )
    db.commit()
    return _ok("已更新亲喂记录", default_next=request.form.get("next") or "/")


@bp.route("/records/nursing/<int:rid>/delete", methods=["POST"])
def delete_nursing(rid: int):
    """删除母乳亲喂记录。"""
    old = _get_row("feed_logs", rid)
    if old["feed_mode"] != "nursing":
        return _err("这不是亲喂记录")
    _delete_row("feed_logs", rid)
    return _ok("已删除亲喂记录", default_next=request.form.get("next") or "/")


@bp.route("/records/activity/custom-items", methods=["POST"])
def activity_custom_items():
    """新增或移除自定义活动常用项（存 settings，JSON 接口）。"""
    action = (request.form.get("action") or "add").strip()
    name = (request.form.get("name") or "").strip()[:20]
    custom = _activity_custom_items()
    if action == "add":
        if not name:
            return jsonify({"ok": False, "error": "请输入项目名称"}), 400
        if name in ACTIVITY_PRESET_ITEMS:
            return jsonify({"ok": True, "custom": custom, "name": name})
        if name not in custom:
            if len(custom) >= 30:
                return jsonify({"ok": False, "error": "自定义项目最多 30 个，请先删除不用的"}), 400
            custom.append(name)
            set_setting(SETTING_ACTIVITY_CUSTOM, json.dumps(custom, ensure_ascii=False))
            get_db().commit()
    elif action == "remove":
        if name in custom:
            custom = [c for c in custom if c != name]
            set_setting(SETTING_ACTIVITY_CUSTOM, json.dumps(custom, ensure_ascii=False))
            get_db().commit()
    return jsonify({"ok": True, "custom": custom, "name": name})


# ------------------------------------------------------------
# 尿布（2027-01-01 改版：状态 / 颜色 / 性状 / 内容物 / 是否使用尿布 / 事件）
# ------------------------------------------------------------
def _read_diaper_form() -> tuple[dict, str | None]:
    """读取并校验尿布表单（湿只保留尿色；脏 / 混合保留便色 + 性状 + 内容物）。"""
    status = (request.form.get("status") or "").strip()
    if status not in DIAPER_STATUS:
        return {}, "排泄状态不对（湿 / 脏 / 混合）"
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return {}, "时间格式不对"
    used_raw = (request.form.get("used") or "1").strip()
    if used_raw not in ("0", "1"):
        return {}, "是否使用尿布不对"
    used = used_raw == "1"
    color = (request.form.get("color") or "").strip()
    if status == "wet":
        if color not in URINE_COLORS:
            color = "normal"
        consistency, contents = "", ""
    else:
        if color not in STOOL_COLORS:
            color = "golden"
        consistency = (request.form.get("consistency") or "").strip()
        if consistency not in DIAPER_CONSISTENCIES:
            consistency = "soft_strip"
        contents = ",".join(_csv_pick(request.form.get("contents"), DIAPER_CONTENTS))
    events = ",".join(_csv_pick(request.form.get("events"), DIAPER_EVENTS)) if used else ""
    return {
        "status": status,
        "time": _to_utc_iso(dt),
        "color": color,
        "consistency": consistency,
        "contents": contents,
        "used": 1 if used else 0,
        "sku_raw": (request.form.get("sku_id") or "").strip(),
        "events": events,
        "note": (request.form.get("note") or "").strip()[:200],
        "dt": dt,
    }, None


def _pick_diaper_sku(db, raw_sku, old_sku_id=None):
    """决定本次使用尿布扣哪款：表单所选（需在用）→ 编辑时旧款 → 默认扣减款。"""
    active = _diaper_products(db)
    active_ids = {r["id"] for r in active}
    if raw_sku:
        try:
            sid = int(raw_sku)
        except ValueError:
            sid = None
        if sid in active_ids:
            return next(r for r in active if r["id"] == sid)
    if old_sku_id:
        row = _diaper_by_id(db, old_sku_id)
        if row is not None:
            return row
    return _default_diaper(db, create=True)


def _add_diaper_consume(db, sku_id: int, diaper_log_id: int, time: str, record_by: str) -> None:
    """记一条扣减流水（-1 片，记下当时单价，便于成本累计）。"""
    sku = db.execute("SELECT price_cents FROM diaper_skus WHERE id = ?", (sku_id,)).fetchone()
    db.execute(
        "INSERT INTO diaper_events (sku_id, time, kind, pieces, unit_price_cents, diaper_log_id, note, record_by, created_at) "
        "VALUES (?, ?, 'consume', -1, ?, ?, '', ?, ?)",
        (sku_id, time, sku["price_cents"] if sku else None, diaper_log_id, record_by, utc_now()),
    )


def _delete_diaper_log(db, rid: int) -> None:
    """删除尿布记录并连带删除它的扣减流水（流水删掉即自动把库存还回去）。"""
    db.execute("DELETE FROM diaper_events WHERE diaper_log_id = ?", (rid,))
    db.execute("DELETE FROM diaper_logs WHERE id = ?", (rid,))


def _diaper_msg(fields: dict, sku=None) -> str:
    """保存后的提示文案：状态 + 是否扣片 + 扣的哪款。"""
    msg = f"已记录 · {DIAPER_STATUS[fields['status']]}"
    msg += " · 已扣 1 片" if fields["used"] else " · 未使用尿布"
    if fields["used"] and sku is not None:
        msg += f"（{sku['name']}）"
    return msg


@bp.route("/records/diaper", methods=["POST"])
def create_diaper():
    """新增尿布记录：选「使用了」按所选或默认纸尿裤扣 1 片，选「未使用」不扣。"""
    fields, err = _read_diaper_form()
    if err:
        return _err(err)
    db = get_db()
    by = _record_by()
    sku = _pick_diaper_sku(db, fields["sku_raw"]) if fields["used"] else None
    now = utc_now()
    cur = db.execute(
        "INSERT INTO diaper_logs (time, status, color, consistency, contents, used_diaper, sku_id, events, note, record_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (fields["time"], fields["status"], fields["color"], fields["consistency"], fields["contents"], fields["used"],
         sku["id"] if sku is not None else None, fields["events"], fields["note"], by, now, now),
    )
    rid = cur.lastrowid
    if sku is not None:
        _add_diaper_consume(db, sku["id"], rid, fields["time"], by)
    db.commit()
    target = f"/?date={fields['dt'].date().isoformat()}" if fields["dt"].date() != _today_local() else "/"
    return _ok(
        _diaper_msg(fields, sku),
        default_next="/",
        undo={"op": "delete_row", "table": "diaper_logs", "id": rid, "next": (request.form.get("next") or target)},
    )


@bp.route("/records/diaper/<int:rid>", methods=["POST"])
def update_diaper(rid: int):
    """编辑尿布记录：状态 / 所选商品变化时同步扣减流水（同款改时间；换款旧款退回、新款补扣；未使用删流水）。"""
    old = _get_row("diaper_logs", rid)
    fields, err = _read_diaper_form()
    if err:
        return _err(err)
    db = get_db()
    by = _record_by()
    old_used = bool(old["used_diaper"])
    new_used = bool(fields["used"])
    sku = _pick_diaper_sku(db, fields["sku_raw"], old["sku_id"]) if new_used else None
    db.execute(
        "UPDATE diaper_logs SET time = ?, status = ?, color = ?, consistency = ?, contents = ?, used_diaper = ?, sku_id = ?, events = ?, note = ?, updated_at = ? WHERE id = ?",
        (fields["time"], fields["status"], fields["color"], fields["consistency"], fields["contents"], fields["used"],
         sku["id"] if sku is not None else None, fields["events"], fields["note"], utc_now(), rid),
    )
    if new_used:
        if old_used and old["sku_id"] and int(old["sku_id"]) == int(sku["id"]):
            # 同一款：只改时间；历史遗留缺流水则补一条
            cur = db.execute(
                "UPDATE diaper_events SET time = ? WHERE diaper_log_id = ? AND kind = 'consume'",
                (fields["time"], rid),
            )
            if cur.rowcount == 0:
                _add_diaper_consume(db, sku["id"], rid, fields["time"], by)
        else:
            # 未使用→使用，或换款：删旧流水、按新款补扣
            db.execute("DELETE FROM diaper_events WHERE diaper_log_id = ?", (rid,))
            _add_diaper_consume(db, sku["id"], rid, fields["time"], by)
    else:
        db.execute("DELETE FROM diaper_events WHERE diaper_log_id = ?", (rid,))
    db.commit()
    msg = f"已更新 · {DIAPER_STATUS[fields['status']]} · {'已扣 1 片' if new_used else '未使用尿布'}"
    if new_used and sku is not None:
        msg += f"（{sku['name']}）"
    return _ok(msg)


@bp.route("/records/diaper/<int:rid>/delete", methods=["POST"])
def delete_diaper(rid: int):
    """删除尿布记录（连带删除扣减流水，用过的 1 片自动退回当时那款）。"""
    old = _get_row("diaper_logs", rid)
    db = get_db()
    _delete_diaper_log(db, rid)
    db.commit()
    return _ok("已删除尿布记录" + (" · 已退回 1 片" if old["used_diaper"] else ""))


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
# 体温记录
# ------------------------------------------------------------
def _read_temp_form() -> tuple[dict | None, str | None]:
    """读取并校验体温表单；返回 (字段值, 错误文案)。"""
    dt = _parse_local(request.form.get("time"))
    if dt is None:
        return None, "时间格式不对"
    try:
        temp_c = _float_or_none(request.form.get("temp_c"), 34.0, 42.0)
    except ValueError as exc:
        return None, f"体温不对：{exc}"
    if temp_c is None:
        return None, "请填写体温"
    method = (request.form.get("method") or "").strip()
    if method and method not in TEMP_METHODS:
        return None, "测量方式不对"
    note = (request.form.get("note") or "").strip()[:200]
    return {"time": _to_utc_iso(dt), "temp_c": temp_c, "method": method, "note": note}, None


@bp.route("/records/temp", methods=["POST"])
def create_temp():
    """新增体温记录。"""
    fields, err = _read_temp_form()
    if err:
        return _err(err, default_next="/health?view=temp")
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO temp_logs (time, temp_c, method, note, record_by, created_at, updated_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?)",
        (fields["time"], fields["temp_c"], fields["method"], fields["note"], _record_by(), now, now),
    )
    db.commit()
    return _ok(
        f"已记录 · 体温 {_fmt_num(fields['temp_c'])}℃",
        default_next="/health?view=temp",
        undo={"op": "delete_row", "table": "temp_logs", "id": cur.lastrowid},
    )


@bp.route("/records/temp/<int:rid>", methods=["POST"])
def update_temp(rid: int):
    """编辑体温记录。"""
    _get_row("temp_logs", rid)
    fields, err = _read_temp_form()
    if err:
        return _err(err, default_next="/health?view=temp")
    db = get_db()
    db.execute(
        "UPDATE temp_logs SET time = ?, temp_c = ?, method = ?, note = ?, updated_at = ? WHERE id = ?",
        (fields["time"], fields["temp_c"], fields["method"], fields["note"], utc_now(), rid),
    )
    db.commit()
    return _ok("已更新体温记录", default_next="/health?view=temp")


@bp.route("/records/temp/<int:rid>/delete", methods=["POST"])
def delete_temp(rid: int):
    """删除体温记录。"""
    _delete_row("temp_logs", rid)
    return _ok("已删除体温记录", default_next="/health?view=temp")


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
            if table == "diaper_logs":
                # 尿布记录撤销时连带删掉扣减流水，库存自动恢复
                _delete_diaper_log(db, payload.get("id"))
            elif table == "feed_logs":
                # 喂奶记录撤销时退回已扣的奶粉
                _milk_revert_feed(db, payload.get("id"))
                db.execute("DELETE FROM feed_logs WHERE id = ?", (payload.get("id"),))
            else:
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


def _temp_status(temp_c: float) -> dict:
    """体温状态：按常用婴幼儿参考区间粗分（<36℃ 偏低，≥37.3℃ 发热）。"""
    if temp_c < 36.0:
        return {"key": "low", "label": "偏低"}
    if temp_c >= 37.3:
        return {"key": "fever", "label": "发热"}
    return {"key": "normal", "label": "正常"}


def _health_context(view: str, metric: str) -> dict:
    """组装健康页数据：生长 / 疫苗 / 用药 / 体温四段。"""
    db = get_db()
    if view not in ("growth", "vax", "med", "temp"):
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

    # 体温
    temp_rows = []
    for r in db.execute("SELECT * FROM temp_logs ORDER BY time DESC, id DESC").fetchall():
        row = dict(r)
        st = _temp_status(row["temp_c"])
        temp_rows.append(
            {
                **row,
                "time_hhmm": _hhmm(row["time"]),
                "time_local": _local_input(row["time"]),
                "day_label": _rel_day_of_utc(row["time"]),
                "temp_text": _fmt_num(row["temp_c"]),
                "status": st,
                "values_text": f"{_fmt_num(row['temp_c'])}℃" + (f" · {row['method']}" if row["method"] else ""),
            }
        )
    latest_temp = None
    if temp_rows:
        top = temp_rows[0]
        latest_temp = {
            **top,
            "time_text": f"{top['day_label']} {top['time_hhmm']}",
        }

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
        "temp_rows": temp_rows,
        "latest_temp": latest_temp,
        "temp_methods": TEMP_METHODS,
    }


@bp.route("/health")
def health():
    """健康页：生长 / 疫苗 / 用药/补剂 / 体温。"""
    view = (request.args.get("view") or "growth").strip()
    metric = (request.args.get("metric") or "weight").strip()
    return render_template("health.html", **_health_context(view, metric))
