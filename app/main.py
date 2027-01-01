"""页面路由、清单/记录人/设置接口、导出与 PWA 资源。

M1 提供：
* 登录后的三个 tab：记录（M2 占位）、清单（完整可用）、健康（M2 占位）
* 清单与条目的增删改、勾选（带勾选人与时间）
* 记录人名单的增删、家庭口令修改
* 数据导出 CSV / JSON
"""

from __future__ import annotations

import csv
import io
import json
from datetime import date, datetime
from pathlib import Path

from flask import (
    Blueprint,
    Response,
    abort,
    current_app,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash

from . import backup
from .db import get_db, utc_now
from .records import _age_texts, _set_birth, _set_baby_name
from .helpers import (
    SHANGHAI,
    HOME_ACTION_KEYS,
    flash_field,
    get_home_actions,
    get_setting,
    item_amount_cents,
    parse_price_cents,
    parse_qty,
    qty_text,
    safe_next,
    set_setting,
    yuan_text,
)
from .seed import CATEGORIES, SEED_LISTS

bp = Blueprint("main", __name__)

CG_NAME_MAX = 10
ITEM_TITLE_MAX = 60
ITEM_BRAND_MAX = 40
ITEM_UNIT_MAX = 6
ITEM_NOTE_MAX = 200
LIST_NAME_MAX = 20

# 清单条目查询列（分组 / 品牌型号 / 数量数字 / 单位 / 单价）
ITEM_COLS = (
    "id, list_id, category, title, brand, qty, unit, price_cents, note, "
    "checked_at, checked_by, sort, created_at"
)


# ------------------------------------------------------------
# 查询辅助
# ------------------------------------------------------------
def _list_caregivers():
    """按顺序取全部记录人。"""
    return get_db().execute("SELECT id, name, sort, created_at FROM caregivers ORDER BY sort, id").fetchall()


def _list_summaries():
    """清单列表 + 每份清单的完成数/总数，最近编辑过的排最前。"""
    return get_db().execute(
        """
        SELECT l.id, l.name, l.kind, l.is_seed, l.sort, l.created_at, l.updated_at,
               COUNT(i.id) AS total,
               COALESCE(SUM(CASE WHEN i.checked_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS done
        FROM lists l
        LEFT JOIN list_items i ON i.list_id = l.id
        GROUP BY l.id
        ORDER BY l.updated_at DESC, l.sort, l.id
        """
    ).fetchall()


def _touch_list(db, list_id: int, now: str | None = None) -> None:
    """记录清单最近一次被改动的时间（调用方负责 commit）。"""
    db.execute("UPDATE lists SET updated_at = ? WHERE id = ?", (now or utc_now(), list_id))


def _active_list(lists, wanted_id):
    """选出当前清单：优先 URL 里的 list 参数，否则第一份；没有清单返回 None。"""
    if not lists:
        return None
    if wanted_id is not None:
        for lst in lists:
            if lst["id"] == wanted_id:
                return lst
    return lists[0]


def _list_items(list_id: int):
    """某清单的条目：未勾选在前，已勾选沉底（按勾选时间倒序）。"""
    return get_db().execute(
        f"""
        SELECT {ITEM_COLS}
        FROM list_items
        WHERE list_id = ?
        ORDER BY CASE WHEN checked_at IS NULL THEN 0 ELSE 1 END,
                 checked_at DESC, sort, id
        """,
        (list_id,),
    ).fetchall()


def _get_item(item_id: int):
    """按 id 取条目，不存在 404。"""
    row = get_db().execute(
        f"SELECT {ITEM_COLS} FROM list_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not row:
        abort(404)
    return row


def _list_kind(list_id: int) -> str:
    """取清单类型：supply=物资清单（完整条目表单），todo=待办清单（只有名称+备注）。"""
    row = get_db().execute("SELECT kind FROM lists WHERE id = ?", (list_id,)).fetchone()
    return (row["kind"] if row else "todo") or "todo"


def _decorate_item(row) -> dict:
    """把条目行补上展示用字段：数量标签、单价/小计文本、金额元信息。"""
    item = dict(row)
    qty = item["qty"]
    unit = item["unit"] or ""
    price = item["price_cents"]
    item["qty_text"] = qty_text(qty)
    if qty is not None:
        item["qty_label"] = f"×{item['qty_text']}" + (f" {unit}" if unit else "")
    else:
        item["qty_label"] = ""
    amount = item_amount_cents(price, qty)
    item["amount_cents"] = amount
    item["price_text"] = yuan_text(price) if price is not None else ""
    item["amount_text"] = yuan_text(amount) if amount is not None else ""
    # 条目第二行的金额说明：如「¥50/包 × 2」「¥50」
    if price is not None:
        if qty is not None:
            per = f"¥{item['price_text']}" + (f"/{unit}" if unit else "")
            item["money_meta"] = f"{per} × {item['qty_text']}"
        else:
            item["money_meta"] = f"¥{item['price_text']}"
    else:
        item["money_meta"] = ""
    return item


def _item_stats(items) -> dict:
    """统计一组条目：总数、已勾选数、金额合计（分）与已备金额（分）。

    金额合计为 None 表示这一组没有任何条目填了单价。
    """
    total = len(items)
    done = sum(1 for it in items if it["checked_at"])
    priced = [it for it in items if it["amount_cents"] is not None]
    amount_total = sum(it["amount_cents"] for it in priced) if priced else None
    amount_done = (
        sum(it["amount_cents"] for it in priced if it["checked_at"]) if priced else None
    )
    return {
        "total": total,
        "done": done,
        "amount_total": amount_total,
        "amount_done": amount_done,
    }


def _read_item_form(rich: bool = True) -> tuple[dict, str | None]:
    """读取条目表单并校验；返回 (字段值, 错误文案)。

    rich=False（待办清单）时忽略分组 / 品牌 / 数量 / 单价，只保留名称与备注。
    """
    title = request.form.get("title", "").strip()
    note = request.form.get("note", "").strip()
    if not rich:
        if not title:
            return {}, "条目名称不能为空。"
        if len(title) > ITEM_TITLE_MAX:
            return {}, f"名称最多 {ITEM_TITLE_MAX} 个字。"
        return {
            "category": "",
            "title": title,
            "brand": "",
            "qty": None,
            "unit": "",
            "price_cents": None,
            "note": note[:ITEM_NOTE_MAX],
        }, None
    category = request.form.get("category", "").strip()
    brand = request.form.get("brand", "").strip()
    unit = request.form.get("unit", "").strip()
    if not title:
        return {}, "条目名称不能为空。"
    if len(title) > ITEM_TITLE_MAX:
        return {}, f"名称最多 {ITEM_TITLE_MAX} 个字。"
    if category and category not in CATEGORIES:
        return {}, "分组只能选 产房 / 待产包 / 孕妈 / 小宝宝 / 家里。"
    if len(brand) > ITEM_BRAND_MAX:
        return {}, f"品牌型号最多 {ITEM_BRAND_MAX} 个字。"
    if len(unit) > ITEM_UNIT_MAX:
        return {}, f"单位最多 {ITEM_UNIT_MAX} 个字。"
    try:
        qty = parse_qty(request.form.get("qty"))
        price_cents = parse_price_cents(request.form.get("price"))
    except ValueError as exc:
        return {}, str(exc)
    return {
        "category": category,
        "title": title,
        "brand": brand,
        "qty": qty,
        "unit": unit,
        "price_cents": price_cents,
        "note": note[:ITEM_NOTE_MAX],
    }, None


def _today_str() -> str:
    """上海时区的日期 YYYY-MM-DD。"""
    return datetime.now(SHANGHAI).strftime("%Y-%m-%d")


def _next_sort(table: str, where: str = "", params: tuple = ()) -> int:
    """计算某表（可带分组条件）下一个 sort 值（max + 1）。"""
    sql = f"SELECT COALESCE(MAX(sort), -1) + 1 AS n FROM {table}"
    if where:
        sql += f" WHERE {where}"
    row = get_db().execute(sql, params).fetchone()
    return int(row["n"]) if row else 0


# ------------------------------------------------------------
# 页面（记录 / 健康 由 records 蓝图提供）
# ------------------------------------------------------------
@bp.route("/me")
def me():
    """我的页：宝宝小卡 + 清单 / 设置入口。"""
    db = get_db()
    baby = db.execute("SELECT birth_date, name FROM baby_profile WHERE id = 1").fetchone()
    birth = baby["birth_date"] if baby and baby["birth_date"] else None
    baby_name = (baby["name"] or "").strip() if baby and baby["name"] else ""
    return render_template(
        "me.html", active_tab="me", birth_date=birth or "", age=_age_texts(birth), baby_name=baby_name
    )


@bp.route("/settings/baby-profile", methods=["POST"])
def set_baby_profile():
    """保存宝宝信息（名字 + 出生日期，「我的」页宝宝卡 / 疫苗页入口共用）。"""
    name = (request.form.get("name") or "").strip()
    if len(name) > 20:
        flash("宝宝名字太长了（最多 20 字）", "err")
        return redirect(safe_next("/"))
    raw = (request.form.get("birth_date") or "").strip()
    if raw:
        try:
            birth = date.fromisoformat(raw).isoformat()
        except ValueError:
            flash("出生日期格式不对", "err")
            return redirect(safe_next("/"))
    else:
        birth = None
    _set_baby_name(name or None)
    _set_birth(birth)
    get_db().commit()
    flash("已保存宝宝信息" + (f"：{name}" if name else ""))
    return redirect(safe_next("/"))


@bp.route("/lists")
def lists():
    """清单页：全部清单、进度、当前清单（可分组）的条目与金额。"""
    summaries = _list_summaries()
    active = _active_list(summaries, request.args.get("list", type=int))
    items = [_decorate_item(r) for r in _list_items(active["id"])] if active else []
    # 只要有条目带分组，就按 产房 / 待产包 / 孕妈 / 小宝宝 / 家里 / 未分组 分区展示
    grouped = any(it["category"] for it in items)
    groups = []
    if grouped:
        for key in list(CATEGORIES) + [""]:
            gitems = [it for it in items if (it["category"] or "") == key]
            if not gitems:
                continue
            groups.append({"key": key, "name": key or "未分组", "items": gitems, **_item_stats(gitems)})
    stats = _item_stats(items)
    return render_template(
        "lists.html",
        active_tab="me",
        lists=summaries,
        active=active,
        items=items,
        grouped=grouped,
        groups=groups,
        stats=stats,
        categories=CATEGORIES,
        rich=bool(active and active["kind"] == "supply"),
        seed_imported=get_setting("seed_imported") == "1",
    )


# ------------------------------------------------------------
# 清单与条目
# ------------------------------------------------------------
@bp.route("/lists/seed-import", methods=["POST"])
def import_seed_lists():
    """一键导入三份种子清单（待产物资 / 产后爸爸必做 / 自定义），只导入一次。"""
    if get_setting("seed_imported") == "1":
        flash("种子清单已经导入过了，可直接在清单里改。", "info")
        return redirect(url_for("main.lists"))
    db = get_db()
    now = utc_now()
    first_id = None
    base_sort = _next_sort("lists")
    for idx, seed in enumerate(SEED_LISTS):
        cur = db.execute(
            "INSERT INTO lists (name, kind, sort, is_seed, created_at, updated_at) VALUES (?, ?, ?, 1, ?, ?)",
            (seed["name"], seed.get("kind", "todo"), base_sort + idx, now, now),
        )
        list_id = cur.lastrowid
        if first_id is None:
            first_id = list_id
        for j, item in enumerate(seed["items"]):
            db.execute(
                "INSERT INTO list_items (list_id, category, title, brand, qty, unit, price_cents, note, sort, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (
                    list_id,
                    item["category"],
                    item["title"],
                    item["brand"],
                    item["qty"],
                    item["unit"],
                    None if item["price"] is None else int(round(item["price"] * 100)),
                    item["note"],
                    j,
                    now,
                ),
            )
    set_setting("seed_imported", "1")
    db.commit()
    flash("已导入三份种子清单，可以自由增删改。", "ok")
    return redirect(url_for("main.lists", list=first_id))


@bp.route("/lists", methods=["POST"])
def create_list():
    """新建一份空清单。"""
    name = request.form.get("name", "").strip()
    if not name:
        flash_field("newListDialog", "nlName", "给清单起个名字。", name)
        return redirect(url_for("main.lists"))
    if len(name) > LIST_NAME_MAX:
        flash_field("newListDialog", "nlName", f"清单名最多 {LIST_NAME_MAX} 个字。", name)
        return redirect(url_for("main.lists"))
    kind = request.form.get("kind", "todo").strip()
    if kind not in ("todo", "supply"):
        kind = "todo"
    db = get_db()
    now = utc_now()
    cur = db.execute(
        "INSERT INTO lists (name, kind, sort, is_seed, created_at, updated_at) VALUES (?, ?, ?, 0, ?, ?)",
        (name, kind, _next_sort("lists"), now, now),
    )
    db.commit()
    flash(f"已新建清单「{name}」。", "ok")
    return redirect(url_for("main.lists", list=cur.lastrowid))


@bp.route("/lists/<int:list_id>/delete", methods=["POST"])
def delete_list(list_id: int):
    """删除整份清单及其全部条目（硬删除；二次确认在前端完成）。"""
    db = get_db()
    lst = db.execute("SELECT id, name FROM lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        abort(404)
    db.execute("DELETE FROM list_items WHERE list_id = ?", (list_id,))
    db.execute("DELETE FROM lists WHERE id = ?", (list_id,))
    # 清单全部删空后复位导入标记，空状态可重新导入种子清单
    if db.execute("SELECT COUNT(*) AS n FROM lists").fetchone()["n"] == 0:
        set_setting("seed_imported", "0")
    db.commit()
    flash(f"已删除清单「{lst['name']}」。", "ok")
    return redirect(url_for("main.lists"))


@bp.route("/lists/<int:list_id>/items", methods=["POST"])
def create_item(list_id: int):
    """向指定清单添加条目（含分组、品牌型号、数量、单价、备注）。"""
    db = get_db()
    lst = db.execute("SELECT id, name FROM lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        abort(404)
    fields, err = _read_item_form(rich=_list_kind(list_id) == "supply")
    if err:
        flash(err, "error")
        return redirect(url_for("main.lists", list=list_id))
    now = utc_now()
    db.execute(
        "INSERT INTO list_items (list_id, category, title, brand, qty, unit, price_cents, note, sort, created_at) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (
            list_id,
            fields["category"],
            fields["title"],
            fields["brand"],
            fields["qty"],
            fields["unit"],
            fields["price_cents"],
            fields["note"],
            _next_sort("list_items", "list_id = ?", (list_id,)),
            now,
        ),
    )
    _touch_list(db, list_id, now)
    db.commit()
    flash(f"已添加到「{lst['name']}」。", "ok")
    return redirect(url_for("main.lists", list=list_id))


@bp.route("/items/<int:item_id>", methods=["POST"])
def update_item(item_id: int):
    """编辑条目：分组、名称、品牌型号、数量、单位、单价、备注（勾选状态只走 toggle 接口）。"""
    item = _get_item(item_id)
    fields, err = _read_item_form(rich=_list_kind(item["list_id"]) == "supply")
    if err:
        flash(err, "error")
        return redirect(url_for("main.lists", list=item["list_id"]))
    db = get_db()
    db.execute(
        "UPDATE list_items SET category = ?, title = ?, brand = ?, qty = ?, unit = ?, price_cents = ?, note = ? WHERE id = ?",
        (
            fields["category"],
            fields["title"],
            fields["brand"],
            fields["qty"],
            fields["unit"],
            fields["price_cents"],
            fields["note"],
            item_id,
        ),
    )
    _touch_list(db, item["list_id"])
    db.commit()
    flash("已更新条目。", "ok")
    return redirect(url_for("main.lists", list=item["list_id"]))


@bp.route("/items/<int:item_id>/delete", methods=["POST"])
def delete_item(item_id: int):
    """删除条目（硬删除；二次确认在前端完成）。"""
    item = _get_item(item_id)
    db = get_db()
    db.execute("DELETE FROM list_items WHERE id = ?", (item_id,))
    _touch_list(db, item["list_id"])
    db.commit()
    flash("已删除条目。", "ok")
    return redirect(url_for("main.lists", list=item["list_id"]))


@bp.route("/api/items/<int:item_id>/toggle", methods=["POST"])
def toggle_item(item_id: int):
    """点按勾选/取消勾选：写入勾选人与勾选时间，返回最新统计供前端即时刷新。"""
    item = _get_item(item_id)
    body = request.get_json(silent=True) or {}
    checked = bool(body.get("checked"))
    by = str(body.get("by") or "").strip()[:CG_NAME_MAX]
    db = get_db()
    if checked:
        if not by:
            return jsonify({"error": "先选记录人"}), 400
        # 记录人必须是名单内姓名，避免乱写
        exists = db.execute("SELECT 1 FROM caregivers WHERE name = ?", (by,)).fetchone()
        if not exists:
            return jsonify({"error": "记录人不在名单里"}), 400
        checked_at = utc_now()
        db.execute(
            "UPDATE list_items SET checked_at = ?, checked_by = ? WHERE id = ?",
            (checked_at, by, item_id),
        )
    else:
        checked_at = None
        db.execute("UPDATE list_items SET checked_at = NULL, checked_by = '' WHERE id = ?", (item_id,))
    _touch_list(db, item["list_id"])
    db.commit()
    # 返回刷新后的整份清单统计与该条目所在分组的统计，供前端即时更新进度条、总额与分组头
    all_items = [_decorate_item(r) for r in _list_items(item["list_id"])]
    stats = _item_stats(all_items)
    cat = item["category"] or ""
    group_items = [it for it in all_items if (it["category"] or "") == cat]
    group_stats = _item_stats(group_items)
    group_stats["key"] = cat
    group_stats["name"] = cat or "未分组"
    return jsonify(
        {
            "ok": True,
            "id": item_id,
            "checked": checked,
            "checked_by": by if checked else "",
            "checked_at": checked_at,
            "checked_at_text": _time_text(checked_at) if checked else "",
            "total": stats["total"],
            "done": stats["done"],
            "amount_total_cents": stats["amount_total"],
            "amount_done_cents": stats["amount_done"],
            "group": group_stats,
        }
    )


def _time_text(value: str | None) -> str:
    """服务端时间显示：交给 helpers 的 fmt_dt（今天 HH:MM，其他 M月D日 HH:MM）。"""
    from .helpers import fmt_dt

    return fmt_dt(value)


# ------------------------------------------------------------
# 记录人
# ------------------------------------------------------------
@bp.route("/caregivers", methods=["POST"])
def add_caregiver():
    """添加记录人（1–10 字，重名拒绝）。"""
    name = request.form.get("name", "").strip()
    if not name or len(name) > CG_NAME_MAX:
        flash_field("addCaregiverDialog", "cgNew", f"名字 1–{CG_NAME_MAX} 个字。", name)
        return redirect(safe_next())
    db = get_db()
    if db.execute("SELECT 1 FROM caregivers WHERE name = ?", (name,)).fetchone():
        flash_field("addCaregiverDialog", "cgNew", "已经有这个名字了。", name)
        return redirect(safe_next())
    db.execute(
        "INSERT INTO caregivers (name, sort, created_at) VALUES (?, ?, ?)",
        (name, _next_sort("caregivers"), utc_now()),
    )
    db.commit()
    flash(f"已添加记录人：{name}。", "ok")
    return redirect(safe_next())


@bp.route("/caregivers/<int:cid>/delete", methods=["POST"])
def delete_caregiver(cid: int):
    """删除记录人（至少保留一位；历史记录里的姓名文本不受影响）。"""
    db = get_db()
    row = db.execute("SELECT id, name FROM caregivers WHERE id = ?", (cid,)).fetchone()
    if not row:
        abort(404)
    count = db.execute("SELECT COUNT(*) AS n FROM caregivers").fetchone()["n"]
    if count <= 1:
        flash("至少保留一位记录人。", "error")
        return redirect(safe_next())
    db.execute("DELETE FROM caregivers WHERE id = ?", (cid,))
    db.commit()
    flash(f"已删除记录人：{row['name']}。", "ok")
    return redirect(safe_next())


# ------------------------------------------------------------
# 设置：首页模块显示与顺序
# ------------------------------------------------------------
@bp.route("/settings/home-actions", methods=["POST"])
def set_home_actions():
    """保存首页大按钮区五个模块的顺序与显隐（全家人共用一份配置）。"""
    order = [k.strip() for k in (request.form.get("order") or "").split(",") if k.strip()]
    hidden = [k.strip() for k in (request.form.get("hidden") or "").split(",") if k.strip()]
    # 顺序必须是五个合法 key 的一个不重排列；hidden 只保留合法 key（防脏数据）
    if sorted(order) != sorted(HOME_ACTION_KEYS):
        flash("首页模块配置不完整，已保留原设置。", "error")
        return redirect(safe_next())
    hidden = [k for k in hidden if k in HOME_ACTION_KEYS]
    set_setting("home_actions", json.dumps({"order": order, "hidden": hidden}, ensure_ascii=False))
    db = get_db()
    db.commit()
    flash("首页模块已更新。", "ok")
    return redirect(safe_next())


# ------------------------------------------------------------
# 设置：修改家庭口令
# ------------------------------------------------------------
@bp.route("/settings/passcode", methods=["POST"])
def change_passcode():
    """修改家庭口令：校验旧口令 → 写入新哈希（不落明文）。"""
    old = request.form.get("old", "").strip()
    new = request.form.get("new", "").strip()
    confirm = request.form.get("confirm", "").strip()
    stored = get_setting("passcode_hash", "") or ""
    if not check_password_hash(stored, old):
        flash_field("passDialog", "oldPass", "原口令不对。")
        return redirect(safe_next())
    if len(new) < 4:
        flash_field("passDialog", "newPass", "新口令至少 4 位。")
        return redirect(safe_next())
    if new != confirm:
        flash_field("passDialog", "confirmPass", "两次输入的新口令不一致。")
        return redirect(safe_next())
    set_setting("passcode_hash", generate_password_hash(new))
    get_db().commit()
    flash("家庭口令已更新。", "ok")
    return redirect(safe_next())


# ------------------------------------------------------------
# 导出
# ------------------------------------------------------------
def _export_payload() -> dict:
    """导出数据：清单 / 条目 / 记录人（不含口令哈希等敏感配置）。"""
    db = get_db()
    lists_out = []
    for lst in db.execute(
        "SELECT id, name, kind, is_seed, created_at, updated_at FROM lists ORDER BY sort, id"
    ).fetchall():
        items = db.execute(
            f"SELECT {ITEM_COLS} FROM list_items WHERE list_id = ? ORDER BY sort, id",
            (lst["id"],),
        ).fetchall()
        lists_out.append(
            {
                "name": lst["name"],
                "kind": lst["kind"],
                "is_seed": bool(lst["is_seed"]),
                "created_at": lst["created_at"],
                "updated_at": lst["updated_at"],
                "items": [
                    {
                        "id": it["id"],
                        "category": it["category"],
                        "title": it["title"],
                        "brand": it["brand"],
                        "qty": it["qty"],
                        "unit": it["unit"],
                        "price_cents": it["price_cents"],
                        "amount_cents": it_amount,
                        "note": it["note"],
                        "checked_at": it["checked_at"],
                        "checked_by": it["checked_by"],
                        "created_at": it["created_at"],
                    }
                    for it in items
                    for it_amount in [item_amount_cents(it["price_cents"], it["qty"])]
                ],
            }
        )
    caregivers = [row["name"] for row in _list_caregivers()]
    # M2 记录：喂奶 / 睡眠 / 尿布 / 生长 / 体温 / 疫苗 / 用药 / 用药提醒 / 宝宝生日
    baby = db.execute("SELECT birth_date, updated_at FROM baby_profile WHERE id = 1").fetchone()
    records_out = {
        "baby": {"birth_date": baby["birth_date"] if baby else None},
        "feed_logs": [dict(r) for r in db.execute("SELECT * FROM feed_logs ORDER BY time, id").fetchall()],
        "sleep_sessions": [dict(r) for r in db.execute("SELECT * FROM sleep_sessions ORDER BY start_at, id").fetchall()],
        "diaper_logs": [dict(r) for r in db.execute("SELECT * FROM diaper_logs ORDER BY time, id").fetchall()],
        "diaper_skus": [dict(r) for r in db.execute("SELECT * FROM diaper_skus ORDER BY id").fetchall()],
        "diaper_events": [dict(r) for r in db.execute("SELECT * FROM diaper_events ORDER BY time, id").fetchall()],
        "milk_products": [dict(r) for r in db.execute("SELECT * FROM milk_products ORDER BY id").fetchall()],
        "milk_cans": [dict(r) for r in db.execute("SELECT * FROM milk_cans ORDER BY id").fetchall()],
        "milk_events": [dict(r) for r in db.execute("SELECT * FROM milk_events ORDER BY time, id").fetchall()],
        "growth_logs": [dict(r) for r in db.execute("SELECT * FROM growth_logs ORDER BY date, id").fetchall()],
        "temp_logs": [dict(r) for r in db.execute("SELECT * FROM temp_logs ORDER BY time, id").fetchall()],
        "vaccine_records": [dict(r) for r in db.execute("SELECT * FROM vaccine_records ORDER BY date, id").fetchall()],
        "med_logs": [dict(r) for r in db.execute("SELECT * FROM med_logs ORDER BY time, id").fetchall()],
        "med_reminders": [dict(r) for r in db.execute("SELECT * FROM med_reminders ORDER BY id").fetchall()],
    }
    return {
        "app": "喂养本",
        "version": 2,
        "exported_at": utc_now(),
        "caregivers": caregivers,
        "lists": lists_out,
        **records_out,
    }


@bp.route("/export.json")
def export_json():
    """导出全部数据 JSON（附件下载）。"""
    payload = json.dumps(_export_payload(), ensure_ascii=False, indent=2)
    filename = f"feeding-backup-{datetime.now(SHANGHAI).strftime('%Y%m%d-%H%M')}.json"
    return Response(
        payload,
        mimetype="application/json; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.route("/export/records.csv")
def export_records_csv():
    """导出全部记录为 CSV（喂奶 / 睡眠 / 尿布 / 生长 / 体温 / 疫苗 / 用药，带 BOM）。"""
    db = get_db()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["类型", "时间或日期", "内容", "备注", "记录人"])

    def ts(value: str | None) -> str:
        """UTC 时间 → 上海本地 YYYY-MM-DD HH:MM。"""
        from .records import _local_dt

        dt = _local_dt(value)
        return dt.strftime("%Y-%m-%d %H:%M") if dt else ""

    for r in db.execute("SELECT * FROM feed_logs ORDER BY time, id"):
        label = "母乳" if r["type"] == "breast_milk" else "奶粉"
        from .records import _is_night_feed

        night = " · 夜奶" if _is_night_feed(r["time"]) else ""
        writer.writerow(["喂奶", ts(r["time"]), f"{label} {r['amount_ml']} ml{night}", r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM sleep_sessions ORDER BY start_at, id"):
        end = ts(r["end_at"]) if r["end_at"] else "进行中"
        writer.writerow(["睡眠", ts(r["start_at"]), f"{ts(r['start_at'])} – {end}", r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM diaper_logs ORDER BY time, id"):
        from .records import DIAPER_CONTENTS, DIAPER_CONSISTENCIES, DIAPER_EVENTS, DIAPER_STATUS, STOOL_COLORS, URINE_COLORS, _csv_pick

        status = r["status"]
        parts = [DIAPER_STATUS.get(status, status)]
        if r["used_diaper"]:
            parts.append("使用了")
        else:
            parts.append("未使用")
        color_label = (URINE_COLORS if status == "wet" else STOOL_COLORS).get(r["color"] or "", "")
        if color_label:
            parts.append(color_label)
        if status != "wet":
            cons = DIAPER_CONSISTENCIES.get(r["consistency"] or "", "")
            if cons:
                parts.append(cons)
            parts.extend(DIAPER_CONTENTS[k] for k in _csv_pick(r["contents"], DIAPER_CONTENTS))
        parts.extend(DIAPER_EVENTS[k] for k in _csv_pick(r["events"], DIAPER_EVENTS))
        writer.writerow(["尿布", ts(r["time"]), " · ".join(parts), r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM growth_logs ORDER BY date, id"):
        parts = []
        if r["weight_kg"] is not None:
            parts.append(f"体重 {r['weight_kg']}kg")
        if r["height_cm"] is not None:
            parts.append(f"身长 {r['height_cm']}cm")
        if r["head_cm"] is not None:
            parts.append(f"头围 {r['head_cm']}cm")
        writer.writerow(["生长", r["date"], " ".join(parts), r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM temp_logs ORDER BY time, id"):
        parts = f"{r['temp_c']}℃" + (f" · {r['method']}" if r["method"] else "")
        writer.writerow(["体温", ts(r["time"]), parts, r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM vaccine_records ORDER BY date, id"):
        writer.writerow(["疫苗", r["date"], f"{r['name']} 第 {r['dose_no']} 剂 {r['site']}".strip(), r["note"], r["record_by"]])
    for r in db.execute("SELECT * FROM med_logs ORDER BY time, id"):
        writer.writerow(["用药/补剂", ts(r["time"]), f"{r['drug']} {r['dose']}".strip(), r["note"], r["record_by"]])
    data = "\ufeff" + buf.getvalue()
    filename = f"feeding-records-{datetime.now(SHANGHAI).strftime('%Y%m%d-%H%M')}.csv"
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


@bp.route("/export.csv")
def export_csv():
    """导出清单条目 CSV（带 BOM，Excel / 手机表格可直接打开）。"""
    db = get_db()
    rows = db.execute(
        f"""
        SELECT l.name AS list_name, {', '.join('i.' + c.strip() for c in ITEM_COLS.split(','))}
        FROM list_items i JOIN lists l ON l.id = i.list_id
        ORDER BY l.sort, l.id, i.sort, i.id
        """
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["清单", "分组", "条目", "品牌型号", "数量", "单位", "单价(元)", "金额(元)", "备注", "是否勾选", "勾选人", "勾选时间"])
    for r in rows:
        qty = r["qty"]
        writer.writerow(
            [
                r["list_name"],
                r["category"],
                r["title"],
                r["brand"],
                "" if qty is None else qty_text(qty),
                r["unit"],
                "" if r["price_cents"] is None else yuan_text(r["price_cents"]),
                yuan_text(item_amount_cents(r["price_cents"], qty)),
                r["note"],
                "是" if r["checked_at"] else "否",
                r["checked_by"],
                _time_text(r["checked_at"]),
            ]
        )
    data = "\ufeff" + buf.getvalue()
    filename = f"feeding-lists-{datetime.now(SHANGHAI).strftime('%Y%m%d-%H%M')}.csv"
    return Response(
        data,
        mimetype="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )


# ------------------------------------------------------------
# PWA 与健康检查
# ------------------------------------------------------------
@bp.route("/manifest.webmanifest")
def manifest():
    """PWA manifest：主屏名称、图标、主题色与启动入口。"""
    data = {
        "name": "喂养本",
        "short_name": "喂养本",
        "description": "给一家人用的宝宝记录",
        "lang": "zh-CN",
        "start_url": "/",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#FBF3E4",
        "theme_color": "#FBF3E4",
        "icons": [
            {"src": "/static/icons/icon-192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
            {"src": "/static/icons/icon-maskable-512.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"},
        ],
    }
    return Response(
        json.dumps(data, ensure_ascii=False),
        mimetype="application/manifest+json",
        headers={"Cache-Control": "public, max-age=3600"},
    )


@bp.route("/sw.js")
def service_worker():
    """从根路径提供 Service Worker（作用域覆盖整个站点），版本号占位符替换为当前 ASSET_VERSION。"""
    version = current_app.config["ASSET_VERSION"]
    sw_path = Path(__file__).resolve().parent / "static" / "sw.js"
    body = sw_path.read_text(encoding="utf-8").replace("__ASSET_VERSION__", version)
    resp = Response(body, mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.route("/healthz")
def healthz():
    """存活探针（Docker healthcheck 使用，无需登录）。"""
    return jsonify({"status": "ok"})
