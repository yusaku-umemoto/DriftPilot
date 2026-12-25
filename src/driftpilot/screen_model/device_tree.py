"""比較の窓の左の一覧を「機器 → コマンド」の 2 段にする材料(ADR-0295 決定4。REQ-445)。

複数の機器のログ(MultiView.devices が真)のときだけ使う。1 台以下のログの一覧は今のまま(この部品を通さない)。
決めるのはここ(Python)で、画面(JavaScript)は渡された見出しと行を描くだけ。

- device_groups: 機器の見出しの並び(名前・片側だけの印・差分の件数の合計・行の番号の並び)
- row_names: 行ごとの読み上げの名前と、手で組にして前と後の機器が違う組に添える文
- send_state: 見出しの「AI に送る」のチェックの状態(on・some・off・null)

行の番号は一覧の行の番号のまま(MultiView.entries の位置)。見出しは番号に数えない(ADR-0295。REQ-445 §2-7)。
"""

from collections.abc import Collection, Sequence
from dataclasses import dataclass

from driftpilot.messages import (
    NO_COUNT,
    cli_render_device_command,
    cli_render_device_pair,
    device_after_note,
    device_only_label,
)
from driftpilot.screen_model.model import MultiEntry, MultiView

BEFORE = "before"
AFTER = "after"


@dataclass(frozen=True)
class DeviceGroup:
    """機器の見出し 1 つ。device は機器の名前(名前が無い機器は None)、label は表示する名前、side は片側にしか無い機器の側
    ("before"・"after"。両側にあるときは None)、side_text はその印の文、diffs は差分の件数の合計(数のある行が無ければ「—」)、
    rows は見出しの下に並べる行の番号(一覧の行の番号。今の一覧の順)。
    """

    device: str | None
    label: str
    side: str | None
    side_text: str | None
    diffs: str
    rows: tuple[int, ...]


def _order_key(entry: MultiEntry) -> tuple[int, int]:
    """機器を並べる順の鍵。変更前の区間(組は変更前の番号)が先、変更後だけの区間は後ろ。それぞれ番号の順。"""
    return (1 if entry.side == AFTER else 0, entry.number)


def _seen_sides(view: MultiView) -> dict[str | None, set[str]]:
    """機器ごとに、ログのどちらの側に出てくるか(一覧の行と、外した組・区間の両方で数える)。

    組は前と後の両側(前と後の機器が違う組は、変更前の機器の変更前と、変更後の機器の変更後)。相手なし・エラーの出力・1 回だけの行はその側。
    """
    seen: dict[str | None, set[str]] = {}
    for entry in view.entries:
        if not entry.has_device:
            continue
        if entry.side == "both":
            seen.setdefault(entry.device, set()).update((BEFORE, AFTER))
        elif entry.side == "split":
            seen.setdefault(entry.device, set()).add(BEFORE)
            seen.setdefault(entry.device_after, set()).add(AFTER)
        else:
            seen.setdefault(entry.device, set()).add(entry.side)
    for device, side in view.hidden_sides:
        seen.setdefault(device, set()).add(side)
    return seen


def _total(entries: Sequence[MultiEntry], rows: Sequence[int]) -> str:
    """差分の件数の合計。数のある行の和。数のある行が無ければ「—」。"""
    counts = [int(entries[k].row.diffs) for k in rows if entries[k].row.diffs.isdigit()]
    return str(sum(counts)) if counts else NO_COUNT


def device_groups(view: MultiView) -> list[DeviceGroup]:
    """機器の見出しの並び。複数の機器のログでなければ空。

    並びは、変更前にある機器を変更前の区間の番号の順(開いた保存の結果は保存の行の順)、続けて変更後だけの機器を変更後の番号の順。
    見出しの下の行は今の一覧の順のまま。片側だけの印は、1 つのログの中で組にしたとき・開いた保存の結果では出さない。
    """
    if not view.devices:
        return []
    members: dict[str | None, list[int]] = {}
    first: dict[str | None, tuple[int, int]] = {}
    for k, entry in enumerate(view.entries):
        if not entry.has_device:
            continue
        members.setdefault(entry.device, []).append(k)
        key = _order_key(entry)
        if entry.device not in first or key < first[entry.device]:
            first[entry.device] = key
    seen = _seen_sides(view) if view.device_marks else {}
    groups = []
    for device in sorted(members, key=lambda d: first[d]):
        sides = seen.get(device, set())
        side = next(iter(sides)) if len(sides) == 1 else None
        groups.append(
            DeviceGroup(
                device,
                cli_render_device_pair(device, device),
                side,
                device_only_label(side) if side is not None else None,
                _total(view.entries, members[device]),
                tuple(members[device]),
            )
        )
    return groups


def row_names(view: MultiView) -> list[tuple[str, str | None]]:
    """行ごとの (読み上げの名前, 添える変更後の機器の文)。名前は「R1 / show version」。添える文は前と後の機器が違う組だけ(ほかは None)。"""
    names = []
    for entry in view.entries:
        label = cli_render_device_command(cli_render_device_pair(entry.device, entry.device), entry.row.name)
        names.append((label, device_after_note(entry.device_after) if entry.side == "split" else None))
    return names


def send_state(rows: Sequence[int], candidates: Collection[int], checked: Collection[int]) -> str | None:
    """見出しの「AI に送る」のチェックの状態。送れる行(candidates と重なる行)が無ければ None、全部付いていれば on、
    1 つも付いていなければ off、それ以外は some(中間の印)。"""
    targets = [k for k in rows if k in candidates]
    if not targets:
        return None
    on = sum(1 for k in targets if k in checked)
    if on == len(targets):
        return "on"
    return "off" if on == 0 else "some"
