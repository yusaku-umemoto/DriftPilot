"""単純比較の比べ方(ADR-0166 決定7。REQ-228 §4.2)。標準ライブラリだけを使う(新しい依存は足さない)。

- standard: difflib.SequenceMatcher(autojunk=False)。今までの単純比較と同じ。ただし 2 乗以上の時間になる入力
  (同じ行が多く重さの見積もりが STANDARD_MAX_COST を超える、または変わった行の数の見積もりが STANDARD_BUSY_CHANGES
  以上)だけ、目印で区間に分けてから比べる(_heavy_ops)
- minimal: 前と後ろの共通の行を除き、残りに Myers の方法(変更の数がいちばん少ない差分)を当てる。
  変更の数(削除と追加の行数の合計)が MINIMAL_MAX_EDITS を超えたらやめて standard で求め直す(使った比べ方は "standard")
- patience: 前と後ろの共通の行を除き、両側にちょうど 1 回ずつある行を目印にして、目印の組の最長の増える並びを求める。
  目印の間を同じ方法でくり返し比べる。目印の無い区間は standard で比べる

返す一覧は difflib の get_opcodes と同じ形((tag, i1, i2, j1, j2) の並び。tag は equal・delete・insert・replace)。
"""

import difflib
from bisect import bisect_left
from collections import Counter
from collections.abc import Hashable, Sequence

from driftpilot.raw_keys import Algorithm

MINIMAL_MAX_EDITS = 1_000
# standard で SequenceMatcher をそのまま使う重さの上限(_weigh の 1 つ目。変更が多くても 2 秒ほどの量)。超えたら _heavy_ops で求める
STANDARD_MAX_COST = 4_000_000
# standard で「変更の多い入力」とみなす、変わった行の数の見積もり(_weigh の 2 つ目)の下限。これ以上なら重さが上限以下でも
# _heavy_ops で目印の区間に分けてから比べる。SequenceMatcher は同じ行の塊を 1 つ見つけるたびに残りの範囲を探し直すので、
# 変わった所が多い(特に等間隔に並ぶ)と 2 乗以上の時間になる。50 は決定者が決めた値(2026-12-16)。変わった行が 50 未満の
# 比較は今までと同じ結果のまま残し、50 以上を区間に分ける。測った CPU 時間(前 → 後): 架空の Si-R 風 30,000 行で 10 行に
# 1 行を書き換えた組 8.6 秒 → 0.12 秒、FortiGate 6,360 行の 2 台の組 0.83 秒 → 0.01 秒、Junos 3,823 行の 2 台の組
# 0.98 秒 → 0.17 秒。50 未満で残る最悪は、重さが上限の少し下の 9,000 行ほどで変わった行 48 のとき 2.4 秒ほど
STANDARD_BUSY_CHANGES = 50

Opcode = tuple[str, int, int, int, int]
# 行ごとの操作: ("=", i, j)・("-", i, -1)・("+", -1, j)
_LineOp = tuple[str, int, int]


def opcodes(a: Sequence[Hashable], b: Sequence[Hashable], algorithm: Algorithm) -> tuple[list[Opcode], Algorithm]:
    """difflib の get_opcodes と同じ形の一覧と、実際に使った比べ方を返す。"""
    if algorithm == "minimal":
        ops = _minimal(a, b)
        if ops is None:
            # 戻りは今までと同じ結果にする(変わった行の数では分けない。REQ-228 の minimal は変えない)
            return _standard(a, b, split_busy=False), "standard"
        return _group(ops), "minimal"
    if algorithm == "patience":
        return _group(_patience(a, b)), "patience"
    return _standard(a, b), "standard"


def _standard(a: Sequence[Hashable], b: Sequence[Hashable], *, split_busy: bool = True) -> list[Opcode]:
    """standard の比べ方。重さ(_weigh)が STANDARD_MAX_COST 以下で、変わった行の数の見積もりが
    STANDARD_BUSY_CHANGES 未満なら、今までと同じ SequenceMatcher の結果。

    同じ行が何千回も出る入力(重さが上限を超える)と、変わった行が多い入力(見積もりが下限以上)では SequenceMatcher が
    2 乗以上の時間になるため、_heavy_ops で求める(前と後ろの共通の行を除き、両側に 1 回ずつある行を目印に区間へ分け、
    軽い区間は SequenceMatcher、目印の無い重い区間は Myers の方法)。差分を当てると変更後になることは変わらない。
    split_busy=False は変わった行の数を見ない(REQ-228 の minimal の戻りと patience の目印の無い区間。今までと同じ結果)。
    """
    cost, changed = _weigh(a, b)
    busy = split_busy and changed >= STANDARD_BUSY_CHANGES
    if cost <= STANDARD_MAX_COST and not busy:
        return _difflib_opcodes(a, b)
    return _group(_heavy_ops(a, b, split_busy=busy))


