"""Flask 应用工厂与路由：录入、规划、收工登记、按实况重排。"""

from __future__ import annotations

import json
import os

from flask import Flask, flash, redirect, render_template, request, url_for

from . import db
from .planner import (
    BLUE_HALL,
    MAX_BOARDS,
    RED_HALL,
    PlannerError,
    boards_to_mask,
    is_safe,
    mask_to_boards,
    plan_batch,
    unsafe_reason,
    validate_boards,
)


def create_app(db_path=None):
    app = Flask(__name__)
    app.config["SECRET_KEY"] = os.environ.get("GUIDE_SECRET_KEY", "dev-secret-change-me")
    if db_path is None:
        db_path = os.environ.get("GUIDE_DB_PATH") or os.path.join(
            app.instance_path, "guide.db"
        )
    os.makedirs(os.path.dirname(os.path.abspath(db_path)), exist_ok=True)
    db.init_db(db_path)

    def conn():
        return db.get_db(db_path)

    @app.context_processor
    def inject_helpers():
        return {
            "RED_HALL": RED_HALL,
            "BLUE_HALL": BLUE_HALL,
            "MAX_BOARDS": MAX_BOARDS,
            "hall_label": lambda h: "红展厅" if h == RED_HALL else "蓝展厅",
        }

    @app.route("/", methods=["GET"])
    def index():
        with conn() as c:
            boards, n = db.load_config(c)
            status = db.render_status(c)
        result = None
        if boards is not None:
            result = plan_batch(boards, status["mask"])
        return render_template(
            "index.html", boards=boards, n=n or MAX_BOARDS, status=status, result=result
        )

    @app.route("/config", methods=["POST"])
    def set_config():
        try:
            n = int(request.form.get("board_count", "0"))
        except ValueError:
            n = 0
        if not 1 <= n <= MAX_BOARDS:
            flash(f"牌的数量必须在 1..{MAX_BOARDS} 之间", "error")
            return redirect(url_for("index"))
        raw = []
        for i in range(1, n + 1):
            raw.append(
                {
                    "old": {
                        "red": request.form.get(f"old_red_{i}", ""),
                        "blue": request.form.get(f"old_blue_{i}", ""),
                    },
                    "new": {
                        "red": request.form.get(f"new_red_{i}", ""),
                        "blue": request.form.get(f"new_blue_{i}", ""),
                    },
                }
            )
        try:
            boards = validate_boards(raw)
        except PlannerError as exc:
            flash(f"录入失败：{exc}", "error")
            return redirect(url_for("index"))

        # 两个极端局面都必须安全，否则物理上就不可能完成换牌
        if not is_safe(boards, 0):
            flash("录入失败：全旧局面走不通——" + unsafe_reason(boards, 0), "error")
            return redirect(url_for("index"))
        full = (1 << n) - 1
        if not is_safe(boards, full):
            flash("录入失败：全新局面走不通——" + unsafe_reason(boards, full), "error")
            return redirect(url_for("index"))

        with conn() as c:
            db.save_config(c, boards)
        flash(f"已保存 {n} 块牌的两面箭头配置", "ok")
        return redirect(url_for("index"))

    @app.route("/plan", methods=["POST"])
    def make_plan():
        with conn() as c:
            boards, n = db.load_config(c)
            if boards is None:
                flash("请先录入牌面配置", "error")
                return redirect(url_for("index"))
            mask = db.current_mask(c)
            old = db.active_plan(c)
            result = plan_batch(boards, mask)
            if result["ok"]:
                plan_id = db.insert_plan(c, result["batch"], mask)
                if old is not None:
                    db.supersede_plan(
                        c, old["id"], f"按实况重排，由新清单 #{plan_id} 替代"
                    )
                flash(
                    f"已生成清单 #{plan_id}：可同时换 {result['size']} 块 → "
                    f"{result['batch']}（批内任意顺序、任意子集先完成均安全）",
                    "ok",
                )
            else:
                if old is not None:
                    db.withdraw_plan(c, old["id"], result["reason"])
                flash("无法给出可同时换的批次，旧清单已撤下：" + result["reason"], "error")
        return redirect(url_for("index"))

    @app.route("/swap", methods=["POST"])
    def record_swap():
        with conn() as c:
            boards, n = db.load_config(c)
            if boards is None:
                flash("请先录入牌面配置", "error")
                return redirect(url_for("index"))
            ids = sorted(int(x) for x in request.form.getlist("swapped_boards"))
            note = request.form.get("note", "").strip()
            if not ids:
                flash("没有勾选任何牌，未登记", "error")
                return redirect(url_for("index"))
            if any(not 1 <= b <= n for b in ids):
                flash("勾选了不存在的牌号", "error")
                return redirect(url_for("index"))

            mask_before = db.current_mask(c)
            already = set(mask_to_boards(mask_before))
            fresh = [b for b in ids if b not in already]
            if not fresh:
                flash("勾选的牌此前均已登记过（已换的牌不翻回），未重复记账", "error")
                return redirect(url_for("index"))

            plan = db.active_plan(c)
            plan_batch_ids = json.loads(plan["batch_json"]) if plan else []
            plan_id = plan["id"] if plan else None
            off_plan = [b for b in fresh if b not in plan_batch_ids]

            # 逐块落账，清单外的也照记；记录始终保留，不因后续走不通而删除
            for b in fresh:
                db.log_swap(
                    c,
                    b,
                    on_plan=b in plan_batch_ids,
                    plan_id=plan_id,
                    note=note,
                )

            mask_after = db.current_mask(c)
            result = plan_batch(boards, mask_after)

            if off_plan:
                head = f"已登记实际换牌 {fresh}，其中清单外 {off_plan} 已照记。"
            else:
                head = f"已按清单登记实际换牌 {fresh}。"

            if result["ok"]:
                if mask_after == (1 << n) - 1:
                    if plan is not None:
                        db.supersede_plan(c, plan["id"], "全部牌已换完，清单结束")
                    flash(head + " 全部牌已换完，收工。", "ok")
                else:
                    new_id = db.insert_plan(c, result["batch"], mask_after)
                    if plan is not None:
                        db.supersede_plan(
                            c, plan["id"], f"按实况重排，由新清单 #{new_id} 替代"
                        )
                    flash(
                        head + f" 已按实况重排：新清单 #{new_id} 可同时换 "
                        f"{result['size']} 块 → {result['batch']}",
                        "ok",
                    )
            else:
                if plan is not None:
                    db.withdraw_plan(c, plan["id"], result["reason"])
                flash(
                    head + " 重排失败，记录保留、旧清单已撤下，原因：" + result["reason"],
                    "error",
                )
        return redirect(url_for("index"))

    @app.route("/reset", methods=["POST"])
    def reset():
        with conn() as c:
            db.reset_all(c)
        flash("已清空全部配置、清单与换牌记录", "ok")
        return redirect(url_for("index"))

    return app
