"""算法层单测：安全判定、最大可同换批次、任意完工顺序、死局。"""

import pytest

from app.planner import (
    BLUE_HALL,
    RED_HALL,
    PlannerError,
    boards_to_mask,
    can_complete,
    is_batch_feasible,
    is_safe,
    mask_to_boards,
    parse_target,
    plan_batch,
    trace_path,
    unsafe_reason,
    validate_boards,
)

# 两块牌、四面各自独立指向展厅：任意中间局面都安全，最大批次 = 2
INDEPENDENT = [
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},
]

# 只换 1 号会让红箭头在两块牌之间成环；先换 2 号则安全 => 最大批次 = 1
TRAP_2 = [
    {"old": {"red": RED_HALL, "blue": BLUE_HALL},
     "new": {"red": 2, "blue": BLUE_HALL}},          # 1号新面红 -> 2号
    {"old": {"red": 1, "blue": BLUE_HALL},
     "new": {"red": RED_HALL, "blue": BLUE_HALL}},   # 2号旧面红 -> 1号，新面到红厅
]


def test_parse_target_aliases_and_range():
    assert parse_target("R", 3) == RED_HALL
    assert parse_target("蓝展厅", 3) == BLUE_HALL
    assert parse_target(" 2 ", 3) == 2
    with pytest.raises(PlannerError):
        parse_target("4", 3)
    with pytest.raises(PlannerError):
        parse_target("X", 3)
    with pytest.raises(PlannerError):
        parse_target("", 3)


def test_validate_rejects_too_many_boards():
    boards = [INDEPENDENT[0]] * 11
    with pytest.raises(PlannerError):
        validate_boards(boards)


def test_independent_all_masks_safe_and_max_batch_is_two():
    boards = validate_boards(INDEPENDENT)
    for mask in range(4):
        assert is_safe(boards, mask)
    result = plan_batch(boards, 0)
    assert result["ok"]
    assert result["size"] == 2
    assert result["batch"] == [1, 2]
    assert can_complete(boards, 0)


def test_trap_mask_unsafe_due_to_red_cycle():
    boards = validate_boards(TRAP_2)
    assert is_safe(boards, 0)
    assert not is_safe(boards, boards_to_mask([1]))
    path, end = trace_path(boards, boards_to_mask([1]), 1, "red")
    assert end is None and path == [1, 2]
    reason = unsafe_reason(boards, boards_to_mask([1]))
    assert "循环" in reason
    # 先换 2 号的局面安全，且全换完也安全
    assert is_safe(boards, boards_to_mask([2]))
    assert is_safe(boards, 3)


def test_trap_max_batch_is_one_and_only_board_two():
    boards = validate_boards(TRAP_2)
    result = plan_batch(boards, 0)
    assert result["ok"]
    assert result["size"] == 1
    assert result["batch"] == [2]
    # 批 {1} 不可行，批 {2} 可行
    assert not is_batch_feasible(boards, 0, {0})
    assert is_batch_feasible(boards, 0, {1})
    assert can_complete(boards, 0)


def test_any_completion_order_safe_for_feasible_batch():
    """同批任意几块先换完：枚举批集合的全部子集，逐局面验证安全。"""
    boards = validate_boards(INDEPENDENT)
    assert is_batch_feasible(boards, 0, {0, 1})
    for subset_bits in range(1, 4):
        assert is_safe(boards, subset_bits)


def test_three_board_gate_max_batch_two_with_trap_masks():
    # 暴力搜索得到的确定性夹具（蓝箭头全部直入蓝厅，只在红箭头里造结构）：
    # 仅换 2 号(mask=2) 与换 1、2 号(mask=3) 会走入循环，其余局面安全。
    boards = validate_boards(
        [
            {"old": {"red": 2, "blue": BLUE_HALL},
             "new": {"red": RED_HALL, "blue": BLUE_HALL}},
            {"old": {"red": RED_HALL, "blue": BLUE_HALL},
             "new": {"red": 3, "blue": BLUE_HALL}},
            {"old": {"red": 2, "blue": BLUE_HALL},
             "new": {"red": RED_HALL, "blue": BLUE_HALL}},
        ]
    )
    safe_masks = {0, 1, 4, 5, 6, 7}
    for m in range(8):
        assert is_safe(boards, m) == (m in safe_masks)
    assert "循环" in unsafe_reason(boards, 2)

    result = plan_batch(boards, 0)
    assert result["ok"] and result["size"] == 2 and result["batch"] == [1, 3]
    assert is_batch_feasible(boards, 0, {0, 2})
    # 任何包含 2 号又不包含 3 号的批都不可行
    assert not is_batch_feasible(boards, 0, {1})
    assert not is_batch_feasible(boards, 0, {0, 1})
    assert not is_batch_feasible(boards, 0, {0, 1, 2})
    # 首批 [1,3] 换完后，剩余 2 号可单独安全收尾
    tail = plan_batch(boards, boards_to_mask([1, 3]))
    assert tail["ok"] and tail["batch"] == [2]
    assert can_complete(boards, 0)


def test_plan_on_unsafe_mask_reports_reason_and_keeps_records_possible():
    boards = validate_boards(TRAP_2)
    trap_mask = boards_to_mask([1])  # 由清单外误换进入
    result = plan_batch(boards, trap_mask)
    assert not result["ok"]
    assert "走不通" in result["reason"] or "循环" in result["reason"]


def test_full_mask_is_done():
    boards = validate_boards(TRAP_2)
    result = plan_batch(boards, 3)
    assert result["ok"] and result["size"] == 0 and result["batch"] == []


def test_mask_roundtrip():
    assert boards_to_mask([1, 3]) == 5
    assert mask_to_boards(5) == [1, 3]


def test_wrong_hall_termination_is_unsafe():
    # 旧面红箭头直接走到蓝展厅
    boards = validate_boards(
        [{"old": {"red": BLUE_HALL, "blue": BLUE_HALL},
          "new": {"red": RED_HALL, "blue": BLUE_HALL}}]
    )
    assert not is_safe(boards, 0)
    assert "蓝展厅" in unsafe_reason(boards, 0)
