"""2つの config の structured 比較と、その安全網(ADR-0007・ADR-0009)。"""

from collections import Counter

from hier_config import HConfig
from hier_config.exceptions import DuplicateChildError

from driftpilot.config_parser import (
    IR,
    FlatTree,
    align_interface_names,
    field_conflicts,
    parse_config_with_tree,
    top_level_merged_lines,
)
from driftpilot.config_parser.tree import duplicate_path
from driftpilot.diff_engine.compare import compare
from driftpilot.diff_engine.normalization import NormalizationRule, builtin_rules, load_rules
from driftpilot.diff_engine.raw import RawCompareResult, compare_raw
from driftpilot.diff_engine.safety import (
    changed_tree_lines,
    check_empty_categories,
    check_tree_mismatch,
    tree_unified_diff,
)
from driftpilot.diff_engine.secret_values import secret_value_diffs
from driftpilot.diff_engine.show import ShowCompareResult, compare_show
from driftpilot.diff_engine.types import CompareResult, Diff, DuplicateLineError, SafetyWarning, Side

__all__ = [
    "CompareResult",
    "Diff",
    "DuplicateLineError",
    "NormalizationRule",
    "RawCompareResult",
    "SafetyWarning",
    "ShowCompareResult",
    "builtin_rules",
    "compare",
    "compare_configs",
    "compare_raw",
    "compare_show",
    "load_rules",
]


def compare_configs(before_text: str, after_text: str, platform: str | None = None) -> CompareResult:
    """config テキスト2つを structured 比較し、差分・未解釈行数・警告をまとめて返す。

    platform は既定でないパーサーの系統(fujitsu_sir・fortinet など。config_parser/platforms.py)。省略は A型。
    機種の正規化ルール(ENC の値など)はここでは当てない。当てた本文を渡すのは core の役目(REQ-22 §3b)。
    A型の木にできない重複(ルート直下など)は DuplicateLineError(REQ-26 §B-2)。
    """
    before_ir, before_tree = _parse_side(before_text, platform, "before")
    after_ir, after_tree = _parse_side(after_text, platform, "after")
    # 片方だけが Cisco の決まった短縮の名前(`Gi0/1` と `GigabitEthernet0/1`)は、正式な名前にそろえて比べ、知らせる
    # (2026-12-09 のバグの調べの直し)。ツリー差分との突き合わせは、名前の行の違いを説明できるそろえる前の差分で行う
    aligned_before, aligned_after, before_renames, after_renames = align_interface_names(before_ir, after_ir, platform)
    diffs = compare(aligned_before, aligned_after)
    tree_diffs = compare(before_ir, after_ir) if before_renames or after_renames else diffs
    # 木の差分とその変わった行は、ここで 1 回だけ作り、伏せる値の差分と安全網3の両方に渡す(同じ2本の木で同じ結果になるため)
    tree_diff = tree_unified_diff(before_tree, after_tree)
    changed = changed_tree_lines(before_tree, after_tree, tree_diff=tree_diff)
    # 伏せる値だけが変わった行(IR は値を持たない)も差分にする(ADR-0269)。木の差分との突き合わせでも説明できる行にする
    secrets = secret_value_diffs(changed, diffs)
    if secrets:
        diffs, tree_diffs = [*diffs, *secrets], [*tree_diffs, *secrets]
    warnings = [
        *_alias_warnings(before_renames, "before"),
        *_alias_warnings(after_renames, "after"),
        *_merged_warnings(before_text, platform, "before"),
        *_merged_warnings(after_text, platform, "after"),
        *_duplicate_warnings(before_tree, "before"),
        *_duplicate_warnings(after_tree, "after"),
        *_conflict_warnings(before_text, platform, "before"),
        *_conflict_warnings(after_text, platform, "after"),
        *check_empty_categories(before_tree, before_ir, "before"),
        *check_empty_categories(after_tree, after_ir, "after"),
        *check_tree_mismatch(before_tree, after_tree, tree_diffs, tree_diff=tree_diff, changed=changed),
    ]
    return CompareResult(
        diffs=diffs,
        unparsed_counts={"before": len(before_ir["unparsed"]), "after": len(after_ir["unparsed"])},
        warnings=warnings,
    )


def _parse_side(text: str, platform: str | None, side: Side) -> tuple[IR, HConfig | FlatTree]:
    """1つの側を IR と木にする。ライブラリの重複の例外は、場所と行番号を持つ DuplicateLineError にして投げ直す。"""
    try:
        return parse_config_with_tree(text, platform)
    except DuplicateChildError as exc:
        path = duplicate_path(exc)
        if path is None:
            raise DuplicateLineError(side, (), None, ()) from exc
        scope, line = path[:-1], path[-1]
        raise DuplicateLineError(side, scope, line, _duplicate_line_numbers(text, scope, line)) from exc


