"""ほかのタブの比較を、質問の文に足す節(REQ-449 / ADR-0294 決定4・6・7)。

- 入力(OtherInput)は、ほかのタブの比べた結果・行・名前だけの写し。窓や CompareApi への参照は持たない
- 名前・差分・全文は、自分のタブの比較と同じ判定(masker.judge・build_payload・whole_body・build_after_text)を通す。
  masker は会話のもの(同じ値は同じ <secret:N>)。行の前後を見る範囲はタブごとに作り直すので、境目をまたがない
- 作る順は固定(タブの並び順。タブの中は名前 → 差分 → 全文)。追加の質問の作り直しで同じ番号になる
- 名前・差分・全文はどれも repr に出さない
"""

from collections.abc import Sequence
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

from driftpilot.llm_analyzer.payload import (
    WHOLE_NAME_OMITTED,
    DeviceCommand,
    LlmInputs,
    WholeSection,
    build_after_text,
    build_payload,
    whole_body,
)
from driftpilot.llm_analyzer.prompt import (
    OTHER_FOOTER,
    OTHER_HEADER,
    OTHER_RULE,
    after_text_section,
    neutralize_separators,
    other_notes,
)
from driftpilot.llm_analyzer.types import SentCompare, Unsent
from driftpilot.llm_constants import full_text_limit

if TYPE_CHECKING:
    from driftpilot.diff_engine import CompareResult, RawCompareResult, ShowCompareResult
    from driftpilot.llm_analyzer.masking import Masker

# 送らない理由の種類(送れる行の無いタブがある・差分か全文か文全体が上限を超える)
EMPTY = "empty"
OVER_DIFFS = "diffs"
OVER_FULL = "full"
OVER_PROMPT = "prompt"


@dataclass(frozen=True)
class OtherDiff:
    """ほかのタブの差分の入力。1 組の比較は structured・raw・show・inputs、まとめて比べたタブ(whole)は sections と unchanged。"""

    structured: "CompareResult | None" = field(default=None, repr=False)
    raw: "RawCompareResult | None" = field(default=None, repr=False)
    show: "ShowCompareResult | None" = field(default=None, repr=False)
    inputs: LlmInputs | None = field(default=None, repr=False)
    sections: Sequence[WholeSection] = field(default=(), repr=False)
    unchanged: Sequence[str | DeviceCommand | None] = field(default=(), repr=False)
    whole: bool = False


@dataclass(frozen=True)
class OtherFull:
    """ほかのタブの変更後の全文の入力(llm_analyzer.payload.build_after_text に渡す行)。"""

    before_lines: Sequence[str] = field(repr=False)
    after_lines: Sequence[str] = field(repr=False)
    before_source: Sequence[str] | None = field(default=None, repr=False)
    after_source: Sequence[str] | None = field(default=None, repr=False)
    show_command: str | None = field(default=None, repr=False)


@dataclass(frozen=True)
class OtherInput:
    """足すタブ 1 つ。diff が None なら差分は足さない(送り済みの差分に、後から全文だけを足すとき)。"""

    key: int
    name: str = field(repr=False)
    diff: OtherDiff | None = None
    full: OtherFull | None = None


@dataclass(frozen=True)
class OtherCompares:
    """1 回の送信で足すタブ(並びはタブの行の順)と、上限の値。

    max_diffs は 1 組の上限、max_total_diffs は全体の上限。rule は節の後ろに AI への決まりの 1 行を足すか(会話で初めて足すとき)。
    sent_diffs・sent_full_chars は、同じ会話で先に送った差分の件数と全文の文字数(上限は合わせて数える)。
    """

    items: tuple[OtherInput, ...] = field(repr=False)
    max_diffs: int
    max_total_diffs: int
    rule: bool = True
    sent_diffs: int = 0
    sent_full_chars: int = 0


@dataclass(frozen=True)
class OtherRow:
    """足したタブ 1 つの集計。name は送る形(判定を通した後)、diffs は送る差分の件数、full_chars は送る全文の文字数。

    omitted は 1 組の上限で省いた差分の件数、unsent・context・full_unsent は判定で送れない行の数(差分・前後の文脈・全文)。
    確認の上の注記に出す(ADR-0294 の 2026-12-25 の追記)。
    """

    key: int
    name: str = field(repr=False)
    diffs: int = 0
    full_chars: int = 0
    full: bool = False
    omitted: int = 0
    unsent: int = 0
    context: int = 0
    full_unsent: int = 0


@dataclass(frozen=True)
class OtherBlock:
    """作った節。text は送る文に入れる全部(タブごとの節と、あれば決まりの行)。empty は差分を足すのに送れる行が無いタブの名前。"""

    text: str = field(repr=False)
    rows: tuple[OtherRow, ...] = ()
    empty: tuple[str, ...] = field(default=(), repr=False)

    @property
    def diffs(self) -> int:
        return sum(row.diffs for row in self.rows)

    @property
    def full_chars(self) -> int:
        return sum(row.full_chars for row in self.rows)

    @property
    def sent(self) -> tuple[SentCompare, ...]:
        """保存と吹き出しに使う形(名前・件数・全文の有無)。"""
        return tuple(SentCompare(row.name, row.diffs, row.full) for row in self.rows)


