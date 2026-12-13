"""構造化比較の「一覧と詳細」の材料(ADR-0274 決定2〜5 / REQ-408)。

構造化比較の差分から、一覧の件(1 件 1 文)と、詳細の表の行を作る。画面(HTML・JS)は REQ-409。
比較の結果・差分の数・AI に送る文・保存・出力は変えない(見せ方の材料を作るだけ)。AI は呼ばない。

- 件の単位は ADR-0274 決定2: 同じ対象の変更は 1 件、同じ path の削除と追加が 1 つずつなら入れ替え 1 件、
  同じ変更(same_changes の鍵)が 2 件以上ならまとめた 1 件、未解釈の行は 1 件ずつ、show の表は 1 行 1 件
- 文は決まった形(messages の structured_title_*)。名前の辞書も messages にある。ir.py は読まない
  (screen_model は config の読み取りを読めない決まり。辞書にある名前で訳し、無い名前は元のまま出す)
- 辞書に無い path の段は、IP アドレス・番号・名前のような「鍵」として扱う。辞書にある項目名の直後にあれば、
  空白でつないで 1 段にする(「ネイバー 198.51.100.1」「エントリ 25」)
- 同じ入力なら、毎回同じ件・同じ並び(集合の順に頼らず、差分の順と辞書の順だけで並べる)

詳細の表の行(ListProp)の形は、変わらない項目を足せるようにしてある(changed が偽の行)。今の比較の結果には、
変わらない項目が無いので、通常の変更の件は変わった項目だけ、入れ替えの件は両方の値の全部の項目を持つ。
"""

from __future__ import annotations

from dataclasses import dataclass
from types import ModuleType
from typing import Any

import driftpilot.messages as _messages
from driftpilot.core import CompareOutcome
from driftpilot.screen_model.model import StructuredRow, _diff_value, _structured_rows
from driftpilot.screen_model.same_changes import same_change_key
from driftpilot.value_text import value_text

PATH_JOIN = " › "
# 文の中の値を切る長さ(これを超えたら 39 字と「…」。詳細の表の値は切らない)
SHORT_VALUE_LENGTH = 40
ELLIPSIS = "…"
# 追加の文の括弧に入れる項目の数
ADDED_VALUES_IN_TITLE = 3
# 名前の無い区分でも、区分の名前を対象に付けない区分(path が十分に表すため)
_NO_CATEGORY_PREFIX = ("global", "vendor_specific")
# 辞書で訳さない区分(path は元の言葉のまま)
_UNTRANSLATED = ("vendor_specific", "unparsed", "secret_values")

OP_ADDED = "added"
OP_REMOVED = "removed"
OP_CHANGED = "changed"
OP_REPLACED = "replaced"
OP_GROUPED = "grouped"

GROUP_ATTENTION = "attention"
GROUP_CHANGES = "changes"
GROUP_GROUPED = "grouped"


@dataclass(frozen=True)
class ListProp:
    """詳細の表の 1 行。changed は、変わった項目か(変わらない項目は偽)。"""

    item: str
    before: str
    after: str
    changed: bool


@dataclass(frozen=True)
class ListItem:
    """一覧の 1 件。rows は、この件がまとめた構造化比較の行(structured_rows)の番号の並び。"""

    rows: tuple[int, ...]
    op_key: str
    attention: bool
    title: str
    where: str
    props: tuple[ListProp, ...]
    members: tuple[str, ...]
    category_key: str
    target: str


@dataclass(frozen=True)
class ListGroup:
    """組。key は attention・changes・grouped。items は StructuredList.items の番号の並び。"""

    key: str
    label: str
    items: tuple[int, ...]


@dataclass(frozen=True)
class StructuredList:
    """items は画面に出す順。groups の items はその番号(組ごとに続いた範囲)。空の組は作らない。"""

    items: tuple[ListItem, ...]
    groups: tuple[ListGroup, ...]


@dataclass(frozen=True)
class _Unit:
    kind: str  # unparsed・changed・replaced・added・removed
    indexes: tuple[int, ...]


