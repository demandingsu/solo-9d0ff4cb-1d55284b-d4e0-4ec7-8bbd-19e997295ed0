"""导览牌换面规划核心算法（纯函数，不依赖 Flask / SQLite）。

问题建模
========
n 块牌（1 <= n <= 10），每块牌有旧、新两个面，每个面有红、蓝两支箭头，
箭头指向另一块牌（用 1..n 的编号表示）或展厅（RED_HALL / BLUE_HALL）。
换牌 = 整块翻转，红、蓝两支箭头随整块一起切换，不存在只换一支颜色的情况。

一个“局面”用已换牌集合的位掩码 ``mask`` 表示。局面安全的充要条件：
从**任意一块**牌出发，沿红色箭头逐块跟随（落在已换牌上就看它的新面，
落在未换牌上就看它的旧面），最终必须走到红展厅；蓝色同理必须走到蓝展厅。
走成环、走不到任何展厅、或红路走到蓝展厅（反之亦然）都判为不安全。

一批 P 可以同时换，当且仅当把 P 里的牌以**任意顺序**逐块换完的过程中，
每个中间局面（含换完后的局面）全部安全；且换完之后剩余的牌仍能继续换完。
实现上前者用“批集合的每个子集与当前掩码的并集都安全”判定，后者用
``can_complete`` 在安全局面图上 BFS 显式校验（不依赖格连通的隐式论证）。
"""

from __future__ import annotations

from itertools import combinations

RED_HALL = "R"
BLUE_HALL = "B"
HALLS = (RED_HALL, BLUE_HALL)
MAX_BOARDS = 10

# 表单里允许的展厅写法（含中文）
HALL_ALIASES = {
    "R": RED_HALL,
    "B": BLUE_HALL,
    "红": RED_HALL,
    "蓝": BLUE_HALL,
    "红厅": RED_HALL,
    "蓝厅": BLUE_HALL,
    "红展厅": RED_HALL,
    "蓝展厅": BLUE_HALL,
    "RED": RED_HALL,
    "BLUE": BLUE_HALL,
}


class PlannerError(ValueError):
    """录入数据非法或局面走不通时抛出，message 可直接展示给用户。"""


def parse_target(raw, n):
    """把表单中的一个箭头目标解析成内部表示（整数牌号或展厅常量）。"""
    if raw is None:
        raise PlannerError("箭头目标不能为空")
    text = str(raw).strip()
    if not text:
        raise PlannerError("箭头目标不能为空")
    alias = HALL_ALIASES.get(text.upper()) if text.isascii() else HALL_ALIASES.get(text)
    if alias is not None:
        return alias
    try:
        idx = int(text)
    except ValueError:
        raise PlannerError(f"无法识别的箭头目标：{text!r}（请填牌号 1..{n} 或展厅 R/B）")
    if not 1 <= idx <= n:
        raise PlannerError(f"牌号 {idx} 超出范围（应为 1..{n}）")
    return idx


def validate_boards(boards):
    """校验录入的牌面配置，返回“标准化后”的列表；非法则抛 PlannerError。"""
    if not isinstance(boards, list) or not boards:
        raise PlannerError("至少需要录入 1 块牌")
    if len(boards) > MAX_BOARDS:
        raise PlannerError(f"最多只能录入 {MAX_BOARDS} 块牌（当前 {len(boards)} 块）")
    n = len(boards)
    clean = []
    for i, b in enumerate(boards, start=1):
        if not isinstance(b, dict):
            raise PlannerError(f"第 {i} 块牌的数据格式不正确")
        try:
            clean.append(
                {
                    "old": {
                        "red": parse_target(b.get("old", {}).get("red"), n),
                        "blue": parse_target(b.get("old", {}).get("blue"), n),
                    },
                    "new": {
                        "red": parse_target(b.get("new", {}).get("red"), n),
                        "blue": parse_target(b.get("new", {}).get("blue"), n),
                    },
                }
            )
        except PlannerError as exc:
            raise PlannerError(f"第 {i} 块牌：{exc}") from None
    return clean


def _step(boards, mask, board, color):
    """局面 mask 下，从 board 沿 color 箭头走一步到达的目标。"""
    face = "new" if (mask >> (board - 1)) & 1 else "old"
    return boards[board - 1][face][color]


def trace_path(boards, mask, start, color):
    """沿同色箭头追踪一条路径，返回 (途经牌号列表, 终点)。

    终点为 RED_HALL / BLUE_HALL 表示走到展厅；走到环时终点为 None。
    """
    n = len(boards)
    seen = [False] * n
    path = []
    cur = start
    while isinstance(cur, int):
        if seen[cur - 1]:
            return path, None  # 成环，永远走不进展厅
        seen[cur - 1] = True
        path.append(cur)
        cur = _step(boards, mask, cur, color)
    return path, cur