def _other_name(name: str, masker: "Masker") -> str:
    """タブの名前の送る形。見えない文字のある名前と、判定で送れない名前は省略の文にする。"""
    if not name.isprintable():
        return WHOLE_NAME_OMITTED
    judged = masker.judge(name, ())
    return judged.text if judged.text is not None else WHOLE_NAME_OMITTED


def _diff_body(diff: OtherDiff, masker: "Masker", max_diffs: int) -> tuple[str, int, Unsent, int] | None:
    """(本文, 送る件数, 送れなかった行の集計, 上限で省いた件数)。送れる差分が無ければ None。「AI で解析」と同じ関数で作る。"""
    if diff.whole:
        whole = whole_body(diff.sections, masker, max_diffs, unchanged=diff.unchanged)
        if not whole.sent or not whole.body:
            return None
        return whole.body, whole.sent_diffs, whole.unsent, whole.omitted
    inputs = diff.inputs
    if inputs is None:
        return None
    payload = build_payload(
        structured=diff.structured,
        raw=diff.raw,
        show=diff.show,
        before_lines=inputs.before_lines,
        after_lines=inputs.after_lines,
        before_source=inputs.before_source,
        after_source=inputs.after_source,
        show_command=inputs.show_command,
        platform=inputs.platform,
        masker=masker,
        max_diffs=max_diffs,
    )
    if payload is None or payload.sent_diffs == 0:
        return None
    return payload.body, payload.sent_diffs, payload.unsent, max(0, payload.diff_total - max_diffs)


def build_others(masker: "Masker", compares: OtherCompares) -> OtherBlock:
    """足すタブの節を、masker の続きで作る。"""
    sections: list[str] = []
    rows: list[OtherRow] = []
    empty: list[str] = []
    for item in compares.items:
        name = _other_name(item.name, masker)
        lines = [OTHER_HEADER.format(name=name)]
        diffs = full_chars = omitted = unsent_lines = context_lines = full_unsent = 0
        if item.diff is not None:
            built = _diff_body(item.diff, masker, compares.max_diffs)
            if built is None:
                empty.append(name)
                continue
            body, diffs, unsent, omitted = built
            unsent_lines, context_lines = unsent.lines, unsent.context_lines
            lines.append(neutralize_separators(body))
            note = other_notes(unsent_lines, omitted)
            if note is not None:
                lines.append(note)
        if item.full is not None:
            full = item.full
            after = build_after_text(
                before_lines=full.before_lines,
                after_lines=full.after_lines,
                before_source=full.before_source,
                after_source=full.after_source,
                show_command=full.show_command,
                masker=masker,
            )
            lines.append(after_text_section(after))
            full_chars, full_unsent = len(after.body), after.omitted
        lines.append(OTHER_FOOTER)
        sections.append("\n".join(lines))
        rows.append(
            OtherRow(
                item.key,
                name,
                diffs,
                full_chars,
                item.full is not None,
                omitted=omitted,
                unsent=unsent_lines,
                context=context_lines,
                full_unsent=full_unsent,
            )
        )
    if compares.rule and sections:
        sections.append(OTHER_RULE)
    return OtherBlock("\n\n".join(sections), tuple(rows), tuple(empty))


def over_limit(
    block: OtherBlock, compares: OtherCompares, *, own_diffs: int, own_full_chars: int, max_prompt_chars: int
) -> str | None:
    """送れないタブがあるか、足した物を合わせて数えて全体の上限を超える種類(EMPTY・OVER_DIFFS・OVER_FULL)。無ければ None。

    自分のタブの分だけの上限は今の決まりが見るので、足す差分(全文)があるときだけ見る。文全体の長さは呼ぶ側が見る。
    """
    if block.empty:
        return EMPTY
    if block.diffs and own_diffs + compares.sent_diffs + block.diffs > compares.max_total_diffs:
        return OVER_DIFFS
    if block.full_chars and own_full_chars + compares.sent_full_chars + block.full_chars > full_text_limit(max_prompt_chars):
        return OVER_FULL
    return None


def refusal_detail(kind: str, block: OtherBlock, *, own_diffs: int, own_full_chars: int) -> dict:
    """送らないときに結果へ入れる集計(名前は送る形。値は入れない)。"""
    return {
        "kind": kind,
        "own_diffs": own_diffs,
        "own_full_chars": own_full_chars,
        "rows": [[row.name, row.diffs, row.full_chars] for row in block.rows],
        "empty": list(block.empty),
    }
