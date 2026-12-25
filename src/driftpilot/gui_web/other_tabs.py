"""ほかのタブの比較を一緒に送る、比較の窓の側の状態(REQ-449 / ADR-0294 決定4・6〜8)。

- TabRow: タブ 1 つの「変わらない写し」。そのタブの CompareApi が作り、タブの入口が名前を付けてほかのタブに配る。
  件数と選べない理由は作るときに決め、送る中身(差分・全文の入力)は要るときに 1 回だけ作る。CompareApi への参照は持たない
- OtherTabs: 質問するタブごとの、チェック・送信済み・変更ありと、一覧の行(view)。保存しない
- 窓・ロック・門は持たない。OtherTabs の操作は、どれも持ち主の窓のロックの中で呼ぶ
- 名前・行・差分は、ログ・例外の文・repr に出さない
"""

import functools
from collections.abc import Callable, Collection, Sequence
from dataclasses import dataclass
from typing import Any

from driftpilot.core import (
    CompareOutcome,
    CompareRequest,
    MultiCompareOutcome,
    pair_devices,
    sendable_outcome,
    sendable_pair,
    whole_sections,
)
from driftpilot.llm_analyzer.other_compare import OtherCompares, OtherDiff, OtherFull, OtherInput
from driftpilot.llm_analyzer.payload import source_of
from driftpilot.messages import (
    COMPARE_OTHERS_BUTTON,
    COMPARE_OTHERS_CHANGED,
    COMPARE_OTHERS_FULL_NOT_CONFIG,
    COMPARE_OTHERS_FULL_NOT_SENDABLE,
    COMPARE_OTHERS_FULL_UNPAIRED,
    COMPARE_OTHERS_REASON_COMPARING,
    COMPARE_OTHERS_REASON_ERROR,
    COMPARE_OTHERS_REASON_NO_DIFF,
    COMPARE_OTHERS_REASON_NO_PAIRS,
    COMPARE_OTHERS_REASON_NOT_COMPARED,
    COMPARE_OTHERS_REASON_OPENED,
    COMPARE_OTHERS_REASON_SELF_OPENED,
    COMPARE_OTHERS_SENT,
    COMPARE_OTHERS_SENT_TITLE,
    compare_others_count,
    compare_others_device_command,
    compare_others_empty,
    compare_others_full,
    compare_others_over_head,
    compare_others_own_line,
    compare_others_summary,
    compare_others_tab_line,
    compare_others_with_full,
)


def refusal_text(detail: dict) -> str:
    """足すと送れないときの知らせ。detail は llm_analyzer.other_compare.refusal_detail の形(名前と件数と文字数だけ)。"""
    if detail["kind"] == "empty":
        return compare_others_empty(list(detail["empty"]))
    lines = [compare_others_over_head(detail["kind"]), compare_others_own_line(detail["own_diffs"], detail["own_full_chars"])]
    lines += [compare_others_tab_line(name, diffs, chars) for name, diffs, chars in detail["rows"]]
    return "\n".join(lines)


class TabRow:
    """タブ 1 つの写し。同じ物か(is)で変わったかを見るので、比べる(==)ことはしない。"""

    def __init__(
        self,
        *,
        compared: bool,
        diffs: int | None = None,
        reason: str | None = None,
        full_name: str | None = None,
        full_reason: str | None = None,
        make_diff: Callable[[], OtherDiff | None] | None = None,
        make_full: Callable[[], OtherFull | None] | None = None,
        transient: bool = False,
    ) -> None:
        self.transient = transient  # 待てば戻る理由(比較中)。送った中身が変わったとはみなさない
        self.compared = compared
        self.diffs = diffs
        self.reason = reason
        self.full_name = full_name
        self.full_reason = full_reason
        self._make_diff = make_diff
        self._make_full = make_full

    @functools.cached_property
    def diff(self) -> OtherDiff | None:
        """送る差分の入力。選べないタブは None。"""
        return None if self.reason is not None or self._make_diff is None else self._make_diff()

    @functools.cached_property
    def full(self) -> OtherFull | None:
        """送る変更後の全文の入力。全文を選べないタブは None。"""
        if self.reason is not None or self.full_reason is not None or self._make_full is None:
            return None
        return self._make_full()

    def __repr__(self) -> str:
        return f"TabRow(compared={self.compared}, diffs={self.diffs})"


