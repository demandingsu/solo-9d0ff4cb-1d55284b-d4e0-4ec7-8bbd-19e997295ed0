"""SQLite 持久化：牌面配置、换牌批次清单、实际换牌记录、撤单记录。"""

from __future__ import annotations

import json
import sqlite3
from datetime import datetime, timezone

from .planner import boards_to_mask, mask_to_boards

SCHEMA = """
CREATE TABLE IF NOT EXISTS config (
    id INTEGER PRIMARY KEY CHECK (id = 1),
    boards_json TEXT NOT NULL,
    n INTEGER NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS plans (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    batch_json TEXT NOT NULL,          -- 计划同时换的牌号（1 基）
    base_mask INTEGER NOT NULL,        -- 出计划时已换牌掩码
    status TEXT NOT NULL,              -- active / superseded / withdrawn
    reason TEXT NOT NULL DEFAULT '',   -- 撤单/替代原因
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS swap_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    board_id INTEGER NOT NULL,
    on_plan INTEGER NOT NULL,          -- 1=在当时清单内，0=清单外
    plan_id INTEGER,
    note TEXT NOT NULL DEFAULT '',
    swapped_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    kind TEXT NOT NULL,                -- config_set / plan_made / plan_withdrawn / plan_superseded
    detail TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def _now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def get_db(path):
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def init_db(path):
    conn = get_db(path)
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()


def save_config(conn, boards):
    conn.execute(
        "INSERT INTO config (id, boards_json, n, created_at) VALUES (1, ?, ?, ?) "
        "ON CONFLICT(id) DO UPDATE SET boards_json=excluded.boards_json, "
        "n=excluded.n, created_at=excluded.created_at",
        (json.dumps(boards, ensure_ascii=False), len(boards), _now()),
    )
    conn.execute(
        "INSERT INTO events (kind, detail, created_at) VALUES (?, ?, ?)",
        ("config_set", f"录入/更新 {len(boards)} 块牌的两面箭头", _now()),
    )
    conn.commit()


def load_config(conn):
    row = conn.execute("SELECT boards_json, n FROM config WHERE id = 1").fetchone()
    if row is None:
        return None, 0
    return json.loads(row["boards_json"]), row["n"]


def current_mask(conn):
    """根据实际换牌记录汇总当前已换牌掩码（已换的牌不翻回，重复登记保持幂等）。"""
    rows = conn.execute("SELECT DISTINCT board_id FROM swap_log").fetchall()
    return boards_to_mask(r["board_id"] for r in rows)


def active_plan(conn):
    return conn.execute(
        "SELECT * FROM plans WHERE status = 'active' ORDER BY id DESC LIMIT 1"
    ).fetchone()


def insert_plan(conn, batch, base_mask):
    cur = conn.execute(
        "INSERT INTO plans (batch_json, base_mask, status, reason, created_at) "
        "VALUES (?, ?, 'active', '', ?)",
        (json.dumps(batch), base_mask, _now()),
    )
    plan_id = cur.lastrowid
    conn.execute(
        "INSERT INTO events (kind, detail, created_at) VALUES (?, ?, ?)",
        ("plan_made", f"批次清单 #{plan_id}：{batch}", _now()),
    )
    conn.commit()
    return plan_id


def _close_plan(conn, plan_id, status, reason):
    conn.execute(
        "UPDATE plans SET status = ?, reason = ? WHERE id = ?",
        (status, reason, plan_id),
    )
    conn.execute(
        "INSERT INTO events (kind, detail, created_at) VALUES (?, ?, ?)",
        (
            "plan_withdrawn" if status == "withdrawn" else "plan_superseded",
            f"清单 #{plan_id}：{reason}",
            _now(),
        ),
    )


def withdraw_plan(conn, plan_id, reason):
    _close_plan(conn, plan_id, "withdrawn", reason)
    conn.commit()


def supersede_plan(conn, plan_id, reason):
    _close_plan(conn, plan_id, "superseded", reason)
    conn.commit()


def log_swap(conn, board_id, on_plan, plan_id, note):
    conn.execute(
        "INSERT INTO swap_log (board_id, on_plan, plan_id, note, swapped_at) "
        "VALUES (?, ?, ?, ?, ?)",
        (board_id, 1 if on_plan else 0, plan_id, note, _now()),
    )
    conn.commit()


def list_swap_log(conn):
    return conn.execute(
        "SELECT * FROM swap_log ORDER BY id"
    ).fetchall()


def list_plans(conn):
    return conn.execute("SELECT * FROM plans ORDER BY id DESC").fetchall()


def list_events(conn):
    return conn.execute("SELECT * FROM events ORDER BY id DESC LIMIT 50").fetchall()


def reset_all(conn):
    """清空业务数据（保留表结构），便于演示与测试重开一局。"""
    for table in ("swap_log", "plans", "events", "config"):
        conn.execute(f"DELETE FROM {table}")
    conn.commit()


def render_status(conn):
    """汇总页面所需的持久化状态。"""
    mask = current_mask(conn)
    plan = active_plan(conn)
    return {
        "mask": mask,
        "swapped": mask_to_boards(mask),
        "plan": dict(plan) if plan else None,
        "plan_batch": json.loads(plan["batch_json"]) if plan else [],
        "logs": [dict(r) for r in list_swap_log(conn)],
        "plans": [dict(r) for r in list_plans(conn)],
        "events": [dict(r) for r in list_events(conn)],
    }
