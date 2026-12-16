"""比較の窓の「結果の表の絞り込み」と「隠している同じ変更」を持つ部品(REQ-403 / ADR-0265 決定1・3)。

compare_api.py の CompareApi から、値と処理を出したもの。利用者に見える動きは変えない。

- 持つ値は 7 つだけ: _column_filters・_raw_mark_filter・_raw_text_filter・_same_hidden・_same_only・_raw_same_hidden・_raw_same_only
  (後ろの 2 つは単純比較の「同じ変更」。構造化比較のものとは別に持つ。REQ-443 / ADR-0292)。
  窓・ロック・今の結果・表の番号は持たない。結果(OutcomeView か None)と rows_revision は、要る操作の引数で受け取る
- ロックは窓(CompareApi)が取る。この部品は compare_api・session・threading・webview を読まない
- 窓の値(表示中のカテゴリ _shown・1 行だけの対象 _shown_row)は窓が合わせる。部品は「合わせる必要があるか」を戻り値で伝える
- 引数の形が違うときは BadRequest(call_errors.py)。「何も変えずに今の状態を返す」ものは、変えなかったことを戻り値で伝える
- 絞り込みの値はメモリだけに持ち、設定・ui-state.json・保存・報告書・出力には書かない。窓が作り直す(新しい結果・クリア)
"""

import dataclasses
from collections.abc import Collection, Mapping
from typing import Any

from driftpilot.gui_web.call_errors import BadRequest
from driftpilot.messages import (
    COMPARE_COL_AFTER,
    COMPARE_COL_BEFORE,
    COMPARE_COL_CATEGORY,
    COMPARE_COL_OP,
    COMPARE_COL_TARGET_ITEM,
    COMPARE_FILTER_OVER,
    COMPARE_FILTER_RAW_BLOCKED,
    COMPARE_FILTER_RAW_SAME_BLOCKED,
    COMPARE_FILTER_RAW_VALUES,
    GUI_WEB_TEXTS,
    compare_filtered,
    compare_filtered_no_match,
    compare_same_hidden,
    compare_same_only,
)
from driftpilot.screen_model.column_filters import (
    OP_FIXED,
    RAW_MARK_VALUES,
    RAW_TEXT_MAX,
    STRUCTURED_COLUMNS,
    next_selection,
    raw_hidden,
    raw_mark_value,
    raw_skip_positions,
    structured_cell,
    structured_hidden,
    value_list,
)
from driftpilot.screen_model.model import OutcomeView, category_counts
from driftpilot.screen_model.same_changes import (
    RawSameKey,
    SameKey,
    raw_same_counts,
    raw_same_counts_of,
    raw_same_hidden_rows,
    raw_same_keys,
    same_change_keys,
    same_counts_of,
    same_hidden_rows,
)

# set_column_filter が窓に求める、窓の値の合わせ直し
SYNC_CATEGORY = "category"  # カテゴリの列を変えた(構造化比較のタブの答えの対象のカテゴリを合わせる)
SYNC_RAW = "raw"  # 単純比較の印の列を変えた(1 行だけを聞く対象の行が隠れたら外す)


@dataclasses.dataclass(frozen=True)
class FilterSource:
    """列の絞り込みの窓の材料(TableFilters._filter_source が作る。REQ-391)。

    cells は列の値(行ごと)、fixed は件数が 0 でも出す値、labels は値の表示の文字(無ければ値そのまま)、ordered は決まった並び
    (無ければ件数の多い順)、current は今選んでいる値の集まり(絞っていなければ None)、label は列の名前。
    """

    cells: list[str]
    fixed: tuple[str, ...]
    labels: Mapping[str, str] | None
    ordered: tuple[str, ...] | None
    current: frozenset[str] | None
    label: str


def structured_labels() -> dict[str, str]:
    """構造化比較の表の列の鍵 → 見出しの名前(表の上の 1 行と窓の題に使う)。"""
    return {
        "op": COMPARE_COL_OP,
        "category": COMPARE_COL_CATEGORY,
        "target_item": COMPARE_COL_TARGET_ITEM,
        "before": COMPARE_COL_BEFORE,
        "after": COMPARE_COL_AFTER,
    }