def blocked_row(reason: str, *, compared: bool = False, transient: bool = False) -> TabRow:
    """選べないタブ(比べていない・比較中・保存した結果を開いている)。"""
    return TabRow(compared=compared, reason=reason, transient=transient)


def not_compared_row() -> TabRow:
    return blocked_row(COMPARE_OTHERS_REASON_NOT_COMPARED)


def comparing_row() -> TabRow:
    return blocked_row(COMPARE_OTHERS_REASON_COMPARING, transient=True)


def opened_row() -> TabRow:
    return blocked_row(COMPARE_OTHERS_REASON_OPENED)


def _full_of(request: CompareRequest, outcome: CompareOutcome) -> OtherFull | None:
    """1 組の変更後の全文の入力(show の表で比べた組はコマンドの名前を渡さない。続けての質問の全文と同じ)。"""
    from driftpilot.core import llm_inputs

    inputs = llm_inputs(request, outcome)
    if inputs is None:
        return None
    structured, show = outcome.structured, outcome.show
    show_command = inputs.show_command if show is None or show.method != "structured" else None
    return OtherFull(inputs.before_lines, inputs.after_lines, inputs.before_source, inputs.after_source, show_command)


def _diff_of(request: CompareRequest, outcome: CompareOutcome) -> OtherDiff | None:
    from driftpilot.core import llm_inputs

    inputs = llm_inputs(request, outcome)
    if inputs is None:
        return None
    return OtherDiff(structured=outcome.structured, raw=outcome.raw, show=outcome.show, inputs=inputs)


def single_row(request: CompareRequest, outcome: CompareOutcome, command: str | None) -> TabRow:
    """1 組の比較のタブの写し。command は「全文も送る」に添えるコマンドの名前(無ければ None)。"""
    if outcome.status in ("error", "needs_selection") or not sendable_outcome(request, outcome):
        return blocked_row(COMPARE_OTHERS_REASON_ERROR, compared=True)
    found = source_of(outcome.structured, outcome.raw, outcome.show)
    # 区間の本文が無ければ送る入力を作れない(llm_inputs と同じ条件。行を作るのは送るときまで待つ)
    selected = None if outcome.segmentation is None else [side.selected for side in outcome.segmentation.values()]
    if found is None or not found[1] or selected is None or any(segment is None for segment in selected):
        return blocked_row(COMPARE_OTHERS_REASON_NO_DIFF, compared=True)
    return TabRow(
        compared=True,
        diffs=len(found[1]),
        full_name=command,
        full_reason=None if outcome.kind in ("config", "show") else COMPARE_OTHERS_FULL_NOT_CONFIG,
        make_diff=functools.partial(_diff_of, request, outcome),
        make_full=functools.partial(_full_of, request, outcome),
    )


def _whole_of(outcome: MultiCompareOutcome, chosen: tuple[int, ...]) -> OtherDiff:
    _positions, sections, unchanged = whole_sections(outcome, chosen)
    return OtherDiff(sections=tuple(sections), unchanged=tuple(unchanged), whole=True)


