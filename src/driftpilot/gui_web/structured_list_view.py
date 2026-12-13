"""比較の窓の構造化比較のタブの「一覧と詳細」の値と処理を持つ部品(REQ-409 / ADR-0274 決定1・6・7 / ADR-0265)。

compare_api.py の CompareApi は、この部品を呼ぶだけにする。一覧の材料(件・組)は REQ-408 の build_structured_list が作る
(作り方は変えない)。この部品は、画面に渡す形にすることと、一覧の絞り込み・見せ方の状態を持つことだけをする。

- 持つ値は 5 つ: _mode(見せ方 "list"・"table")・_ops(操作のチップ)・_attention(「注意して見る」のチップ)・_category(区分のチップ)・_text(文字)。
  ほかに、文と辞書を読む先(_texts)と、一覧の材料の覚え(_cache)を持つ(値ではない)
  絞り込み(後ろの 4 つ)はメモリだけに持ち、設定・ui-state.json・保存・報告書・出力には書かない。窓が作り直す(新しい結果・クリア)。
  見せ方は窓の配置のファイル(ui-state.json)に覚える(書くのは窓。この部品は書かない)。作り直しでも見せ方は戻さない
- 一覧の材料は、結果(OutcomeView)ごとに 1 回だけ作って覚える(同じ結果なら作り直さない)
- 結果(OutcomeView か None)は、要る操作の引数で受け取る。窓・ロック・session・threading・webview は読まない
- 引数の形が違うときは BadRequest(call_errors.py)。「何も変えずに今の状態を返す」ものは、変えなかったことを戻り値で伝える
- 件の単位は、REQ-408 の件(行の番号の並び rows を持つ)。隠す・絞るのも件の単位で、件の行が 1 つでも「同じ変更」で隠れたら、その件を隠す

絞り込みの決まり(画面の見え方のためだけ。比較の結果・差分の数・AI に送る文の作り方は変えない):
- 操作のチップ(追加・変更・削除)は、押した操作のどれかに当たる件(何も押していなければ全部)。まとめた件の操作は、件の行の操作で決める
  (全部追加なら追加、全部削除なら削除、それ以外は変更)
- 「注意して見る」のチップは、押したときだけ、注意して見る件に絞る。区分のチップは 1 つだけ選べる(無ければ「すべて」)
- 操作・注意・区分・文字は「かつ」で重ねて効く
- 文字は、一覧の文と、詳細の項目の名前・変更前・変更後を、大文字小文字を区別せずに探す(単純比較の文字の絞り込みと同じ casefold)。式ではない
"""

from __future__ import annotations

from collections.abc import Collection, Sequence
from types import ModuleType
from typing import Any

import driftpilot.messages as _messages
from driftpilot.gui_web.call_errors import BadRequest
from driftpilot.screen_model.column_filters import RAW_TEXT_MAX
from driftpilot.screen_model.model import OutcomeView
from driftpilot.screen_model.same_changes import SameKey, same_change_key
from driftpilot.screen_model.structured_list import (
    OP_ADDED,
    OP_CHANGED,
    OP_GROUPED,
    OP_REMOVED,
    ListItem,
    StructuredList,
    build_structured_list,
)
from driftpilot.ui_state import STRUCTURED_VIEW_LIST, STRUCTURED_VIEWS

# 操作のチップの鍵(表示の順)
OPS = (OP_ADDED, OP_CHANGED, OP_REMOVED)
# 文字で絞る欄の長さの上限(単純比較の「文字で絞る」と同じ)
TEXT_MAX = RAW_TEXT_MAX