def _difflib_opcodes(a: Sequence[Hashable], b: Sequence[Hashable]) -> list[Opcode]:
    return list(difflib.SequenceMatcher(None, a, b, autojunk=False).get_opcodes())


def _weigh(a: Sequence[Hashable], b: Sequence[Hashable]) -> tuple[int, int]:
    """(SequenceMatcher の重さの見積もり, 変わった行の数の見積もり)を返す。

    重さは、a の各行について同じ行が b に何回あるかの合計。変わった行の数は、行の多重集合の差(a にだけ多い行の数と
    b にだけ多い行の数の和)。どの差分でも削除と追加の行の合計はこの数以上になる(Myers の編集の数の下限)。
    """
    count_a = Counter(a)
    count_b = Counter(b)
    cost = sum(n * count_b[x] for x, n in count_a.items())
    changed = sum(abs(n - count_b[x]) for x, n in count_a.items())
    changed += sum(n for x, n in count_b.items() if x not in count_a)
    return cost, changed


def _difflib_ops(a: Sequence[Hashable], b: Sequence[Hashable], a0: int, a1: int, b0: int, b1: int) -> list[_LineOp]:
    """a[a0:a1] と b[b0:b1] を SequenceMatcher で比べ、行ごとの操作(元の番号)にする。"""
    ops: list[_LineOp] = []
    for tag, i1, i2, j1, j2 in _difflib_opcodes(a[a0:a1], b[b0:b1]):
        if tag == "equal":
            ops += [("=", a0 + i1 + k, b0 + j1 + k) for k in range(i2 - i1)]
            continue
        ops += [("-", a0 + i, -1) for i in range(i1, i2)]
        ops += [("+", -1, b0 + j) for j in range(j1, j2)]
    return ops


def _heavy_ops(a: Sequence[Hashable], b: Sequence[Hashable], *, split_busy: bool) -> list[_LineOp]:
    """重い入力の standard の行ごとの操作。くり返しは手元の積み上げで行う(深い呼び出しにしない)。

    区間ごとに _standard と同じ判定をする: 重さが上限以下で(split_busy なら)変わった行の数の見積もりも下限未満の区間は
    SequenceMatcher、そうでなければさらに目印で分ける。
    """
    ops: list[_LineOp] = []
    stack: list[tuple[str, int, int, int, int]] = [("range", 0, len(a), 0, len(b))]
    while stack:
        task, p, q, r, s = stack.pop()
        if task == "equal":
            ops.append(("=", p, q))
            continue
        head, a0, a1, b0, b1 = _trim(a, b, p, q, r, s)
        tail = q - a1
        tasks: list[tuple[str, int, int, int, int]] = [("equal", p + k, r + k, 0, 0) for k in range(head)]
        middle: list[_LineOp] | None = None
        chain: list[tuple[int, int]] = []
        cost, changed = (0, 0) if a0 == a1 or b0 == b1 else _weigh(a[a0:a1], b[b0:b1])
        if cost <= STANDARD_MAX_COST and not (split_busy and changed >= STANDARD_BUSY_CHANGES):
            middle = _difflib_ops(a, b, a0, a1, b0, b1)
        else:
            chain = _anchors(a, b, a0, a1, b0, b1)
            if not chain:
                # 変わった行の数の見積もりが上限を超える区間は、Myers でも必ず上限を超えるので試さない(結果は同じで速い)
                found = None if changed > MINIMAL_MAX_EDITS else _myers(a[a0:a1], b[b0:b1], MINIMAL_MAX_EDITS)
                if found is None:
                    # 変更が多く目印も無い区間は、時間がかかっても今までどおり SequenceMatcher で求める
                    middle = _difflib_ops(a, b, a0, a1, b0, b1)
                else:
                    middle = [(op, a0 + i if i >= 0 else -1, b0 + j if j >= 0 else -1) for op, i, j in found]
        if middle is not None:
            ops += [("=", p + k, r + k) for k in range(head)]
            ops += middle
            ops += [("=", a1 + k, b1 + k) for k in range(tail)]
            continue
        prev_i, prev_j = a0, b0
        for i, j in chain:
            tasks.append(("range", prev_i, i, prev_j, j))
            tasks.append(("equal", i, j, 0, 0))
            prev_i, prev_j = i + 1, j + 1
        tasks.append(("range", prev_i, a1, prev_j, b1))
        tasks += [("equal", a1 + k, b1 + k, 0, 0) for k in range(tail)]
        stack.extend(reversed(tasks))
    return ops