@dataclass(frozen=True)
class _Built:
    item: ListItem
    rest: str  # 違う所(名前など)を除いた文(まとめた件の文に使う)
    who: str  # まとめた件どうしで違う所(members に使う)
    key: tuple[Any, ...]  # 同じ変更の鍵(件が持つ行の same_change_key の並び)


def _is_empty(value: Any) -> bool:
    """値の無い項目(None・False・空の文字・空の一覧・空の辞書)。0 は値がある。"""
    if value is None or value is False:
        return True
    if isinstance(value, (str, list, tuple, dict, set, frozenset)):
        return len(value) == 0
    return False


def _flatten(value: Any, prefix: tuple[str, ...] = ()) -> list[tuple[tuple[str, ...], Any]]:
    """辞書を葉まで開いた (鍵の道, 値) の並び。値の無い葉は入れない。辞書でなければ (prefix, 値) の 1 つ。"""
    if isinstance(value, dict):
        out: list[tuple[tuple[str, ...], Any]] = []
        for key, inner in value.items():
            out.extend(_flatten(inner, (*prefix, str(key))))
        return out
    return [] if _is_empty(value) else [(prefix, value)]


class _Builder:
    """言語(texts)ごとの、件の作り方。"""

    def __init__(self, texts: ModuleType, rows: list[StructuredRow]) -> None:
        self.t = texts
        self.rows = rows
        self.categories: dict[str, str] = texts.STRUCTURED_CATEGORY_NAMES
        self.items: dict[str, str] = texts.STRUCTURED_ITEM_NAMES
        self.values: dict[str, dict[str, str]] = texts.STRUCTURED_VALUE_NAMES

    # --- 名前 ---

    def category_name(self, category: str) -> str:
        return self.categories.get(category, category)

    def _known(self, step: str) -> bool:
        return step in self.items

    def _item_name(self, step: str) -> str:
        return self.items.get(step, step)

    def _path_text(self, category: str, steps: tuple[Any, ...]) -> list[str]:
        """path の段を、段ごとの文字にする。辞書にある項目名の直後の鍵は、その項目名と 1 段にする。"""
        texts = [str(s) for s in steps]
        if category in _UNTRANSLATED:
            return texts
        out: list[str] = []
        for step, role in zip(texts, self._roles(category, steps), strict=True):
            if role == "key":
                out[-1] = f"{out[-1]} {step}"
            else:
                out.append(self._item_name(step))
        return out

    def _roles(self, category: str, steps: tuple[Any, ...]) -> list[str]:
        """path の段ごとの役割("item" は項目名、"key" は利用者が付けた名前・番号などの鍵)。

        名前で引く一覧の項目名(STRUCTURED_KEYED_ITEMS。banners・vrfs・users など)の直後の段は、辞書にある綴りでも鍵。
        ほかの項目名の直後に辞書に無い段があれば、それも鍵。それ以外の段は、辞書にあれば項目名、無ければ元の言葉のまま("item")。
        """
        roles: list[str] = []
        previous = ""  # "" = 前が項目名でない / "keyed" = 名前で引く一覧の項目名 / "plain" = ほかの項目名
        for raw in steps:
            step = str(raw)
            if previous == "keyed" or (previous == "plain" and not self._known(step)):
                roles.append("key")
                previous = ""
            elif self._known(step):
                roles.append("item")
                previous = "keyed" if step in _messages.STRUCTURED_KEYED_ITEMS else "plain"
            else:
                roles.append("item")
                previous = ""
        return roles

    def _translate(self, item_key: str, text: str) -> str:
        """決まった値(Literal)の名前。項目名と値で辞書を引く。無ければそのまま。"""
        return self.values.get(item_key, {}).get(text, text)

    def _short(self, text: str) -> str:
        if text == "":
            return self.t.STRUCTURED_EMPTY_VALUE
        if len(text) > SHORT_VALUE_LENGTH:
            return text[: SHORT_VALUE_LENGTH - 1] + ELLIPSIS
        return text

    def _target(self, d: Any, steps: tuple[Any, ...]) -> str:
        parts: list[str] = []
        if d["name"]:
            parts.append(str(d["name"]))
        elif d["category"] not in _NO_CATEGORY_PREFIX:
            parts.append(self.category_name(d["category"]))
        parts.extend(self._path_text(d["category"], steps))
        return PATH_JOIN.join(parts) if parts else self.category_name(d["category"])

    def _target_split(self, d: Any, steps: tuple[Any, ...], full_path: tuple[Any, ...]) -> tuple[str, str, str]:
        """(対象の全部, まとめた件どうしで違う所, 共通の道)。

        まとめた件の文は、違う所を除いた共通の道だけを使い、members は違う所を使う(same_changes の鍵が除く段と同じ決まり)。
        - 名前のある区分: 名前
        - 項目まで含めた path(full_path)が 3 段以上なら、葉の 1 つ前の段(鍵と合わせた 1 段。「エントリ 10」「ネイバー 192.0.2.1」)
        共通の道は、違う所を除いた path の段。変更の件の steps は項目を除いた形なので、full_path で何段目かを決める。
        """
        category = d["category"]
        full = self._target(d, steps)
        texts = self._path_text(category, steps)
        # 元の段ごとに、それが入っている文字(texts の番号)。鍵の段は前の項目名と 1 つにしてある
        segment_of: list[int] = []
        if category in _UNTRANSLATED:
            segment_of = list(range(len(texts)))
        else:
            for role in self._roles(category, steps):
                segment_of.append(segment_of[-1] if role == "key" else (segment_of[-1] + 1 if segment_of else 0))
        differing: int | None = None
        index = len(full_path) - 2
        if len(full_path) >= 3 and index < len(segment_of):
            differing = segment_of[index]
        who_parts = [str(d["name"])] if d["name"] else []
        if differing is not None:
            who_parts.append(texts[differing])
        common = PATH_JOIN.join(t for i, t in enumerate(texts) if i != differing)
        return full, PATH_JOIN.join(who_parts), common

    def _where(self, category: str, target: str) -> str:
        name = self.category_name(category)
        if target == name or target.startswith(name + PATH_JOIN):
            return target
        return f"{name}{PATH_JOIN}{target}" if target else name

    # --- 注意・並び ---

    @staticmethod
    def _attention(d: Any) -> bool:
        if d["category"] in _messages.STRUCTURED_ATTENTION_CATEGORIES:
            return True
        path = d["path"]
        return d["category"] == "global" and bool(path) and path[0] in _messages.STRUCTURED_ATTENTION_GLOBAL

    def _order_of(self, d: Any) -> tuple[str, ...]:
        orders = _messages.STRUCTURED_ITEM_ORDER
        for step in reversed(tuple(d["path"])):
            if f"{d['category']}/{step}" in orders:
                return orders[f"{d['category']}/{step}"]
        return orders.get(d["category"], ())

    @staticmethod
    def _sorted(leaves: list[tuple[tuple[str, ...], Any]], order: tuple[str, ...]) -> list[tuple[tuple[str, ...], Any]]:
        def rank(leaf: tuple[tuple[str, ...], Any]) -> int:
            first = leaf[0][0] if leaf[0] else ""
            return order.index(first) if first in order else len(order)

        return sorted(leaves, key=rank)  # 安定な並べ替え(同じ順位は出てきた順)

    # --- 詳細の表の行 ---

    def _leaf_prop(self, leaf: tuple[tuple[str, ...], Any], side: str) -> ListProp:
        keys, value = leaf
        label = PATH_JOIN.join(self._item_name(k) for k in keys) if keys else ""
        text = self._translate(keys[-1] if keys else "", value_text(value))
        return ListProp(label, text if side == "before" else "", text if side == "after" else "", True)

    def _leaf_text(self, leaf: tuple[tuple[str, ...], Any]) -> str:
        keys, value = leaf
        return self._translate(keys[-1] if keys else "", value_text(value))

    def _one_sided_props(self, d: Any, side: str, last_label: str) -> list[ListProp]:
        """追加・削除の詳細の表の行。辞書なら値のある項目だけ(葉まで開く)、辞書でなければ 1 行。"""
        value = d[side]
        if isinstance(value, dict):
            if d["category"] == "static_routes" and "vendor_specific" in value:
                text = _diff_value(d, side)  # 機種固有の注記つき(model と同じ)
                rest = {k: v for k, v in value.items() if k != "vendor_specific"}
                leaves = self._sorted(_flatten(rest), self._order_of(d))
                props = [self._leaf_prop(leaf, side) for leaf in leaves]
                note = text[len(value_text(rest)) :]
                return [*props, ListProp(self._item_name("vendor_specific"), note if side == "before" else "", note if side == "after" else "", True)] if note else props
            leaves = self._sorted(_flatten(value), self._order_of(d))
            return [self._leaf_prop(leaf, side) for leaf in leaves]
        text = _diff_value(d, side)
        if text == "":
            return []
        text = self._translate(last_label, text)
        return [ListProp(self._path_text(d["category"], (last_label,))[0] if last_label else "", text if side == "before" else "", text if side == "after" else "", True)]

    # --- 件 ---

    def _config_item(self, unit: _Unit, diffs: list[Any]) -> tuple[ListItem, str, str]:
        ds = [diffs[i] for i in unit.indexes]
        first = ds[0]
        category = first["category"]
        attention = any(self._attention(d) for d in ds)
        secret = category == "secret_values"
        rows = unit.indexes
        if unit.kind == "unparsed":
            return self._unparsed_item(unit, first)
        if unit.kind == OP_CHANGED:
            return self._changed_item(unit, ds, attention, secret)
        if unit.kind == OP_REPLACED:
            return self._replaced_item(unit, ds, attention, secret)
        # 追加・削除(1 件ずつ)
        d = first
        path = tuple(d["path"])
        target, who, common = self._target_split(d, path, path)
        side = "after" if unit.kind == OP_ADDED else "before"
        last = str(path[-1]) if path else ""
        props = self._one_sided_props(d, side, last)
        if unit.kind == OP_ADDED:
            if secret:
                values = ""
            elif isinstance(d[side], dict):
                shown = props[:ADDED_VALUES_IN_TITLE]
                values = self.t.STRUCTURED_JOIN.join(f"{p.item} {self._short(p.after)}" if p.item else self._short(p.after) for p in shown)
                if len(props) > ADDED_VALUES_IN_TITLE:
                    values += self.t.STRUCTURED_JOIN + ELLIPSIS
            else:
                values = self._short(props[0].after) if props else ""
            title = self.t.structured_title_added(target, values)
            rest = self.t.structured_title_added(common, values)
        else:
            ident = self._element_id(d, path)
            if ident:
                target = f"{target} {ident}"
                common = f"{common} {ident}" if common else ident
            title = self.t.structured_title_removed(target)
            rest = self.t.structured_title_removed(common)
        item = ListItem(rows, unit.kind, attention, title, self._where(category, target), tuple(props), (), category, target)
        return item, rest, who or target

    def _element_id(self, d: Any, path: tuple[Any, ...]) -> str:
        """集合として比べる一覧(NTP サーバー・SNMP のコミュニティなど)から消した要素を見分ける値。

        差分の path は一覧の名前で止まり、要素は値の中にある。path が鍵で終わる(名前で引く一覧の要素)・path が空
        (対象の名前が要素そのもの)・辞書で訳さない区分のときは要らないので空を返す。値が辞書なら項目の順の先頭の値、
        辞書でなければ値そのもの。
        """
        if not path or d["category"] in _UNTRANSLATED or self._roles(d["category"], path)[-1] == "key":
            return ""
        value = d["before"]
        if isinstance(value, dict):
            leaves = self._sorted(_flatten(value), self._order_of(d))
            text = self._leaf_text(leaves[0]) if leaves else ""
        else:
            text = _diff_value(d, "before")
        return self._short(text) if text else ""

    def _unparsed_item(self, unit: _Unit, d: Any) -> tuple[ListItem, str, str]:
        line_path = tuple(d["before"] if d["op"] == "removed" else d["after"] or d["before"] or ())
        line = str(line_path[-1]) if line_path else ""
        parents = [str(s) for s in line_path[:-1]]
        where = PATH_JOIN.join([self.category_name("unparsed"), *parents])
        op_key = d["op"] if d["op"] in (OP_ADDED, OP_REMOVED, OP_CHANGED) else OP_CHANGED
        before = line if d["op"] != "added" else ""
        after = line if d["op"] != "removed" else ""
        props = (ListProp(self.t.STRUCTURED_LINE_ITEM, before, after, True),)
        item = ListItem(unit.indexes, op_key, False, line, where, props, (), "unparsed", line)
        return item, line, line

    def _changed_split(self, d: Any) -> tuple[tuple[Any, ...], str, str]:
        """変更の差分の (対象にする path, 項目の名前, 値の名前を引く項目名)。最後の段が鍵なら 1 つ前の項目名と 1 つにする。"""
        path = tuple(d["path"])
        category = d["category"]
        if not path:
            return (), self.category_name(category), ""
        last = str(path[-1])
        if category in _UNTRANSLATED:
            return path[:-1], last, last
        if len(path) >= 2 and self._roles(category, path)[-1] == "key":
            return path[:-2], f"{self._item_name(str(path[-2]))} {last}", ""
        return path[:-1], self._item_name(last), last

    def _changed_item(self, unit: _Unit, ds: list[Any], attention: bool, secret: bool) -> tuple[ListItem, str, str]:
        first = ds[0]
        category = first["category"]
        prefix, _name, _key = self._changed_split(first)
        target, who, common = self._target_split(first, prefix, tuple(first["path"]))
        props = []
        for d in ds:
            _prefix, label, key = self._changed_split(d)
            props.append(
                ListProp(
                    label,
                    self._translate(key, _diff_value(d, "before")),
                    self._translate(key, _diff_value(d, "after")),
                    True,
                )
            )
        title, rest = self._changed_titles(target, common, props, secret)
        item = ListItem(unit.indexes, OP_CHANGED, attention, title, self._where(category, target), tuple(props), (), category, target)
        return item, rest, who or target

    def _changed_titles(self, target: str, common: str, props: list[ListProp], secret: bool) -> tuple[str, str]:
        """(1 件の文, まとめた件に使う文)。後者は、違う所(名前など)を除いた共通の道 common だけを対象にする。"""
        t = self.t
        if secret:
            if len(props) == 1:
                joined = PATH_JOIN.join(p for p in (target, props[0].item) if p)
                shared = PATH_JOIN.join(p for p in (common, props[0].item) if p)
                return t.structured_title_secret(joined), t.structured_title_secret(shared)
            more = len(props) - 1
            return t.structured_title_secret_more(target, props[0].item, more), t.structured_title_secret_more(common, props[0].item, more)
        if len(props) == 1:
            p = props[0]
            args = (p.item, self._short(p.before), self._short(p.after))
            return t.structured_title_changed(target, *args), t.structured_title_changed(common, *args)
        more = len(props) - 1
        return t.structured_title_changed_more(target, props[0].item, more), t.structured_title_changed_more(common, props[0].item, more)

    def _replaced_item(self, unit: _Unit, ds: list[Any], attention: bool, secret: bool) -> tuple[ListItem, str, str]:
        removed = next(d for d in ds if d["op"] == "removed")
        added = next(d for d in ds if d["op"] == "added")
        category = added["category"]
        path = tuple(added["path"])
        target, who, common = self._target_split(added, path, path)
        where = self._where(category, target)
        t = self.t
        if isinstance(removed["before"], dict) and isinstance(added["after"], dict):
            old = _flatten(removed["before"])
            new = _flatten(added["after"])
            old_map = {k: v for k, v in old}
            new_map = {k: v for k, v in new}
            keys = list(old_map) + [k for k in new_map if k not in old_map]
            leaves = self._sorted([(k, None) for k in keys], self._order_of(added))
            props = []
            for keys_path, _none in leaves:
                before = self._leaf_text((keys_path, old_map[keys_path])) if keys_path in old_map else ""
                after = self._leaf_text((keys_path, new_map[keys_path])) if keys_path in new_map else ""
                label = PATH_JOIN.join(self._item_name(k) for k in keys_path)
                props.append(ListProp(label, before, after, before != after))
            differing = [p for p in props if p.changed]
            if len(differing) == 1:
                before_name, after_name = differing[0].before, differing[0].after
            else:
                before_name, after_name = value_text(removed["before"]), value_text(added["after"])
        else:
            before_name, after_name = _diff_value(removed, "before"), _diff_value(added, "after")
            last = str(path[-1]) if path else ""
            props = [ListProp(self._path_text(category, (last,))[0] if last else "", before_name, after_name, before_name != after_name)]
        if secret:
            joined = PATH_JOIN.join(p for p in (target, props[0].item) if p) if len(props) == 1 else target
            shared = PATH_JOIN.join(p for p in (common, props[0].item) if p) if len(props) == 1 else common
            title, rest = t.structured_title_secret(joined), t.structured_title_secret(shared)
        else:
            args = (self._short(before_name), self._short(after_name))
            title, rest = t.structured_title_replaced(target, *args), t.structured_title_replaced(common, *args)
        item = ListItem(unit.indexes, OP_REPLACED, attention, title, where, tuple(props), (), category, target)
        return item, rest, who or target

    # --- show の表 ---

    def _show_item(self, index: int, d: Any, whole_row: str) -> tuple[ListItem, str, str]:
        t = self.t
        target = str(d["key"]) if d["key"] is not None else whole_row
        where = self._where("show", target)
        if d["op"] == "changed":
            props = [ListProp(str(col), value_text(pair[0]), value_text(pair[1]), True) for col, pair in d["fields"].items()]
            if len(props) == 1:
                args = (props[0].item, self._short(props[0].before), self._short(props[0].after))
                title, rest = t.structured_title_changed(target, *args), t.structured_title_changed("", *args)
            else:
                more = len(props) - 1
                title = t.structured_title_changed_more(target, props[0].item, more)
                rest = t.structured_title_changed_more("", props[0].item, more)
            op_key = OP_CHANGED
        else:
            side = "after" if d["op"] == "added" else "before"
            leaves = _flatten(d[side])
            props = [
                ListProp(
                    PATH_JOIN.join(keys),
                    value_text(value) if side == "before" else "",
                    value_text(value) if side == "after" else "",
                    True,
                )
                for keys, value in leaves
            ]
            if d["op"] == "added":
                shown = props[:ADDED_VALUES_IN_TITLE]
                values = t.STRUCTURED_JOIN.join(f"{p.item} {self._short(p.after)}" for p in shown)
                if len(props) > ADDED_VALUES_IN_TITLE:
                    values += t.STRUCTURED_JOIN + ELLIPSIS
                title, rest = t.structured_title_added(target, values), t.structured_title_added("", values)
                op_key = OP_ADDED
            else:
                title, rest = t.structured_title_removed(target), t.structured_title_removed("")
                op_key = OP_REMOVED
        item = ListItem((index,), op_key, False, title, where, tuple(props), (), "show", target)
        return item, rest, target