class TableFilters:
    """結果の表の列の絞り込みと、隠している「同じ変更」の値と処理。"""

    def __init__(self) -> None:
        # 構造化比較の表で隠している「同じ変更」(REQ-389 / ADR-0255)。隠した鍵の集まりと、だけ表示の鍵(隠すとだけ表示は同時に持たない)。
        # メモリだけに持ち、設定・ui-state.json・保存・報告書・出力には書かない。新しい結果・クリアで消える(窓が作り直す)
        self._same_hidden: frozenset[SameKey] = frozenset()
        # だけ表示で残す鍵の集まり(表の右クリックは鍵 1 つの集まり。一覧と詳細の 1 件は、その件の行の鍵の集まり。REQ-409)。None は「だけ表示」でない
        self._same_only: frozenset[SameKey] | None = None
        # 結果の表の列の絞り込み(REQ-391 / ADR-0256)。構造化比較は列の鍵 → 選んだ表示の文字の集まり(絞っていない列は入れない。
        # カテゴリのチップもカテゴリの列の絞り込み)、単純比較は印の列で選んだ値の鍵の集まり(絞っていなければ None)。
        # メモリだけに持ち、設定・ui-state.json・保存・報告書・出力には書かない。新しい結果・クリアで消える
        self._column_filters: dict[str, frozenset[str]] = {}
        self._raw_mark_filter: frozenset[str] | None = None
        # 単純比較の「文字で絞る」(REQ-395 / ADR-0260 決定1)の今の文字(空なら絞っていない)。_raw_mark_filter と同じ扱い
        self._raw_text_filter: str = ""
        # 単純比較の表で隠している「同じ変更」(REQ-443 / ADR-0292)。構造化比較の _same_hidden・_same_only とは別に持つ(片方を戻しても、もう片方は変わらない)。
        # 隠した鍵の集まりと、だけ表示の鍵 1 つ(隠すとだけ表示は同時に持たない)。メモリだけに持ち、新しい結果・クリアで消える
        self._raw_same_hidden: frozenset[RawSameKey] = frozenset()
        self._raw_same_only: RawSameKey | None = None

    def _state(self) -> tuple[Any, ...]:
        return (
            self._column_filters,
            self._raw_mark_filter,
            self._raw_text_filter,
            self._same_hidden,
            self._same_only,
            self._raw_same_hidden,
            self._raw_same_only,
        )

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, TableFilters):
            return NotImplemented
        return self._state() == other._state()

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return (
            f"TableFilters(column_filters={self._column_filters!r}, raw_mark_filter={self._raw_mark_filter!r}, "
            f"raw_text_filter={self._raw_text_filter!r}, same_hidden={self._same_hidden!r}, same_only={self._same_only!r}, "
            f"raw_same_hidden={self._raw_same_hidden!r}, raw_same_only={self._raw_same_only!r})"
        )

    # --- 隠している「同じ変更」(REQ-389 / ADR-0255) ---

    def reset_same(self) -> None:
        """隠している「同じ変更」を全部戻す(新しい結果・クリア。REQ-389 §5)。"""
        self._same_hidden = frozenset()
        self._same_only = None

    def reset(self) -> None:
        """「同じ変更」(構造化比較・単純比較)と列の絞り込みの 7 つの値を全部戻す。"""
        self.reset_same()
        self.reset_raw_same()
        self._column_filters = {}
        self._raw_mark_filter = None
        self._raw_text_filter = ""

    def _same_hiding(self) -> bool:
        return bool(self._same_hidden) or self._same_only is not None

    def same_view(self, view: OutcomeView | None, rows_revision: int) -> dict[str, Any] | None:
        """view の same_changes。隠していなければ None。

        {rows_revision(どの表に対する値か), hidden(隠す行の番号の一覧。structured_rows の番号), only(だけ表示か), text(表の上の文)}。
        件数は今の結果の中の数で、カテゴリの絞り込みにはかかわらない。
        """
        if view is None or not self._same_hiding():
            return None
        rows = view.structured_rows
        count, kinds = same_counts_of(rows, self._same_hidden, self._same_only)
        if count == 0:
            return None
        only = self._same_only is not None
        return {
            "rows_revision": rows_revision,
            "hidden": same_hidden_rows(rows, self._same_hidden, self._same_only),
            "only": only,
            "text": compare_same_only(count) if only else compare_same_hidden(count, kinds),
        }

    def _same_skip(self, view: OutcomeView | None) -> tuple[int, ...] | None:
        """表示中の差分への質問で送らない構造化差分の位置(隠している行。隠していなければ None)。"""
        if view is None or not self._same_hiding():
            return None
        rows = same_hidden_rows(view.structured_rows, self._same_hidden, self._same_only)
        return tuple(rows) if rows else None

    def _same_target(self, view: OutcomeView | None, index: Any) -> tuple[SameKey, int] | None:
        """index の行の鍵と、同じ鍵の行の数 N。結果が無い・番号が範囲の外・N が 1 なら None。形が違えば BadRequest。"""
        if not isinstance(index, int) or isinstance(index, bool):
            raise BadRequest
        if view is None or not 0 <= index < len(view.structured_rows):
            return None
        keys = same_change_keys(view.structured_rows)
        count = sum(1 for key in keys if key == keys[index])
        return (keys[index], count) if count >= 2 else None

    def hide_same(self, view: OutcomeView | None, index: Any) -> None:
        """index の行と同じ変更を隠す(だけ表示の間は何もしない)。"""
        target = self._same_target(view, index)
        if target is not None and self._same_only is None:
            self._same_hidden = self._same_hidden | {target[0]}

    def only_same(self, view: OutcomeView | None, index: Any) -> None:
        """index の行と同じ変更だけを表示する(だけ表示の間は何もしない)。"""
        target = self._same_target(view, index)
        if target is not None and self._same_only is None:
            self._same_hidden = frozenset()
            self._same_only = frozenset({target[0]})

    def same_hidden_set(self, view: OutcomeView | None) -> frozenset[int]:
        """同じ変更で隠している構造化比較の行の番号(隠していなければ空)。一覧と詳細が、隠れた件を決めるのに使う(REQ-409)。"""
        return frozenset(self._same_skip(view) or ())

    def same_only_active(self) -> bool:
        """「同じ変更だけ表示」をしているか。"""
        return self._same_only is not None

    def hide_keys(self, keys: Collection[SameKey]) -> None:
        """鍵の集まりを、隠す鍵に足す(だけ表示の間・集まりが空のときは何もしない。一覧と詳細の 1 件の「同じ変更を隠す」。REQ-409)。"""
        if keys and self._same_only is None:
            self._same_hidden = self._same_hidden | frozenset(keys)

    def only_keys(self, keys: Collection[SameKey]) -> None:
        """隠す鍵を空にして、鍵の集まりだけを残す(だけ表示の間・集まりが空のときは何もしない。一覧と詳細の 1 件の「同じ変更だけ表示」。REQ-409)。"""
        if keys and self._same_only is None:
            self._same_hidden = frozenset()
            self._same_only = frozenset(keys)

    # --- 単純比較の表の「同じ変更」(REQ-443 / ADR-0292。構造化比較のものとは別に持つ) ---

    def reset_raw_same(self) -> None:
        """単純比較の表で隠している「同じ変更」を全部戻す(表の上の「戻す」・新しい結果・クリア。構造化比較の隠し方には触らない)。"""
        self._raw_same_hidden = frozenset()
        self._raw_same_only = None

    def raw_same_hiding(self) -> bool:
        """単純比較の表で「同じ変更」を隠している(か、だけ表示をしている)か。"""
        return bool(self._raw_same_hidden) or self._raw_same_only is not None

    def _raw_same_target(self, view: OutcomeView | None, index: Any) -> RawSameKey | None:
        """index の行の鍵。結果が無い・番号が範囲の外・鍵の無い行・同じ鍵の行が 1 行だけなら None。番号の型が違えば BadRequest。"""
        if not isinstance(index, int) or isinstance(index, bool):
            raise BadRequest
        if view is None or not 0 <= index < len(view.raw_rows):
            return None
        keys = raw_same_keys(view.raw_rows)
        key = keys[index]
        if key is None or sum(1 for other in keys if other == key) < 2:
            return None
        return key

    def hide_same_raw(self, view: OutcomeView | None, index: Any) -> bool:
        """index の行と同じ変更を隠す(何回でも重ねられる。だけ表示の間は何もしない)。変えたら True。"""
        key = self._raw_same_target(view, index)
        if key is None or self._raw_same_only is not None:
            return False
        self._raw_same_hidden = self._raw_same_hidden | {key}
        return True

    def only_same_raw(self, view: OutcomeView | None, index: Any) -> bool:
        """index の行と同じ変更だけを表示する(隠す鍵の集まりは空になる。だけ表示の間は何もしない)。変えたら True。"""
        key = self._raw_same_target(view, index)
        if key is None or self._raw_same_only is not None:
            return False
        self._raw_same_hidden = frozenset()
        self._raw_same_only = key
        return True

    def raw_same_view(self, view: OutcomeView | None, rows_revision: int) -> dict[str, Any] | None:
        """view の raw_same_changes。隠していなければ None。

        {rows_revision(どの表に対する値か), only(だけ表示か), text(表の上の文。構造化比較と同じ文)}。
        隠す行の番号は column_filters.raw.hidden(印の列 ∪ 文字 ∪ 同じ変更)に入る。
        """
        if view is None or not self.raw_same_hiding():
            return None
        count, kinds = raw_same_counts_of(view.raw_rows, self._raw_same_hidden, self._raw_same_only)
        if count == 0:
            return None
        only = self._raw_same_only is not None
        return {
            "rows_revision": rows_revision,
            "only": only,
            "text": compare_same_only(count) if only else compare_same_hidden(count, kinds),
        }

    def raw_same_counts(self, view: OutcomeView | None) -> list[int]:
        """単純比較の行ごとの、同じ変更の行の数 N(raw_rows と同じ数・同じ順。鍵の無い行は 0)。結果が無ければ空。"""
        return [] if view is None else raw_same_counts(view.raw_rows)

    # --- 結果の表の列の絞り込み(REQ-391 / ADR-0256) ---

    def raw_filtering(self) -> bool:
        """単純比較の表を絞っているか(印の列、または文字。REQ-395 §2)。同じ変更で隠しているかは raw_same_hiding。"""
        return self._raw_mark_filter is not None or self._raw_text_filter != ""

    def raw_hiding(self) -> bool:
        """単純比較の表で行を隠しているか(印の列・文字・同じ変更のどれか)。「差分のみ表示」を使えない・隠した行を飛ばす・送らない、を決める。"""
        return self.raw_filtering() or self.raw_same_hiding()

    def raw_hidden_rows(self, view: OutcomeView | None) -> list[int]:
        """単純比較で隠す行の番号(昇順。印の列 ∪ 文字 ∪ 同じ変更)。

        窓に返す hidden・表示中の差分への質問・前の差分/次の差分・選んだ行の確かめは、全部ここを通す(REQ-395 §2・REQ-443 §5)。
        """
        if view is None:
            return []
        hidden = set(raw_hidden(view.raw_rows, self._raw_mark_filter, self._raw_text_filter))
        if self.raw_same_hiding():
            hidden.update(raw_same_hidden_rows(view.raw_rows, self._raw_same_hidden, self._raw_same_only))
        return sorted(hidden)

    def chip(self) -> str | None:
        """カテゴリの列を 1 つだけに絞っているときのそのカテゴリ(チップ)。絞っていない・2 つ以上なら None。"""
        selected = self._column_filters.get("category")
        if selected is not None and len(selected) == 1:
            return next(iter(selected))
        return None

    def _filter_source(self, view: OutcomeView | None, table: Any, column: Any, search: Any) -> FilterSource | None:
        """絞り込みの窓の材料(列の値・今の選択・名前)。結果が無い・列を知らなければ None。型が違えば BadRequest。"""
        if not isinstance(table, str) or not isinstance(column, str) or not isinstance(search, str):
            raise BadRequest
        if view is None:
            return None
        if table == "structured" and column in STRUCTURED_COLUMNS:
            cells = [structured_cell(row, column) for row in view.structured_rows]
            return FilterSource(
                cells,
                OP_FIXED if column == "op" else (),
                None,
                None,
                self._column_filters.get(column),
                structured_labels()[column],
            )
        if table == "raw" and column == "mark":
            cells = [raw_mark_value(row) for row in view.raw_rows]
            return FilterSource(
                cells,
                RAW_MARK_VALUES,
                COMPARE_FILTER_RAW_VALUES,
                RAW_MARK_VALUES,
                self._raw_mark_filter,
                GUI_WEB_TEXTS["compare.raw.col.mark"],
            )
        return None

    def column_values(self, view: OutcomeView | None, table: Any, column: Any, search: Any) -> dict[str, Any] | None:
        """絞り込みの窓に出す列の値の一覧({items…, over_text, column_label})。何も出さないときは None。型が違えば BadRequest。"""
        source = self._filter_source(view, table, column, search)
        if source is None:
            return None
        listing = value_list(
            source.cells,
            None if search != "" else source.current,
            search,
            source.fixed,
            source.labels,
            source.ordered,
        )
        return {
            **listing,
            "over_text": COMPARE_FILTER_OVER if listing["over"] else None,
            "column_label": source.label,
        }

    def set_column_filter(
        self, view: OutcomeView | None, table: Any, column: Any, search: Any, values: Any
    ) -> str | None:
        """列の絞り込みを変える。窓が合わせる物を返す(SYNC_CATEGORY・SYNC_RAW。要らなければ None)。型が違えば BadRequest。

        結果が無い・列を知らないときは何も変えず None。
        """
        source = self._filter_source(view, table, column, search)
        if not isinstance(values, list) or not all(isinstance(v, str) for v in values):
            raise BadRequest
        if source is None:
            return None
        everything = frozenset(source.cells) | frozenset(source.fixed)
        shown = [
            item["value"]
            for item in value_list(source.cells, None, search, source.fixed, source.labels, source.ordered)["items"]
        ]
        chosen = next_selection(everything, shown, values, source.current, search)
        if table == "structured":
            if chosen is None:
                self._column_filters.pop(column, None)
            else:
                self._column_filters[column] = chosen
            return SYNC_CATEGORY if column == "category" else None
        self._raw_mark_filter = chosen
        return SYNC_RAW

    def filter_category(self, view: OutcomeView | None, value: Any) -> bool:
        """カテゴリのチップ。変えたら True(窓は表示中のカテゴリを合わせる)。結果が無い・表に無い値なら何も変えず False。型が違えば BadRequest。"""
        if value is not None and not isinstance(value, str):
            raise BadRequest
        if view is None:
            return False
        if value is None:
            self._column_filters.pop("category", None)
        elif value in {name for name, _count in category_counts(view.structured_rows)}:
            self._column_filters["category"] = frozenset({value})
        else:
            return False
        return True

    def clear_columns(self, table: Any) -> bool:
        """表の上の「すべて解除」。structured なら列とチップの絞り込みを外して True(窓は表示中のカテゴリを合わせる)、
        raw なら印の列と文字の絞り込みを外して False。どちらでもなければ BadRequest。同じ変更には触らない。
        """
        if table == "structured":
            self._column_filters = {}
            return True
        if table == "raw":
            self._raw_mark_filter = None
            self._raw_text_filter = ""
            return False
        raise BadRequest

    def set_raw_text(self, view: OutcomeView | None, text: Any) -> bool:
        """単純比較の「文字で絞る」。変えたら True(窓は隠れた行の選びを外す)。

        文字でない・RAW_TEXT_MAX を超える・結果が無い・単純比較の行が無いときは、何も変えず False(誤りの知らせは出さない)。
        """
        if not isinstance(text, str) or len(text) > RAW_TEXT_MAX:
            return False
        if view is None or not view.raw_rows:
            return False
        self._raw_text_filter = "" if text.strip() == "" else text
        return True

    def filters_view(self, view: OutcomeView | None, rows_revision: int) -> dict[str, Any] | None:
        """view の column_filters。何も絞っていなければ None。

        {rows_revision(どの表に対する値か), structured, raw}。structured は絞っていなければ None:
        {hidden(列の絞り込みで隠す行の番号。カテゴリの列も含む), active(絞っている列の鍵), chip(カテゴリを 1 つだけ選んでいるときのその値),
        chips_none(カテゴリを 2 つ以上選んでいるか), text(表の上の文)}。raw は絞っていなければ None:
        {hidden(隠す行の番号。印の列 ∪ 文字 ∪ 同じ変更), text(印の列・文字で絞っていないときは null。REQ-443), blocked_reason(差分のみ表示・
        無視した行…が使えない理由), query(「文字で絞る」の今の文字。空なら文字では絞っていない。REQ-395)}。
        """
        if view is None:
            return None
        structured = None
        if self._column_filters:
            chip = self.chip()
            active = [column for column in STRUCTURED_COLUMNS if column in self._column_filters]
            labels = structured_labels()
            structured = {
                "hidden": structured_hidden(view.structured_rows, self._column_filters),
                "active": active,
                "chip": chip,
                "chips_none": "category" in self._column_filters and chip is None,
                "text": compare_filtered([labels[column] for column in active]),
            }
        raw = None
        if self.raw_hiding():
            hidden = self.raw_hidden_rows(view)
            filtering = self.raw_filtering()
            text: str | None = None
            if filtering:
                names = []
                if self._raw_mark_filter is not None:
                    names.append(GUI_WEB_TEXTS["compare.raw.col.mark"])
                if self._raw_text_filter != "":
                    names.append(GUI_WEB_TEXTS["compare.raw.filter.text"])
                # 当たる行が 0 の文は、文字で絞っているときだけ足す(印だけで 0 行のときの今の動きは変えない)
                none_visible = self._raw_text_filter != "" and len(hidden) >= len(view.raw_rows)
                text = compare_filtered_no_match(names) if none_visible else compare_filtered(names)
            # 同じ変更だけで隠しているときは、絞り込みの 1 行(すべて解除)は出さない(text が null)。表の上の「戻す」の 1 行は raw_same_changes
            raw = {
                "hidden": hidden,
                "text": text,
                "blocked_reason": COMPARE_FILTER_RAW_BLOCKED if filtering else COMPARE_FILTER_RAW_SAME_BLOCKED,
                "query": self._raw_text_filter,
            }
        if structured is None and raw is None:
            return None
        return {"rows_revision": rows_revision, "structured": structured, "raw": raw}

    def structured_skip_rows(self, view: OutcomeView | None) -> set[int]:
        """表示中の差分への質問で送らない構造化比較の行の番号。同じ変更で隠した行と、列の絞り込み(カテゴリの列を含む)で隠した行。"""
        if view is None:
            return set()
        skipped = set(self._same_skip(view) or ())
        skipped.update(structured_hidden(view.structured_rows, self._column_filters))
        return skipped

    def raw_skip(self, view: OutcomeView | None, raw: Any) -> tuple[int, ...] | None:
        """表示中の差分への質問で送らない行の差分の位置(印の列・文字・同じ変更で隠した行の差分。無ければ None)。"""
        if view is None or not self.raw_hiding():
            return None
        hidden = set(self.raw_hidden_rows(view))
        skip = raw_skip_positions(view.raw_rows, hidden, raw.diffs)
        return skip or None