def multi_row(outcome: MultiCompareOutcome, chosen: Collection[int], selected: int, *, has_candidates: bool) -> TabRow:
    """まとめて比べたタブの写し。chosen は「AI に送る」のチェックの付いた組、selected は選んでいる行。"""
    picked = tuple(sorted(chosen))
    if has_candidates and not picked:
        return blocked_row(COMPARE_OTHERS_REASON_NO_PAIRS, compared=True)
    count = 0
    for position in picked:
        if not 0 <= position < len(outcome.pairs) or not sendable_pair(outcome.pairs[position]):
            continue
        item = outcome.pairs[position].outcome
        found = source_of(item.structured, item.raw, item.show)
        count += 0 if found is None else len(found[1])
    if count == 0:
        failed = any(pair.outcome.status in ("error", "needs_selection") for pair in outcome.pairs)
        reason = COMPARE_OTHERS_REASON_ERROR if failed else COMPARE_OTHERS_REASON_NO_DIFF
        return blocked_row(reason, compared=True)
    full_name = full_reason = None
    make_full = None
    if not 0 <= selected < len(outcome.pairs):
        full_reason = COMPARE_OTHERS_FULL_UNPAIRED
    else:
        pair = outcome.pairs[selected]
        full_name = pair.command
        if outcome.has_devices:
            full_name = compare_others_device_command(*pair_devices(pair), pair.command)
        if pair.outcome.kind not in ("config", "show"):
            full_reason = COMPARE_OTHERS_FULL_NOT_CONFIG
        elif not sendable_pair(pair):
            full_reason = COMPARE_OTHERS_FULL_NOT_SENDABLE
        else:
            make_full = functools.partial(_full_of, pair.request, pair.outcome)
    return TabRow(
        compared=True,
        diffs=count,
        full_name=full_name,
        full_reason=full_reason,
        make_diff=functools.partial(_whole_of, outcome, picked),
        make_full=make_full,
    )


@dataclass(eq=False, repr=False)
class _Mark:
    """送ったタブ 1 つの覚え。diff・full は送った中身(送っていなければ None)、*_changed は今の中身が違うか。

    held は、まだ送っていない全文のチェックを残すために、差分のチェックも残しているか(全文を外したら一緒に外す)。
    left_out・full_left_out は、送信済みのチェックを利用者が外したか(比較中だけ外せる。次の会話に引き継がない)。
    """

    diff: OtherDiff | None = None
    full: OtherFull | None = None
    diff_changed: bool = False
    full_changed: bool = False
    held: bool = False
    left_out: bool = False
    full_left_out: bool = False


@dataclass(frozen=True, eq=False, repr=False)
class Pending:
    """次の送信で足すタブ 1 つ。"""

    number: int
    name: str
    row: TabRow
    diff: bool
    full: bool


