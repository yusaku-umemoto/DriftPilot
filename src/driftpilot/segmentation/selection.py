"""区間の選択(ADR-0012 決定5・7)。黙って選ばない。"""

from collections.abc import Sequence
from dataclasses import dataclass

from driftpilot import i18n
from driftpilot.segmentation.splitter import Segment

# 利用者に見える誤りの文。言語に合わせて読み込むときに 1 回だけ選ぶ(messages は読まない決まりのため、ここに持つ)
_TEXTS_JA = {
    "both": "区間の指定は --*-command と --*-segment のどちらか一方にしてください",
    "none": "比較できる区間がありません",
    "out_of_range": "区間 {number} はありません（1〜{count} から選んでください）",
    "no_match": "コマンドに {command} を含む区間がありません",
}
_TEXTS_EN = {
    "both": "Specify the segment with either --*-command or --*-segment, not both",
    "none": "There is no segment to compare",
    "out_of_range": "Segment {number} does not exist (choose from 1 to {count})",
    "no_match": "No segment has a command containing {command}",
}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)


class SelectionError(ValueError):
    """範囲外・一致0件・指定の併用。呼び出し側ではエラー(終了コード 2)にする。"""


@dataclass(frozen=True)
class Candidates:
    """選択が必要。比較せずに一覧を出す(終了コード 3)。"""

    segments: tuple[Segment, ...]


def counted_segments(segments: Sequence[Segment]) -> tuple[Segment, ...]:
    """区間の数を数えるときの区間。同じ機器にほかの区間があるときの、出力の無いコマンドを集めた区間(Segment.typed)は数えない。

    その区間しか無い機器の物は数える(1 つに自動で決めて、その機器を黙って落とさないため。ADR-0295 の 2026-12-24 の追記)。
    """
    devices = {s.device for s in segments if not s.typed}
    return tuple(s for s in segments if not s.typed or s.device not in devices)


def select(
    segments: tuple[Segment, ...], *, command: str | None = None, number: int | None = None
) -> Segment | Candidates:
    if command is not None and number is not None:
        raise SelectionError(_T["both"])
    if not segments:
        raise SelectionError(_T["none"])
    if number is not None:
        if not 1 <= number <= len(segments):
            raise SelectionError(_T["out_of_range"].format(number=number, count=len(segments)))
        return segments[number - 1]
    if command is not None:
        hits = tuple(s for s in segments if s.command is not None and (s.command == command if s.typed else command in s.command))
        if not hits:
            raise SelectionError(_T["no_match"].format(command=repr(command)))
        return hits[0] if len(hits) == 1 else Candidates(hits)
    counted = counted_segments(segments)
    return counted[0] if len(counted) == 1 else Candidates(segments)
