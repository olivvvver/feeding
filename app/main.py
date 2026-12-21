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
from datetime import datetime

from flask import (
    Blueprint,
    Response,
    abort,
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
from .helpers import SHANGHAI, get_setting, safe_next, set_setting
from .seed import SEED_LISTS

bp = Blueprint("main", __name__)

CG_NAME_MAX = 10
ITEM_TITLE_MAX = 60
ITEM_QTY_MAX = 20
ITEM_NOTE_MAX = 200
LIST_NAME_MAX = 20


# ------------------------------------------------------------
# 查询辅助
# ------------------------------------------------------------
def _list_caregivers():
    """按顺序取全部记录人。"""
    return get_db().execute("SELECT id, name, sort, created_at FROM caregivers ORDER BY sort, id").fetchall()


def _list_summaries():
    """清单列表 + 每份清单的完成数/总数。"""
    return get_db().execute(
        """
        SELECT l.id, l.name, l.is_seed, l.sort, l.created_at,
               COUNT(i.id) AS total,
               COALESCE(SUM(CASE WHEN i.checked_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS done
        FROM lists l
        LEFT JOIN list_items i ON i.list_id = l.id
        GROUP BY l.id
        ORDER BY l.sort, l.id
        """
    ).fetchall()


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
        """
        SELECT id, list_id, title, quantity, note, checked_at, checked_by, sort, created_at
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
        "SELECT id, list_id, title, quantity, note, checked_at, checked_by, sort, created_at FROM list_items WHERE id = ?",
        (item_id,),
    ).fetchone()
    if not row:
        abort(404)
    return row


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
# 页面
# ------------------------------------------------------------
@bp.route("/")
def record():
    """记录首页：M2 模块上线前的占位说明页（清单现在就能用）。"""
    return render_template("record.html", active_tab="record")


@bp.route("/health")
def health():
    """健康页：生长 / 疫苗 / 用药，随 M2 上线。"""
    return render_template("health.html", active_tab="health")


@bp.route("/lists")
def lists():
    """清单页：全部清单、进度、当前清单的条目。"""
    summaries = _list_summaries()
    active = _active_list(summaries, request.args.get("list", type=int))
    items = _list_items(active["id"]) if active else []
    return render_template(
        "lists.html",
        active_tab="lists",
        lists=summaries,
        active=active,
        items=items,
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
            "INSERT INTO lists (name, sort, is_seed, created_at) VALUES (?, ?, 1, ?)",
            (seed["name"], base_sort + idx, now),
        )
        list_id = cur.lastrowid
        if first_id is None:
            first_id = list_id
        for j, (title, qty, note) in enumerate(seed["items"]):
            db.execute(
                "INSERT INTO list_items (list_id, title, quantity, note, sort, created_at) VALUES (?, ?, ?, ?, ?, ?)",
                (list_id, title, qty, note, j, now),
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
        flash("给清单起个名字。", "error")
        return redirect(url_for("main.lists"))
    if len(name) > LIST_NAME_MAX:
        flash(f"清单名最多 {LIST_NAME_MAX} 个字。", "error")
        return redirect(url_for("main.lists"))
    db = get_db()
    cur = db.execute(
        "INSERT INTO lists (name, sort, is_seed, created_at) VALUES (?, ?, 0, ?)",
        (name, _next_sort("lists"), utc_now()),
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
    """向指定清单添加条目。"""
    db = get_db()
    lst = db.execute("SELECT id, name FROM lists WHERE id = ?", (list_id,)).fetchone()
    if not lst:
        abort(404)
    title = request.form.get("title", "").strip()
    qty = request.form.get("qty", "").strip()
    note = request.form.get("note", "").strip()
    if not title:
        flash("条目名称不能为空。", "error")
        return redirect(url_for("main.lists", list=list_id))
    if len(title) > ITEM_TITLE_MAX:
        flash(f"名称最多 {ITEM_TITLE_MAX} 个字。", "error")
        return redirect(url_for("main.lists", list=list_id))
    db.execute(
        "INSERT INTO list_items (list_id, title, quantity, note, sort, created_at) VALUES (?, ?, ?, ?, ?, ?)",
        (list_id, title, qty[:ITEM_QTY_MAX], note[:ITEM_NOTE_MAX], _next_sort("list_items", "list_id = ?", (list_id,)), utc_now()),
    )
    db.commit()
    flash(f"已添加到「{lst['name']}」。", "ok")
    return redirect(url_for("main.lists", list=list_id))


@bp.route("/items/<int:item_id>", methods=["POST"])
def update_item(item_id: int):
    """编辑条目：名称、数量、备注（勾选状态只走 toggle 接口）。"""
    item = _get_item(item_id)
    title = request.form.get("title", "").strip()
    qty = request.form.get("qty", "").strip()
    note = request.form.get("note", "").strip()
    if not title:
        flash("条目名称不能为空。", "error")
        return redirect(url_for("main.lists", list=item["list_id"]))
    db = get_db()
    db.execute(
        "UPDATE list_items SET title = ?, quantity = ?, note = ? WHERE id = ?",
        (title[:ITEM_TITLE_MAX], qty[:ITEM_QTY_MAX], note[:ITEM_NOTE_MAX], item_id),
    )
    db.commit()
    flash("已更新条目。", "ok")
    return redirect(url_for("main.lists", list=item["list_id"]))


@bp.route("/items/<int:item_id>/delete", methods=["POST"])
def delete_item(item_id: int):
    """删除条目（硬删除；二次确认在前端完成）。"""
    item = _get_item(item_id)
    db = get_db()
    db.execute("DELETE FROM list_items WHERE id = ?", (item_id,))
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
    db.commit()
    stats = db.execute(
        """
        SELECT COUNT(*) AS total,
               COALESCE(SUM(CASE WHEN checked_at IS NOT NULL THEN 1 ELSE 0 END), 0) AS done
        FROM list_items WHERE list_id = ?
        """,
        (item["list_id"],),
    ).fetchone()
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
        flash(f"名字 1–{CG_NAME_MAX} 个字。", "error")
        return redirect(safe_next())
    db = get_db()
    if db.execute("SELECT 1 FROM caregivers WHERE name = ?", (name,)).fetchone():
        flash("已经有这个名字了。", "error")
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
        flash("原口令不对。", "error")
        return redirect(safe_next())
    if len(new) < 4:
        flash("新口令至少 4 位。", "error")
        return redirect(safe_next())
    if new != confirm:
        flash("两次输入的新口令不一致。", "error")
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
    for lst in db.execute("SELECT id, name, is_seed, created_at FROM lists ORDER BY sort, id").fetchall():
        items = db.execute(
            "SELECT id, title, quantity, note, checked_at, checked_by, created_at FROM list_items WHERE list_id = ? ORDER BY sort, id",
            (lst["id"],),
        ).fetchall()
        lists_out.append(
            {
                "name": lst["name"],
                "is_seed": bool(lst["is_seed"]),
                "created_at": lst["created_at"],
                "items": [dict(row) for row in items],
            }
        )
    caregivers = [row["name"] for row in _list_caregivers()]
    # M2 上线后这里会追加 feed / sleep / diaper / growth / vaccine / med 等记录
    return {
        "app": "喂养本",
        "version": 1,
        "exported_at": utc_now(),
        "caregivers": caregivers,
        "lists": lists_out,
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


@bp.route("/export.csv")
def export_csv():
    """导出清单条目 CSV（带 BOM，Excel / 手机表格可直接打开）。"""
    db = get_db()
    rows = db.execute(
        """
        SELECT l.name AS list_name, i.title, i.quantity, i.note, i.checked_at, i.checked_by
        FROM list_items i JOIN lists l ON l.id = i.list_id
        ORDER BY l.sort, l.id, i.sort, i.id
        """
    ).fetchall()
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["清单", "条目", "数量", "备注", "是否勾选", "勾选人", "勾选时间"])
    for r in rows:
        writer.writerow(
            [
                r["list_name"],
                r["title"],
                r["quantity"],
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
        "start_url": "/lists",
        "scope": "/",
        "display": "standalone",
        "orientation": "portrait",
        "background_color": "#F6F0E6",
        "theme_color": "#F6F0E6",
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
    """从根路径提供 Service Worker（作用域覆盖整个站点）。"""
    resp = send_from_directory("static", "sw.js", mimetype="application/javascript")
    resp.headers["Cache-Control"] = "no-cache"
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp


@bp.route("/healthz")
def healthz():
    """存活探针（Docker healthcheck 使用，无需登录）。"""
    return jsonify({"status": "ok"})