def _standard_ops(a: Sequence[Hashable], b: Sequence[Hashable], a0: int, a1: int, b0: int, b1: int) -> list[_LineOp]:
    """a[a0:a1] と b[b0:b1] を standard で比べ、行ごとの操作(元の番号)にする。"""
    ops: list[_LineOp] = []
    for tag, i1, i2, j1, j2 in _standard(a[a0:a1], b[b0:b1], split_busy=False):
        if tag == "equal":
            ops += [("=", a0 + i1 + k, b0 + j1 + k) for k in range(i2 - i1)]
            continue
        ops += [("-", a0 + i, -1) for i in range(i1, i2)]
        ops += [("+", -1, b0 + j) for j in range(j1, j2)]
    return ops


def _group(ops: Sequence[_LineOp]) -> list[Opcode]:
    """行ごとの操作を get_opcodes の形にまとめる。続いた同じ行は equal、equal にはさまれた削除と追加は 1 つの replace
    (片側だけなら delete か insert)。
    """
    result: list[Opcode] = []
    i = j = 0
    k = 0
    total = len(ops)
    while k < total:
        if ops[k][0] == "=":
            start_i, start_j = i, j
            while k < total and ops[k][0] == "=":
                i += 1
                j += 1
                k += 1
            result.append(("equal", start_i, i, start_j, j))
            continue
        start_i, start_j = i, j
        while k < total and ops[k][0] != "=":
            if ops[k][0] == "-":
                i += 1
            else:
                j += 1
            k += 1
        if i > start_i and j > start_j:
            tag = "replace"
        elif i > start_i:
            tag = "delete"
        else:
            tag = "insert"
        result.append((tag, start_i, i, start_j, j))
    return result


def _trim(a: Sequence[Hashable], b: Sequence[Hashable], a0: int, a1: int, b0: int, b1: int) -> tuple[int, int, int, int, int]:
    """前と後ろの共通の行を数える。(前の共通の数, 新しい a0, a1, b0, b1)を返す(後ろの共通の数は a1 の差で分かる)。"""
    head = 0
    while a0 + head < a1 and b0 + head < b1 and a[a0 + head] == b[b0 + head]:
        head += 1
    a0, b0 = a0 + head, b0 + head
    while a1 > a0 and b1 > b0 and a[a1 - 1] == b[b1 - 1]:
        a1 -= 1
        b1 -= 1
    return head, a0, a1, b0, b1


# --- minimal(Myers の方法) ---


def _minimal(a: Sequence[Hashable], b: Sequence[Hashable]) -> list[_LineOp] | None:
    """変更の数がいちばん少ない行ごとの操作。変更の数が MINIMAL_MAX_EDITS を超えたら None。"""
    limit = MINIMAL_MAX_EDITS  # テストで差し替えられるよう、呼ぶたびに読む
    n, m = len(a), len(b)
    head, a0, a1, b0, b1 = _trim(a, b, 0, n, 0, m)
    middle = _myers(a[a0:a1], b[b0:b1], limit)
    if middle is None:
        return None
    ops: list[_LineOp] = [("=", k, k) for k in range(head)]
    for op, i, j in middle:
        ops.append((op, a0 + i if i >= 0 else -1, b0 + j if j >= 0 else -1))
    ops += [("=", a1 + k, b1 + k) for k in range(n - a1)]
    return ops