def _config_units(diffs: list[Any]) -> list[_Unit]:
    """差分を件の単位に分ける(1. 変更をまとめる 2. 削除と追加の対を入れ替えにする)。件は最初の行の順。"""
    changed_at: dict[tuple[Any, ...], int] = {}
    sides: dict[tuple[Any, ...], dict[str, list[int]]] = {}
    for i, d in enumerate(diffs):
        if d["category"] == "unparsed" or d["op"] == "changed":
            continue
        sides.setdefault((d["category"], d["name"], tuple(d["path"])), {"removed": [], "added": []})[d["op"]].append(i)
    units: list[list[Any]] = []  # [kind, [indexes]]
    done: set[int] = set()
    for i, d in enumerate(diffs):
        if i in done:
            continue
        if d["category"] == "unparsed":
            units.append(["unparsed", [i]])
        elif d["op"] == "changed":
            key = (d["category"], d["name"], tuple(d["path"])[:-1])
            if key in changed_at:
                units[changed_at[key]][1].append(i)
            else:
                changed_at[key] = len(units)
                units.append([OP_CHANGED, [i]])
        else:
            pair = sides[(d["category"], d["name"], tuple(d["path"]))]
            if len(pair["removed"]) == 1 and len(pair["added"]) == 1:
                indexes = sorted([pair["removed"][0], pair["added"][0]])
                done.update(indexes)
                units.append([OP_REPLACED, indexes])
            else:
                units.append([d["op"], [i]])
    return [_Unit(kind, tuple(indexes)) for kind, indexes in units]