class _Prepared:
    """結果ごとに 1 回だけ作る、一覧の材料と、絞り込みに使う件ごとの値。"""

    def __init__(self, view: OutcomeView, texts: ModuleType) -> None:
        self.texts = texts
        outcome = view.source
        self.list: StructuredList = build_structured_list(outcome, texts) if outcome is not None else StructuredList((), ())
        rows = view.structured_rows
        # 件の操作(まとめた件・入れ替えの件も、行の操作で追加・変更・削除のどれかに決める)
        self.base_ops: tuple[str, ...] = tuple(self._base_op(item, rows) for item in self.list.items)
        # 件ごとの、文字で探す文(casefold したもの。文と詳細の項目の名前・変更前・変更後)
        self.haystacks: tuple[str, ...] = tuple(self._haystack(item) for item in self.list.items)
        # 件ごとの、行の「同じ変更」の鍵の集まり(詳細の「同じ変更を隠す・だけ表示」が使う)
        self.keys: tuple[frozenset[SameKey], ...] = tuple(
            frozenset(same_change_key(rows[r]) for r in item.rows) for item in self.list.items
        )

    @staticmethod
    def _base_op(item: ListItem, rows: Sequence[Any]) -> str:
        ops = {rows[r].op_key for r in item.rows}
        if ops == {OP_ADDED}:
            return OP_ADDED
        if ops == {OP_REMOVED}:
            return OP_REMOVED
        return OP_CHANGED

    @staticmethod
    def _haystack(item: ListItem) -> str:
        parts = [item.title]
        for prop in item.props:
            parts.extend((prop.item, prop.before, prop.after))
        return "\n".join(parts).casefold()