def _myers(a: Sequence[Hashable], b: Sequence[Hashable], limit: int) -> list[_LineOp] | None:
    """Myers の O(ND) の方法。編集の数 D が limit を超えたら None。d ごとに V の写しを持ち、後ろからたどる。"""
    n, m = len(a), len(b)
    if n == 0 and m == 0:
        return []
    most = min(n + m, limit)
    offset = most + 1
    v = [0] * (2 * most + 3)
    trace: list[list[int]] = []
    found = -1
    for d in range(most + 1):
        trace.append(v[:])
        for k in range(-d, d + 1, 2):
            if k == -d or (k != d and v[offset + k - 1] < v[offset + k + 1]):
                x = v[offset + k + 1]
            else:
                x = v[offset + k - 1] + 1
            y = x - k
            while x < n and y < m and a[x] == b[y]:
                x += 1
                y += 1
            v[offset + k] = x
            if x >= n and y >= m:
                found = d
                break
        if found >= 0:
            break
    if found < 0:
        return None
    ops: list[_LineOp] = []
    x, y = n, m
    for d in range(found, 0, -1):
        prev = trace[d]
        k = x - y
        if k == -d or (k != d and prev[offset + k - 1] < prev[offset + k + 1]):
            prev_k = k + 1
        else:
            prev_k = k - 1
        prev_x = prev[offset + prev_k]
        prev_y = prev_x - prev_k
        while x > prev_x and y > prev_y:
            x -= 1
            y -= 1
            ops.append(("=", x, y))
        if prev_k == k + 1:
            ops.append(("+", -1, prev_y))
        else:
            ops.append(("-", prev_x, -1))
        x, y = prev_x, prev_y
    while x > 0 and y > 0:
        x -= 1
        y -= 1
        ops.append(("=", x, y))
    ops.reverse()
    return ops


# --- patience ---


def _anchors(a: Sequence[Hashable], b: Sequence[Hashable], a0: int, a1: int, b0: int, b1: int) -> list[tuple[int, int]]:
    """両側の区間にちょうど 1 回ずつある行の組のうち、最長の増える並び(patience sorting と二分探索)。"""
    count_a = Counter(a[a0:a1])
    count_b = Counter(b[b0:b1])
    where_b = {b[j]: j for j in range(b0, b1) if count_b[b[j]] == 1}
    pairs = [(i, where_b[a[i]]) for i in range(a0, a1) if count_a[a[i]] == 1 and a[i] in where_b]
    if not pairs:
        return []
    tops: list[int] = []  # 山ごとのいちばん上の j
    top_index: list[int] = []  # 山ごとのいちばん上の組の番号(pairs の位置)
    back: list[int] = [-1] * len(pairs)
    for index, (_i, j) in enumerate(pairs):
        pile = bisect_left(tops, j)
        if pile > 0:
            back[index] = top_index[pile - 1]
        if pile == len(tops):
            tops.append(j)
            top_index.append(index)
        else:
            tops[pile] = j
            top_index[pile] = index
    chain: list[tuple[int, int]] = []
    index = top_index[-1]
    while index >= 0:
        chain.append(pairs[index])
        index = back[index]
    chain.reverse()
    return chain


def _patience(a: Sequence[Hashable], b: Sequence[Hashable]) -> list[_LineOp]:
    """patience の行ごとの操作。くり返しは手元の積み上げで行う(深い呼び出しにしない)。"""
    ops: list[_LineOp] = []
    # 積み上げの 1 つ: ("range", a0, a1, b0, b1)・("standard", a0, a1, b0, b1)・("equal", i, j, 0, 0)。逆の順に積む
    stack: list[tuple[str, int, int, int, int]] = [("range", 0, len(a), 0, len(b))]
    while stack:
        task, p, q, r, s = stack.pop()
        if task == "equal":
            ops.append(("=", p, q))
            continue
        if task == "standard":
            ops += _standard_ops(a, b, p, q, r, s)
            continue
        head, a0, a1, b0, b1 = _trim(a, b, p, q, r, s)
        tail = q - a1  # 後ろの共通の行の数
        tasks: list[tuple[str, int, int, int, int]] = [("equal", p + k, r + k, 0, 0) for k in range(head)]
        chain = _anchors(a, b, a0, a1, b0, b1) if a0 < a1 and b0 < b1 else []
        if not chain:
            # 目印の無い区間(片側が空の区間も)は standard で比べる
            tasks.append(("standard", a0, a1, b0, b1))
        else:
            prev_i, prev_j = a0, b0
            for i, j in chain:
                tasks.append(("range", prev_i, i, prev_j, j))
                tasks.append(("equal", i, j, 0, 0))
                prev_i, prev_j = i + 1, j + 1
            tasks.append(("range", prev_i, a1, prev_j, b1))
        tasks += [("equal", a1 + k, b1 + k, 0, 0) for k in range(tail)]
        stack.extend(reversed(tasks))
    return ops