def build_structured_list(outcome: CompareOutcome, texts: ModuleType | None = None) -> StructuredList:
    """構造化比較の結果から、一覧の件と組を作る。structured も show も無ければ件は 0。

    texts は文と辞書を読む先(既定は今の言語の driftpilot.messages。テストは messages_en を渡して英語を確かめる)。
    """
    texts = texts or _messages
    rows = _structured_rows(outcome)
    if not rows:
        return StructuredList((), ())
    builder = _Builder(texts, rows)
    built: list[_Built] = []
    if outcome.show is not None:
        for i, d in enumerate(outcome.show.diffs):
            item, rest, who = builder._show_item(i, d, texts.SM_WHOLE_ROW)
            built.append(_Built(item, rest, who, tuple(same_change_key(rows[r]) for r in item.rows)))
    else:
        diffs = outcome.structured.diffs  # type: ignore[union-attr]  # rows があれば structured がある
        for unit in _config_units(diffs):
            item, rest, who = builder._config_item(unit, diffs)
            built.append(_Built(item, rest, who, tuple(same_change_key(rows[r]) for r in item.rows)))
    built = _merge_same(built, builder)
    return _arrange(built, texts)


def _merge_same(built: list[_Built], builder: _Builder) -> list[_Built]:
    """同じ変更の鍵の件が 2 件以上なら、最初の件の位置に「まとめた」1 件にする。"""
    positions: dict[tuple[Any, ...], list[int]] = {}
    for position, b in enumerate(built):
        positions.setdefault(b.key, []).append(position)
    out: list[_Built] = []
    merged: set[int] = set()
    for position, b in enumerate(built):
        if position in merged:
            continue
        same = positions[b.key]
        if len(same) < 2:
            out.append(b)
            continue
        merged.update(same)
        members = [built[p] for p in same]
        first = b.item
        rows = tuple(r for m in members for r in m.item.rows)
        names = tuple(m.who for m in members)
        title = builder.t.structured_title_grouped(len(members), builder.category_name(first.category_key), b.rest)
        item = ListItem(
            rows,
            OP_GROUPED,
            first.attention,
            title,
            builder.category_name(first.category_key),
            first.props,
            names,
            first.category_key,
            "",
        )
        out.append(_Built(item, b.rest, b.who, b.key))
    return out