def is_safe(boards, mask):
    """判断局面 mask 是否安全：两色从任一块牌出发都能走到对应展厅。"""
    for start in range(1, len(boards) + 1):
        for color, want_hall in (("red", RED_HALL), ("blue", BLUE_HALL)):
            _, end = trace_path(boards, mask, start, color)
            if end != want_hall:
                return False
    return True


def unsafe_reason(boards, mask):
    """给出局面不安全的具体原因（用于撤单说明和页面展示）。"""
    for start in range(1, len(boards) + 1):
        for color, want_hall in (("red", RED_HALL), ("blue", BLUE_HALL)):
            path, end = trace_path(boards, mask, start, color)
            if end is None:
                loop = "→".join(f"{p}号" for p in path + [path[0]]) if path else "-"
                return f"{start}号牌沿{('红' if color == 'red' else '蓝')}色箭头走入循环（{loop}），到不了展厅"
            if end != want_hall:
                return (
                    f"{start}号牌沿{('红' if color == 'red' else '蓝')}色箭头"
                    f"走到了{('蓝' if end == BLUE_HALL else '红')}展厅，应到"
                    f"{('红' if color == 'red' else '蓝')}展厅"
                )
    return ""


def _remaining_indices(mask, n):
    return [i for i in range(n) if not ((mask >> i) & 1)]


def can_complete(boards, mask):
    """从局面 mask 出发，剩余的牌是否存在一种安全顺序全部换完。"""
    n = len(boards)
    if not is_safe(boards, mask):
        return False
    full = (1 << n) - 1
    reachable = {mask}
    frontier = [mask]
    while frontier:
        m = frontier.pop()
        if m == full:
            return True
        for i in _remaining_indices(m, n):
            nxt = m | (1 << i)
            if nxt not in reachable and is_safe(boards, nxt):
                reachable.add(nxt)
                frontier.append(nxt)
    return False


def is_batch_feasible(boards, mask, batch):
    """判断在局面 mask 下，批集合 batch（0 基下标集合）能否以任意顺序同时换。

    充要条件：批内任意子集与 mask 的并集局面全部安全。
    """
    members = sorted(batch)
    for r in range(1, len(members) + 1):
        for sub in combinations(members, r):
            m = mask
            for i in sub:
                m |= 1 << i
            if not is_safe(boards, m):
                return False
    return True


def plan_batch(boards, mask):
    """重排：给出当前局面下能同时换的最多牌批次。

    返回 dict::

        {
          "ok": True/False,
          "reason": 不可行时的说明,
          "batch": [1 基牌号...],      # 可行时
          "size": 批大小,
          "remaining": 批后剩余牌号,
        }
    """
    n = len(boards)
    full = (1 << n) - 1
    if mask == full:
        return {"ok": True, "reason": "", "batch": [], "size": 0, "remaining": []}
    if not is_safe(boards, mask):
        return {
            "ok": False,
            "reason": "当前局面本身已走不通：" + unsafe_reason(boards, mask),
            "batch": None,
            "size": 0,
            "remaining": [i + 1 for i in _remaining_indices(mask, n)],
        }

    remaining = _remaining_indices(mask, n)
    # 从大到小枚举；同大小按牌号升序，保证结果确定
    for size in range(len(remaining), 0, -1):
        for combo in combinations(remaining, size):
            # 条件一：批内任意子集先完工的所有中间局面都安全（任意完工顺序）
            if not is_batch_feasible(boards, mask, combo):
                continue
            # 条件二（防御性显式校验）：批换完后剩余牌仍能安全换完
            end_mask = mask
            for i in combo:
                end_mask |= 1 << i
            if not can_complete(boards, end_mask):
                continue
            batch = sorted(i + 1 for i in combo)
            return {
                "ok": True,
                "reason": "",
                "batch": batch,
                "size": size,
                "remaining": [i + 1 for i in remaining if (i + 1) not in batch],
            }
    return {
        "ok": False,
        "reason": "当前局面安全，但剩余牌中没有任何一块可以单独安全翻面，后续无法换完",
        "batch": None,
        "size": 0,
        "remaining": [i + 1 for i in remaining],
    }


def batch_step_preview(boards, mask, batch):
    """按牌号升序逐块预览换批过程，供页面展示“任意顺序都安全”的核验依据。"""
    steps = []
    m = mask
    for board in sorted(batch):
        m |= 1 << (board - 1)
        steps.append(
            {
                "board": board,
                "mask": m,
                "safe": is_safe(boards, m),
                "reason": "" if is_safe(boards, m) else unsafe_reason(boards, m),
            }
        )
    return steps


def mask_to_boards(mask):
    """位掩码 -> 已换牌号列表（1 基）。"""
    return [i + 1 for i in range(MAX_BOARDS) if (mask >> i) & 1]


def boards_to_mask(ids):
    """已换牌号列表（1 基） -> 位掩码。"""
    mask = 0
    for b in ids:
        mask |= 1 << (b - 1)
    return mask