class OtherTabs:
    """質問するタブごとの、ほかのタブの状態。"""

    def __init__(self) -> None:
        # タブの番号 → (名前, 写し)。並びはタブの行の順
        self._rows: dict[int, tuple[str, TabRow]] = {}
        self.open = False  # 一覧を開いているか(閉じている間は、ほかのタブの行を画面に渡さない)
        self.clear()

    def __eq__(self, other: object) -> bool:
        return isinstance(other, OtherTabs) and vars(self) == vars(other)

    __hash__ = None  # type: ignore[assignment]

    def clear(self) -> None:
        """チェックを全部外し、送信済みも忘れる(比べ直す・クリア)。一覧の行は残す。"""
        self._checked: set[int] = set()
        self._full: set[int] = set()
        self._marks: dict[int, _Mark] = {}
        self.reset_sent()

    def reset_sent(self) -> None:
        """会話が消えたとき。送信済みと変更ありを忘れる。チェックは残すが、利用者が外していた物は残さない。"""
        for number, mark in self._marks.items():
            if mark.left_out:
                self._checked.discard(number)
            if mark.left_out or mark.full_left_out:
                self._full.discard(number)
        self._marks = {}
        self.sent_diffs = 0
        self.sent_full_chars = 0

    # --- 一覧の行 ---

    def set_rows(self, rows: Sequence[tuple[int, str, TabRow]]) -> None:
        self._rows = {number: (name, row) for number, name, row in rows}
        self._sync()

    def refresh(self, fresh: dict[int, TabRow], wanted: Collection[int]) -> None:
        """送る直前に取り直した写し。wanted のうち fresh に無いタブは閉じたので、行から外す。"""
        for number in wanted:
            if number not in self._rows:
                continue
            if number in fresh:
                self._rows[number] = (self._rows[number][0], fresh[number])
            else:
                del self._rows[number]
        self._sync()

    def _sync(self) -> None:
        """閉じたタブのチェックと覚えを捨て、送った後に中身が変わったタブの、送信済みのチェックを外す(戻れば送信済みに戻す)。

        送ったタブが選べなくなったとき(差分が無くなった・入力が変わった・全文を送れない行を選んだなど)も、中身が変わったとみなす。
        比較中は待てば戻るので、何も変えない。

        ★ 外すのは送信済みのチェックだけで、「変更あり」に変わった 1 回目にだけ外す。利用者が付けた、まだ送っていないチェック
        (変更ありの後に付け直した物・後から付けた全文)は、選べなくなっても外さない(送るときに名前を出して断る)。
        """
        self._checked &= self._rows.keys()
        self._full &= self._rows.keys()
        for number in list(self._marks):
            if number not in self._rows:
                del self._marks[number]
                continue
            row = self._rows[number][1]
            mark = self._marks[number]
            if row.transient:
                continue
            if mark.diff is not None:
                changed = row.diff != mark.diff
                if not changed:
                    self._checked.add(number)  # 送信済みはチェックの付いた形(比較中に外した物もここで戻る)
                    mark.held = False
                elif not mark.diff_changed:  # ここまでのチェックは送信済みの分
                    unsent_full = number in self._full and (mark.full is None or mark.full_changed)
                    if unsent_full and number in self._checked:
                        mark.held = True  # まだ送っていない全文は差分のチェックの下にあるので、残す
                    else:
                        self._checked.discard(number)
                mark.diff_changed = changed
            if mark.full is not None:
                changed = row.full != mark.full
                if not changed:
                    self._full.add(number)
                elif not mark.full_changed:
                    self._full.discard(number)
                mark.full_changed = changed

    def _sent_diff(self, number: int) -> bool:
        mark = self._marks.get(number)
        return mark is not None and mark.diff is not None and not mark.diff_changed

    def _sent_full(self, number: int) -> bool:
        mark = self._marks.get(number)
        return mark is not None and mark.full is not None and not mark.full_changed

    # --- 操作 ---

    def _locked_diff(self, number: int) -> bool:
        """送信済みで外せないか。選べなくなったタブは外せる(外さないと新しい会話を始められないため)。"""
        return self._sent_diff(number) and self._rows[number][1].reason is None

    def _full_available(self, number: int) -> bool:
        row = self._rows[number][1]
        return row.reason is None and row.full_reason is None

    def _locked_full(self, number: int) -> bool:
        return self._sent_full(number) and self._full_available(number)

    def set_checked(self, number: int, checked: bool) -> None:
        if number not in self._rows or self._locked_diff(number):
            return  # 送ったタブは外せない(外したいときは新しい会話にする)
        mark = self._marks.get(number)
        if not checked:
            if mark is not None and self._sent_diff(number):
                mark.left_out = True
            self._checked.discard(number)
            self._full.discard(number)
        elif self._rows[number][1].reason is None:
            self._checked.add(number)
            if mark is not None:
                mark.left_out = False
        if mark is not None:
            mark.held = False  # ここからのチェックは利用者が決めた形
        self._sync()

    def set_full(self, number: int, checked: bool) -> None:
        if number not in self._checked or self._locked_full(number):
            return
        mark = self._marks.get(number)
        if not checked:
            if mark is not None and self._sent_full(number):
                mark.full_left_out = True
            self._full.discard(number)
            if mark is not None and mark.held:
                # 全文のために残していた差分のチェックは、全文と一緒に外す
                self._checked.discard(number)
                mark.held = False
        elif self._full_available(number):
            self._full.add(number)
            if mark is not None:
                mark.full_left_out = False
        self._sync()

    # --- 送る物 ---

    def wanted(self) -> tuple[int, ...]:
        """チェックの付いたタブの番号(タブの行の順)。"""
        return tuple(number for number in self._rows if number in self._checked)

    def pending(self, *, first: bool) -> list[Pending]:
        """次の送信で足す物。first は最初の送信(新しい会話なので、送信済みでもチェックの付いた物を全部)。"""
        found = []
        for number, (name, row) in self._rows.items():
            if number not in self._checked:
                continue
            diff = first or not self._sent_diff(number)
            full = number in self._full and (first or not self._sent_full(number))
            if diff or full:
                found.append(Pending(number, name, row, diff, full))
        return found

    def compares(
        self,
        *,
        first: bool,
        max_diffs: int,
        max_total_diffs: int,
        rule: bool,
    ) -> tuple[OtherCompares | None, list[str]]:
        """次の送信で足す写し。返すのは (写し, 今は足せないタブの名前)。足す物が無ければ写しは None。

        足せないタブが 1 つでもあれば写しは None(黙って外して送らない)。
        """
        items: list[OtherInput] = []
        refused: list[str] = []
        for entry in self.pending(first=first):
            diff = entry.row.diff if entry.diff else None
            full = entry.row.full if entry.full else None
            if (entry.diff and diff is None) or (entry.full and full is None):
                refused.append(entry.name)
                continue
            items.append(OtherInput(entry.number, entry.name, diff, full))
        if refused or not items:
            return None, refused
        return (
            OtherCompares(
                tuple(items),
                max_diffs=max_diffs,
                max_total_diffs=max_total_diffs,
                rule=rule,
                sent_diffs=0 if first else self.sent_diffs,
                sent_full_chars=0 if first else self.sent_full_chars,
            ),
            [],
        )

    def mark_sent(self, compares: OtherCompares, diffs: int, full_chars: int) -> None:
        """答えが届いた送信で足した物を、送信済みにする。"""
        for item in compares.items:
            mark = self._marks.setdefault(item.key, _Mark())
            if item.diff is not None:
                mark.diff, mark.diff_changed, mark.held, mark.left_out = item.diff, False, False, False
            if item.full is not None:
                mark.full, mark.full_changed, mark.full_left_out = item.full, False, False
        self.sent_diffs += diffs
        self.sent_full_chars += full_chars
        self._sync()  # 確認の間に中身が変わったタブは、ここで「変更あり」になる

    # --- 画面 ---

    def view(self, *, self_opened: bool, enabled: bool) -> dict[str, Any] | None:
        """AI の面の「ほかのタブも送る ▾」。ほかに比べ終わったタブも、チェックや送ったタブも無ければ None。enabled は今チェックを変えられるか。

        rows は開いている間だけ(閉じていれば空)。閉じていても付けた物は summary で見える。
        """
        if not any(row.compared for _name, row in self._rows.values()) and not self._checked and not self._marks:
            return None
        entries = []
        attached: list[str] = []
        for number, (name, row) in self._rows.items():
            sent = self._sent_diff(number)
            locked = sent and row.reason is None
            checked = not self_opened and number in self._checked
            reason = COMPARE_OTHERS_REASON_SELF_OPENED if self_opened else row.reason
            mark = self._marks.get(number)
            changed = mark is not None and (mark.diff_changed or mark.full_changed)
            full = None
            if checked:
                full_checked = number in self._full
                full = {
                    "checked": full_checked,
                    # 選べないときは付けられない。付いていれば外せる
                    "enabled": enabled and not self._locked_full(number) and (self._full_available(number) or full_checked),
                    "label": compare_others_full(row.full_name),
                    "reason": row.full_reason,
                }
                attached.append(compare_others_with_full(name) if full_checked else name)
            entries.append(
                {
                    "id": number,
                    "name": name,
                    "count": None if row.diffs is None else compare_others_count(row.diffs),
                    "checked": checked,
                    # 選べないタブでも、付けたチェックは外せる
                    "enabled": enabled and not self_opened and not locked and (reason is None or checked),
                    "reason": reason,
                    "state": COMPARE_OTHERS_CHANGED if changed else (COMPARE_OTHERS_SENT if sent else None),
                    "title": COMPARE_OTHERS_SENT_TITLE if locked else (reason or ""),
                    "full": full,
                }
            )
        return {
            "button": COMPARE_OTHERS_BUTTON,
            "summary": compare_others_summary(attached),
            "open": self.open,
            "rows": entries if self.open else [],
        }