def _duplicate_line_numbers(text: str, scope: tuple[str, ...], line: str) -> tuple[int, ...]:
    """重複した行の行番号(区間の本文の1始まり)。同じ枝の同じ本文の行が2つ以上見つかったときだけ返し、それ以外は空。

    失敗の文面に添えるためだけに使う(REQ-26 §B-2)。警告の行番号には使わない(ADR-0030 決定5)。
    字下げで親をたどり、親の並び(空白をまとめた本文)が scope と完全に同じ行だけを数える。前処理は真似ないので、
    前処理で消える行が間に挟まると親の並びが合わずに数えないことがある。そのときは2つに届かず、行番号を省く。
    """
    numbers: list[int] = []
    parents: list[tuple[int, str]] = []  # (字下げの幅, 空白をまとめた本文)
    for number, raw in enumerate(text.splitlines(), start=1):
        normalized = " ".join(raw.split())
        if not normalized:
            continue
        indent = len(raw) - len(raw.lstrip())
        while parents and parents[-1][0] >= indent:
            parents.pop()
        if normalized == line and tuple(t for _, t in parents) == scope:
            numbers.append(number)
        parents.append((indent, normalized))
    return tuple(numbers) if len(numbers) >= 2 else ()


def _alias_warnings(renames: dict[str, str], side: Side) -> list[SafetyWarning]:
    """短縮の名前を正式な名前にそろえた側ごとに 1 件。detail は組(短縮, 正式な名前)の一覧と数だけ(設定の値は含めない)。"""
    if not renames:
        return []
    pairs = [[short, full] for short, full in renames.items()]
    return [SafetyWarning(kind="interface_alias", side=side, category=None, detail={"pairs": pairs, "count": len(pairs)})]


def _merged_warnings(text: str, platform: str | None, side: Side) -> list[SafetyWarning]:
    """XR か ASA と見立てて最上位の同じ見出し・同じ行を 1 つにまとめたら、その知らせを 1 つ返す(ADR-0211 決定4、ADR-0214 決定3)。

    行番号は text(前処理の前)の 1 始まり。parse と同じ前処理(top_level_merged_lines)で求める。detail に行の中身は入れない。
    """
    lines = top_level_merged_lines(text, platform)
    if not lines:
        return []
    return [
        SafetyWarning(
            kind="top_level_merged", side=side, category=None, detail={"lines": list(lines), "count": len(lines)}
        )
    ]


def _conflict_warnings(text: str, platform: str | None, side: Side) -> list[SafetyWarning]:
    """AOS-Switch のポートの VLAN の所属・trunk の食い違い(同じ項目に違う値)を、重複の警告にする(ADR-0228 の追記、REQ-334)。

    parse と同じ読み方の記録(field_conflicts)から作る。AOS-Switch と見立てない config は空。detail は scope(`interface 13`)・
    lines(空。A型の木は元の行番号を持たない)・count(値を書いた行の数)・item(`untagged_vlan` か `channel_group`)だけで、値を含めない。
    """
    return [
        SafetyWarning(
            kind="duplicate_line",
            side=side,
            category=None,
            detail={"scope": " > ".join(c.scope), "lines": [], "count": c.count, "item": c.item},
        )
        for c in field_conflicts(text, platform)
    ]


def _duplicate_warnings(tree: HConfig | FlatTree, side: Side) -> list[SafetyWarning]:
    """木にある重複を警告にする。detail はスコープと行番号(と件数)だけ(値を含めない)。

    B型の木は記録した重複を行番号つきで返す。A型の木は組んだ木を歩き、ルートでない親の下で同じ本文の子の組ごとに
    1件出す。A型の木は元の行番号を持たないので lines は空(ADR-0030 決定5)。
    """
    if isinstance(tree, FlatTree):
        return [
            SafetyWarning(
                kind="duplicate_line",
                side=side,
                category=None,
                detail={"scope": " > ".join(d.scope) if d.scope else None, "lines": list(d.lines)},
            )
            for d in tree.warnings
        ]
    warnings: list[SafetyWarning] = []
    for parent in tree.all_children():
        counts = Counter(child.text for child in parent.children)
        for count in counts.values():
            if count >= 2:
                detail = {"scope": " > ".join(parent.path()), "lines": [], "count": count}
                warnings.append(SafetyWarning(kind="duplicate_line", side=side, category=None, detail=detail))
    return warnings