class StructuredListView:
    """構造化比較のタブの「一覧と詳細」の見せ方と絞り込みの値と処理。"""

    def __init__(self, mode: str = STRUCTURED_VIEW_LIST, texts: ModuleType | None = None) -> None:
        self._mode: str = mode if mode in STRUCTURED_VIEWS else STRUCTURED_VIEW_LIST
        # 絞り込み(メモリだけ。新しい結果・クリアで消える)
        self._ops: frozenset[str] = frozenset()
        self._attention: bool = False
        self._category: str | None = None
        self._text: str = ""
        # 文と辞書を読む先(既定は今の言語の driftpilot.messages。テストは messages_en を渡して英語を確かめる)
        self._texts: ModuleType = texts or _messages
        self._cache: tuple[OutcomeView, _Prepared] | None = None

    def _state(self) -> tuple[Any, ...]:
        return (self._mode, self._ops, self._attention, self._category, self._text)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, StructuredListView):
            return NotImplemented
        return self._state() == other._state()

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return (
            f"StructuredListView(mode={self._mode!r}, ops={set(self._ops)!r}, attention={self._attention!r}, "
            f"category={self._category!r}, text={self._text!r})"
        )

    # --- 見せ方 ---

    @property
    def mode(self) -> str:
        return self._mode

    def is_list(self) -> bool:
        """構造化比較のタブを一覧と詳細で出しているか。"""
        return self._mode == STRUCTURED_VIEW_LIST

    def set_mode(self, value: Any) -> bool:
        """見せ方を変える。変わったら True(窓は ui-state.json に書き、答えの対象のカテゴリを合わせる)。値が違えば BadRequest。"""
        if not isinstance(value, str) or value not in STRUCTURED_VIEWS:
            raise BadRequest
        if value == self._mode:
            return False
        self._mode = value
        return True

    # --- 材料 ---

    def _prepared(self, view: OutcomeView) -> _Prepared:
        if self._cache is None or self._cache[0] is not view:
            self._cache = (view, _Prepared(view, self._texts))
        return self._cache[1]

    def payload(self, view: OutcomeView | None) -> dict[str, Any]:
        """result の structured_list(件・組・チップ)。結果が無い・構造化比較の行が無いときは、件も組もチップも空。

        items: 1 件は rows(構造化比較の行の番号)・op_key・base_op(added・changed・removed)・attention・title・where・members・
        category_key・props([{item, before, after, changed}])・same_count(まとめた件の対象の数。まとめた件でなければ 0)。
        groups: [{key, label, items(items の番号)}]。chips: {ops: [{key, label}], attention: {label} か None, categories: [{key, label}], all: 「すべて N」の文(N は件の数)}。
        操作・区分のチップは、2 種類以上あるときだけ入れる(1 種類以下は空。今の表のカテゴリのチップと同じ)。
        """
        empty: dict[str, Any] = {"items": [], "groups": [], "chips": {"ops": [], "attention": None, "categories": [], "all": ""}}
        if view is None or view.source is None:
            return empty
        prepared = self._prepared(view)
        listing = prepared.list
        if not listing.items:
            return empty
        items = [
            {
                "rows": list(item.rows),
                "op_key": item.op_key,
                "base_op": prepared.base_ops[i],
                "attention": item.attention,
                "title": item.title,
                "where": item.where,
                "members": list(item.members),
                "category_key": item.category_key,
                "props": [
                    {"item": p.item, "before": p.before, "after": p.after, "changed": p.changed} for p in item.props
                ],
                "same_count": len(item.members) if item.op_key == OP_GROUPED else 0,
            }
            for i, item in enumerate(listing.items)
        ]
        groups = [{"key": g.key, "label": g.label, "items": list(g.items)} for g in listing.groups]
        return {"items": items, "groups": groups, "chips": self._chips(prepared)}

    def _chips(self, prepared: _Prepared) -> dict[str, Any]:
        texts = prepared.texts
        items = prepared.list.items
        op_counts = {op: sum(1 for base in prepared.base_ops if base == op) for op in OPS}
        kinds = [op for op in OPS if op_counts[op] > 0]
        ops = [{"key": op, "label": texts.structured_list_op_chip(op, op_counts[op])} for op in kinds] if len(kinds) >= 2 else []
        attention_count = sum(1 for item in items if item.attention)
        attention = {"label": texts.structured_list_attention_chip(attention_count)} if attention_count > 0 else None
        category_counts: dict[str, int] = {}
        for item in items:
            category_counts[item.category_key] = category_counts.get(item.category_key, 0) + 1
        names = texts.STRUCTURED_CATEGORY_NAMES
        ordered = sorted(category_counts.items(), key=lambda pair: (-pair[1], pair[0]))
        categories = (
            [{"key": key, "label": texts.structured_list_category_chip(names.get(key, key), count)} for key, count in ordered]
            if len(ordered) >= 2
            else []
        )
        return {"ops": ops, "attention": attention, "categories": categories, "all": texts.compare_filter_all(len(items))}

    # --- 絞り込み ---

    def reset(self) -> None:
        """一覧の絞り込み(操作・注意・区分・文字)を全部戻す(新しい結果・クリア・別の組)。見せ方は戻さない。"""
        self._ops = frozenset()
        self._attention = False
        self._category = None
        self._text = ""

    def filtering(self) -> bool:
        return bool(self._ops) or self._attention or self._category is not None or self._text != ""

    def set_filters(self, view: OutcomeView | None, ops: Any, attention: Any, category: Any, text: Any) -> bool:
        """一覧の絞り込みを変える。変えたら True。

        ops は操作の鍵(added・changed・removed)の一覧、attention は真偽値、category は区分の鍵か None、text は文字。
        ops・attention・category の型や値が違えば BadRequest。文字が文字でない・200 字を超える・結果が無い・
        今の一覧に無い区分のときは、何も変えず False(誤りの知らせは出さない)。
        """
        if not isinstance(ops, (list, tuple)) or any(not isinstance(op, str) or op not in OPS for op in ops):
            raise BadRequest
        if not isinstance(attention, bool):
            raise BadRequest
        if category is not None and not isinstance(category, str):
            raise BadRequest
        if not isinstance(text, str) or len(text) > TEXT_MAX:
            return False
        if view is None or view.source is None:
            return False
        if category is not None and category not in {item.category_key for item in self._prepared(view).list.items}:
            return False
        before = self._state()
        self._ops = frozenset(ops)
        self._attention = attention
        self._category = category
        self._text = "" if text.strip() == "" else text
        return self._state() != before

    def category(self) -> str | None:
        """区分のチップで選んでいる区分(選んでいなければ None)。表示中の差分への質問の対象のカテゴリになる。"""
        return self._category

    def _hidden_by_filters(self, prepared: _Prepared) -> set[int]:
        needle = self._text.casefold()
        hidden: set[int] = set()
        for i, item in enumerate(prepared.list.items):
            if (
                (self._ops and prepared.base_ops[i] not in self._ops)
                or (self._attention and not item.attention)
                or (self._category is not None and item.category_key != self._category)
                or (needle != "" and needle not in prepared.haystacks[i])
            ):
                hidden.add(i)
        return hidden

    def _hidden(self, prepared: _Prepared, same_hidden: Collection[int]) -> set[int]:
        hidden = self._hidden_by_filters(prepared)
        if same_hidden:
            same = set(same_hidden)
            hidden.update(i for i, item in enumerate(prepared.list.items) if any(r in same for r in item.rows))
        return hidden

    def view_state(
        self, view: OutcomeView | None, rows_revision: int, same_hidden: Collection[int], only: bool
    ) -> dict[str, Any]:
        """view の structured_list。{rows_revision, mode, ops, attention, category, text, filtering, hidden, only, count_text}。

        hidden は一覧から隠す件の番号(payload の items の番号。昇順): チップ・文字・同じ変更のどれかで隠れる件。隠していなければ空。
        same_hidden は同じ変更で隠している構造化比較の行の番号、only は「同じ変更だけ表示」をしているか(どちらも table_filters が持つ)。
        count_text は絞り込み中(チップか文字)の「N 件中 M 件を表示」。絞っていなければ None。
        """
        hidden: set[int] = set()
        count_text: str | None = None
        if view is not None and view.source is not None and (self.filtering() or same_hidden):
            prepared = self._prepared(view)
            hidden = self._hidden(prepared, same_hidden)
            if self.filtering():
                total = len(prepared.list.items)
                count_text = prepared.texts.structured_list_shown(total - len(self._hidden_by_filters(prepared)), total)
        return {
            "rows_revision": rows_revision,
            "mode": self._mode,
            "ops": [op for op in OPS if op in self._ops],
            "attention": self._attention,
            "category": self._category,
            "text": self._text,
            "filtering": self.filtering(),
            "hidden": sorted(hidden),
            "only": only,
            "count_text": count_text,
        }

    def skip_rows(self, view: OutcomeView | None, same_hidden: Collection[int]) -> set[int]:
        """表示中の差分への質問で送らない構造化比較の行の番号。一覧で見えている件の行以外の全部(隠れた件の行)。"""
        if view is None or view.source is None:
            return set()
        prepared = self._prepared(view)
        hidden = self._hidden(prepared, same_hidden)
        skipped: set[int] = set()
        for i in hidden:
            skipped.update(prepared.list.items[i].rows)
        return skipped

    # --- 同じ変更(詳細の 2 つのボタン) ---

    def item_keys(self, view: OutcomeView | None, index: Any) -> frozenset[SameKey] | None:
        """件の行の「同じ変更」の鍵の集まり。押せない(結果が無い・番号が範囲の外・まとめた件でない)ときは None。型が違えば BadRequest。

        押せるのは、同じ鍵の組を持つ件が 2 件以上あるとき(まとめた件)だけ。だけ表示の間に押せないのは table_filters が決める。
        """
        if not isinstance(index, int) or isinstance(index, bool):
            raise BadRequest
        if view is None or view.source is None:
            return None
        prepared = self._prepared(view)
        if not 0 <= index < len(prepared.list.items):
            return None
        if prepared.list.items[index].op_key != OP_GROUPED:
            return None
        return prepared.keys[index]
