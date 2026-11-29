"""Flask + SQLite 端到端自测：录入、出清单、同批不同完工顺序、偏离清单重排、撤单留痕。"""

import json
import re

import pytest

from app import create_app
from app.db import get_db
from app.planner import BLUE_HALL, RED_HALL


def flashes(rv):
    """提取 flash 提示条文本（避免与页面静态说明文字混淆）。"""
    html = rv.data.decode("utf-8")
    return re.findall(r'<div class="flash (\w+)">(.*?)</div>', html, flags=re.S)

INDEPENDENT = [
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},
]

# 换 1 号 => 红路 1->2->1 成环；先换 2 号才安全
TRAP_2 = [
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": 2, "blue": BLUE_HALL}},
    {"old": {"red": 1, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},
]


@pytest.fixture()
def client(tmp_path):
    app = create_app(db_path=str(tmp_path / "test.db"))
    app.config["TESTING"] = True
    return app.test_client()


def post_config(client, boards):
    data = {"board_count": str(len(boards))}
    for i, b in enumerate(boards, start=1):
        data[f"old_red_{i}"] = str(b["old"]["red"])
        data[f"old_blue_{i}"] = str(b["old"]["blue"])
        data[f"new_red_{i}"] = str(b["new"]["red"])
        data[f"new_blue_{i}"] = str(b["new"]["blue"])
    return client.post("/config", data=data, follow_redirects=True)


def test_index_ok_without_config(client):
    rv = client.get("/")
    assert rv.status_code == 200
    assert "导览牌".encode() in rv.data


def test_invalid_config_is_rejected(client):
    rv = post_config(client, [
        {"old": {"red": "X", "blue": BLUE_HALL},
         "new": {"red": RED_HALL, "blue": BLUE_HALL}}
    ])
    cats = [c for c, _ in flashes(rv)]
    assert "error" in cats and any("录入失败" in t for _, t in flashes(rv))


def test_unsafe_full_face_config_is_rejected(client):
    # 全新局面红箭头走到蓝展厅
    rv = post_config(client, [
        {"old": {"red": RED_HALL, "blue": BLUE_HALL},
         "new": {"red": BLUE_HALL, "blue": BLUE_HALL}}
    ])
    assert any("录入失败" in t for _, t in flashes(rv))


def test_full_happy_path_different_completion_orders(client, tmp_path):
    """同批两块牌，分别按 [1,2] 和 [2,1] 两种完工顺序登记，都应安全收工。"""
    for order in ([1, 2], [2, 1]):
        post_config(client, INDEPENDENT)
        rv = client.post("/plan", follow_redirects=True)
        assert any("可同时换 2 块" in t for _, t in flashes(rv))

        c = get_db(str(tmp_path / "test.db"))
        plan = c.execute("SELECT * FROM plans WHERE status='active'").fetchone()
        c.close()
        assert json.loads(plan["batch_json"]) == [1, 2]

        for board in order:
            rv = client.post(
                "/swap",
                data={"swapped_boards": str(board), "note": f"顺序测试 {order}"},
                follow_redirects=True,
            )
            assert rv.status_code == 200
            # 任何中间局面都不应出现 error 级提示（撤单/走不通）
            assert all(cat != "error" for cat, _ in flashes(rv))

        c = get_db(str(tmp_path / "test.db"))
        logs = c.execute("SELECT board_id FROM swap_log ORDER BY id").fetchall()
        assert [r["board_id"] for r in logs] == order
        assert c.execute("SELECT COUNT(*) AS k FROM plans WHERE status='superseded'").fetchone()["k"] >= 1
        assert c.execute("SELECT * FROM plans WHERE status='active'").fetchone() is None
        c.close()

        client.post("/reset")  # 重开一局再测另一种顺序


def test_off_plan_swap_causes_withdrawal_but_records_remain(client, tmp_path):
    """清单应先换 2 号；实际先换了清单外的 1 号 => 走入红路循环：
    记录保留、旧清单撤下、原因写明，之后重排仍失败。"""
    post_config(client, TRAP_2)
    rv = client.post("/plan", follow_redirects=True)
    assert b"[2]" in rv.data  # 最大批次只有 2 号

    rv = client.post(
        "/swap",
        data={"swapped_boards": "1", "note": "施工队误先换1号"},
        follow_redirects=True,
    )
    texts = [t for _, t in flashes(rv)]
    assert any("清单外" in t for t in texts)
    assert any("撤下" in t and "循环" in t for t in texts)

    db_path = str(tmp_path / "test.db")
    c = get_db(db_path)
    # 流水保留，且标记为清单外
    log = c.execute("SELECT * FROM swap_log").fetchone()
    assert log["board_id"] == 1 and log["on_plan"] == 0 and "误先换" in log["note"]
    plan = c.execute("SELECT * FROM plans ORDER BY id LIMIT 1").fetchone()
    assert plan["status"] == "withdrawn" and "循环" in plan["reason"]
    c.close()

    # 再次请求重排：局面仍不安全，依旧无法出清单
    rv = client.post("/plan", follow_redirects=True)
    assert any("无法给出" in t for _, t in flashes(rv))
    # 记录一条没少
    c = get_db(db_path)
    assert c.execute("SELECT COUNT(*) AS k FROM swap_log").fetchone()["k"] == 1
    c.close()


def test_valid_deviation_triggers_replan_with_new_plan(client, tmp_path):
    """独立牌场景：清单是 [1,2]，实际只先换 1 号，
    验证按实况重排能持续给出新清单直至收工。"""
    post_config(client, INDEPENDENT)
    client.post("/plan", follow_redirects=True)

    # 只登记 1 号（未按整批完工），系统应重排出只剩 2 号的新清单
    rv = client.post("/swap", data={"swapped_boards": "1"}, follow_redirects=True)
    texts = [t for _, t in flashes(rv)]
    assert any("重排" in t and "[2]" in t for t in texts)
    assert all(cat != "error" for cat, _ in flashes(rv))

    db_path = str(tmp_path / "test.db")
    c = get_db(db_path)
    old_plan = c.execute("SELECT * FROM plans ORDER BY id LIMIT 1").fetchone()
    assert old_plan["status"] == "superseded"
    active = c.execute("SELECT * FROM plans WHERE status='active'").fetchone()
    assert json.loads(active["batch_json"]) == [2]
    c.close()

    # 登记最后一块，全部换完
    rv = client.post("/swap", data={"swapped_boards": "2"}, follow_redirects=True)
    assert any("收工" in t for _, t in flashes(rv))
    c = get_db(db_path)
    assert c.execute("SELECT * FROM plans WHERE status='active'").fetchone() is None
    assert c.execute("SELECT COUNT(*) AS k FROM swap_log").fetchone()["k"] == 2
    c.close()


def test_swap_idempotent_already_swapped_not_flipped_back(client):
    post_config(client, INDEPENDENT)
    client.post("/plan", follow_redirects=True)
    client.post("/swap", data={"swapped_boards": "1"}, follow_redirects=True)
    rv = client.post("/swap", data={"swapped_boards": "1"}, follow_redirects=True)
    assert any("已登记过" in t for _, t in flashes(rv))
