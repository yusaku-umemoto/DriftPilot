"""構造化比較の表の「同じ変更」(REQ-389 / ADR-0255)。

相手の名前(インターフェース名・オブジェクト名など)だけが違う、同じ内容の変更の行を、鍵でまとめる。
鍵は Python で決め、窓には行の番号の組・件数だけを渡す(窓の JS は鍵を作らない)。見せ方だけの決まりで、
行の作り方・並び・件数・保存・報告書は変えない。
"""

from __future__ import annotations

from collections import Counter
from collections.abc import Collection, Sequence

from driftpilot.screen_model.model import RawRow, StructuredRow

# 項目の道すじの区切り(model._structured_rows が " > " でつなぐ)
_PATH_SEP = " > "

SameKey = tuple[str, str, str, str, str]
# 「同じ変更だけ表示」で残す鍵。1 つ(表の右クリック)か、鍵の集まり(一覧と詳細の 1 件の行の鍵。REQ-409)。None は「だけ表示」でない
OnlyKeys = SameKey | Collection[SameKey] | None


def only_key_set(only: OnlyKeys) -> frozenset[SameKey] | None:
    """「だけ表示」で残す鍵を、鍵の集まりにそろえる。鍵 1 つ(文字の 5 つ組)は 1 つの集まり、None は None。"""
    if only is None:
        return None
    if isinstance(only, tuple) and all(isinstance(part, str) for part in only):
        return frozenset({only})  # type: ignore[arg-type]
    return frozenset(only)  # type: ignore[arg-type]


def _path_without_name(item: str) -> str:
    """項目の道すじから相手の名前の段を除いた形。3 段以上なら葉の 1 つ前の段を除き、2 段以下はそのまま。

    `fortinet > interfaces > port1 > allowaccess` → `fortinet > interfaces > allowaccess`。
    """
    parts = item.split(_PATH_SEP)
    if len(parts) >= 3:
        del parts[-2]
    return _PATH_SEP.join(parts)


def same_change_key(row: StructuredRow) -> SameKey:
    """行の「同じ変更」の鍵。鍵が同じ行どうしが同じ変更。

    入れるもの: 操作の鍵(op_key)・カテゴリ・変更前の値・変更後の値・相手の名前を除いた項目の道すじ。
    対象の列(target)は入れない。show を表で比べた結果の行も同じ決まり(項目は列の名前を並べた 1 段なのでそのまま)。
    """
    return (row.op_key, row.category, row.before, row.after, _path_without_name(row.item))


def same_change_keys(rows: Sequence[StructuredRow]) -> list[SameKey]:
    """行ごとの鍵(rows と同じ数・同じ順)。"""
    return [same_change_key(row) for row in rows]


def same_change_counts(rows: Sequence[StructuredRow]) -> list[int]:
    """行ごとの、同じ鍵の行の数 N(rows と同じ数・同じ順)。カテゴリの絞り込みにはかかわらない。"""
    keys = same_change_keys(rows)
    counts = Counter(keys)
    return [counts[key] for key in keys]


def same_hidden_rows(rows: Sequence[StructuredRow], hidden_keys: Collection[SameKey], only_key: OnlyKeys) -> list[int]:
    """隠す行の番号(昇順)。だけ表示のときは、残す鍵(1 つか集まり)ではない行の全部。何も隠していなければ空。"""
    keys = same_change_keys(rows)
    only = only_key_set(only_key)
    if only is not None:
        return [i for i, key in enumerate(keys) if key not in only]
    return [i for i, key in enumerate(keys) if key in hidden_keys]


def same_counts_of(rows: Sequence[StructuredRow], hidden_keys: Collection[SameKey], only_key: OnlyKeys) -> tuple[int, int]:
    """表の上の文に入れる数 (件数, 種類の数)。

    隠したときは (隠した行の数, 隠した鍵の種類の数)。だけ表示のときは (残す行の数, 1)。何も隠していなければ (0, 0)。
    件数は行の数のまま(一覧と詳細の「まとめた件の対象の数」ではない。REQ-409)。
    """
    keys = same_change_keys(rows)
    only = only_key_set(only_key)
    if only is not None:
        return sum(1 for key in keys if key in only), 1
    present = {key for key in keys if key in hidden_keys}
    return sum(1 for key in keys if key in present), len(present)


# --- 単純比較の表の「同じ変更」(REQ-443 / ADR-0292)。構造化比較の鍵とは別に持つ ---

# (印, 変更前の行の文字の strip(), 変更後の行の文字の strip())
RawSameKey = tuple[str, str, str]
_RAW_KEYED_MARKS = ("-", "+", "~")


def raw_same_key(row: RawRow) -> RawSameKey | None:
    """単純比較の表の行の「同じ変更」の鍵。印が - + ~ の行だけに作り、ほかの行(移動 < >・変わらない・無視 x・同じとみなした =)は None。

    入れるもの: 印・変更前の行の文字の strip()・変更後の行の文字の strip()。片側だけの行は、行番号の無い側を空として入れる。
    """
    if row.mark not in _RAW_KEYED_MARKS:
        return None
    before = row.before_text.strip() if row.before_no is not None else ""
    after = row.after_text.strip() if row.after_no is not None else ""
    return (row.mark, before, after)


def raw_same_keys(rows: Sequence[RawRow]) -> list[RawSameKey | None]:
    """行ごとの鍵(rows と同じ数・同じ順。鍵の無い行は None)。"""
    return [raw_same_key(row) for row in rows]


def raw_same_counts(rows: Sequence[RawRow]) -> list[int]:
    """行ごとの、同じ鍵の行の数 N(rows と同じ数・同じ順。鍵の無い行は 0)。印の列・文字の絞り込みにはかかわらない。"""
    keys = raw_same_keys(rows)
    counts = Counter(key for key in keys if key is not None)
    return [0 if key is None else counts[key] for key in keys]


def raw_same_hidden_rows(
    rows: Sequence[RawRow], hidden_keys: Collection[RawSameKey], only_key: RawSameKey | None
) -> list[int]:
    """隠す行の番号(昇順)。だけ表示のときは、その鍵ではない行の全部(変わらない行も)。何も隠していなければ空。"""
    keys = raw_same_keys(rows)
    if only_key is not None:
        return [i for i, key in enumerate(keys) if key != only_key]
    return [i for i, key in enumerate(keys) if key is not None and key in hidden_keys]


def raw_same_counts_of(
    rows: Sequence[RawRow], hidden_keys: Collection[RawSameKey], only_key: RawSameKey | None
) -> tuple[int, int]:
    """表の上の文に入れる数 (件数, 種類の数)。隠したときは (隠した行の数, 隠した鍵の種類の数)。だけ表示のときは (残す行の数, 1)。何も隠していなければ (0, 0)。"""
    keys = raw_same_keys(rows)
    if only_key is not None:
        return sum(1 for key in keys if key == only_key), 1
    present = {key for key in keys if key is not None and key in hidden_keys}
    return sum(1 for key in keys if key in present), len(present)
