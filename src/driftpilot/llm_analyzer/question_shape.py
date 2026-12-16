"""表示中の差分への質問(REQ-312)の、送る差分の絞り方(REQ-432)。

最初の送信(analyze._analyze)と、続けての質問で全文を作り直すとき(follow_up.rebuild_after_text)が、同じ関数で差分を絞る。
絞り方が違うと作り直した差分の本文が最初に送った文と合わず、全文を送れない(COMPARE_FULL_TEXT_MISMATCH)ため。
diff_engine の型と dataclasses だけを使う(analyze と follow_up の両方から import しても、import がめぐらない)。
"""

import dataclasses
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from driftpilot.diff_engine import CompareResult, RawCompareResult, ShowCompareResult


@dataclasses.dataclass(frozen=True)
class QuestionShape:
    """最初の送信が差分を絞った 5 つの値(LlmRequest の同じ名前の値と同じ意味)。

    prefer は送る差分の種類、category は構造化差分のカテゴリ、skip_structured は送らない構造化差分の位置(REQ-389)、
    skip_raw は送らない行の差分の位置(REQ-391)、raw_lines は 1 行だけを聞くときの (変更前の行番号, 変更後の行番号)(REQ-366 §6)。
    表示しない(カテゴリ・行番号を repr に出さない)。
    """

    prefer: Literal["structured", "raw"] | None = None
    category: str | None = dataclasses.field(default=None, repr=False)
    skip_structured: tuple[int, ...] | None = dataclasses.field(default=None, repr=False)
    skip_raw: tuple[int, ...] | None = dataclasses.field(default=None, repr=False)
    raw_lines: tuple[int | None, int | None] | None = dataclasses.field(default=None, repr=False)


def shape_of(request: Any) -> QuestionShape | None:
    """LlmRequest から絞り方を作る。表示中の差分への質問(question あり)でなければ None。"""
    if request.question is None:
        return None
    return QuestionShape(
        prefer=request.prefer_source,
        category=request.category,
        skip_structured=request.skip_structured,
        skip_raw=request.skip_raw,
        raw_lines=request.raw_lines,
    )


def narrow_for_question(
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    shape: QuestionShape | None,
) -> tuple[CompareResult | None, RawCompareResult | None, ShowCompareResult | None]:
    """送る差分を shape の形に絞る(shape が None なら絞らない)。入力は書き換えず、絞った写しを返す。"""
    if shape is None:
        return structured, raw, show
    skip = frozenset(shape.skip_structured or ())
    if (shape.category is not None or skip) and structured is not None:
        # 構造化差分をそのカテゴリだけにし、隠した行(skip。REQ-389)を除く(diff_total も絞った後の数になる。
        # 位置は元の diffs の番号。正規化した行は呼ぶ側が今と同じ入力で渡す)
        kept = [
            d
            for i, d in enumerate(structured.diffs)
            if (shape.category is None or d["category"] == shape.category) and i not in skip
        ]
        structured = dataclasses.replace(structured, diffs=kept)
    elif skip and show is not None and show.method in ("structured", "both"):
        # show を表で比べた結果の行(構造化比較のタブの行)も同じ決まりで除く
        kept = [d for i, d in enumerate(show.diffs) if i not in skip]
        show = dataclasses.replace(show, diffs=kept)
    if shape.skip_raw:
        # 単純比較の表で隠した行(REQ-391)の差分を除く。位置は送る行の差分(raw、無ければ show.raw)の番号で、1 行だけにする前の番号
        skip_raw = frozenset(shape.skip_raw)
        if raw is not None:
            raw = dataclasses.replace(raw, diffs=[d for i, d in enumerate(raw.diffs) if i not in skip_raw])
        elif show is not None and show.raw is not None:
            lines = show.raw
            kept_lines = dataclasses.replace(lines, diffs=[d for i, d in enumerate(lines.diffs) if i not in skip_raw])
            show = dataclasses.replace(show, raw=kept_lines)
    if shape.raw_lines is not None:
        # 行の差分をその 1 行だけにする(REQ-366 §6)。伏せる判定と前後の文脈は、この後の build_payload が今と同じに付ける
        raw = _only_line(raw, shape.raw_lines)
        if show is not None and show.raw is not None:
            show = dataclasses.replace(show, raw=_only_line(show.raw, shape.raw_lines))
    return structured, raw, show


def _only_line(raw: RawCompareResult | None, lines: tuple[int | None, int | None]) -> RawCompareResult | None:
    """行の差分を、指した 1 行(変更前の行番号の削除と、変更後の行番号の追加)のものだけにする(REQ-366 §6)。"""
    if raw is None:
        return None
    before_no, after_no = lines
    kept = [
        d
        for d in raw.diffs
        if (d["op"] == "removed" and before_no is not None and d["before_line_no"] == before_no)
        or (d["op"] == "added" and after_no is not None and d["after_line_no"] == after_no)
    ]
    return dataclasses.replace(raw, diffs=kept)