def _arrange(built: list[_Built], texts: ModuleType) -> StructuredList:
    """組に分け、組の中を区分の順(辞書の順)→最初の行の番号で並べる。空の組は作らない。"""
    order = _messages.STRUCTURED_CATEGORY_ORDER

    def sort_key(item: ListItem) -> tuple[int, int]:
        rank = order.index(item.category_key) if item.category_key in order else len(order)
        return rank, min(item.rows)

    buckets: dict[str, list[ListItem]] = {GROUP_ATTENTION: [], GROUP_CHANGES: [], GROUP_GROUPED: []}
    for b in built:
        item = b.item
        if item.attention:
            buckets[GROUP_ATTENTION].append(item)
        elif item.op_key == OP_GROUPED:
            buckets[GROUP_GROUPED].append(item)
        else:
            buckets[GROUP_CHANGES].append(item)
    labels = {
        GROUP_ATTENTION: texts.STRUCTURED_GROUP_ATTENTION,
        GROUP_CHANGES: texts.STRUCTURED_GROUP_CHANGES,
        GROUP_GROUPED: texts.STRUCTURED_GROUP_GROUPED,
    }
    items: list[ListItem] = []
    groups: list[ListGroup] = []
    for key in (GROUP_ATTENTION, GROUP_CHANGES, GROUP_GROUPED):
        members = sorted(buckets[key], key=sort_key)
        if not members:
            continue
        start = len(items)
        items.extend(members)
        groups.append(ListGroup(key, labels[key], tuple(range(start, len(items)))))
    return StructuredList(tuple(items), tuple(groups))
