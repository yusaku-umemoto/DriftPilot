"""被覆率レポートの出力(text / json)。主はファイル単位の数字で、合計は参考値として後ろに出す。

B型(platform あり)のときだけ、json に platform とファイルごとの duplicates を足す。A型の出力は変えない。
fortinet のときだけ、専用に読めた割合(text は参考値の次の1行、json は fortinet_dedicated)と、
汎用の形の行が多いブロックの上位(json の fortinet_generic_blocks だけ)を足す(REQ-190、ADR-0139 決定1)。
"""

import json
from typing import Any

from driftpilot.compare_parts import config_parser_first
from driftpilot import i18n
from driftpilot.coverage_report.measure import (
    OUT_OF_SCOPE_RATIO,
    CoverageReport,
    FileResult,
    Group,
)

DEFAULT_TOP = 30
DEFAULT_FILES = 50

# 見出しと表の列の名前(開発者向けの出力なので、説明の文は日本語のまま残す。REQ-258 §3)。
# 言語に合わせて読み込むときに 1 回だけ選ぶ(messages は読まない決まりのため、ここに持つ)
_TEXTS_JA = {
    "exposure_normal": "通常版",
    "exposure_exposed": "既定値込み版",
    "exposure_unknown": "判定不能",
    "title": "被覆率レポート(config パーサー)  畳み込み規則: {fold_version}",
    "parser": "  パーサー: {platform}({kind})",
    "kind_flat": "平坦 config",
    "group_heading": "== {label} ({exposure}): {files} ファイル",
    "group_failed": "(うち解析失敗 {failed})",
    "files_heading": "-- ファイル単位(主)。解釈済み率の低い順 --",
    "column_duplicates": "重複",
    "column_failed": "失敗",
    "total_heading": "-- 参考値: ファイル群の合計(機種が混ざるため、この数字で次の実装を決めない) --",
    "total_line": "  解釈済み {interpreted} / 全 {total} 行 ({ratio})",
    "category_heading": "-- カテゴリ別(解釈済み行数) --",
    "none": "  なし",
    "uninterpreted": "未解釈",
    "pattern_heading": "-- パターン別ヒット数(!! は一度も当たっていないパターン) --",
    "shape_heading": "-- 未解釈行の形 上位{top} (規則 {fold_version}。scope は親の粗いラベル) --",
    "others": "  その他: {lines} 行({kinds} 種)",
}
_TEXTS_EN = {
    "exposure_normal": "Normal version",
    "exposure_exposed": "Version with defaults",
    "exposure_unknown": "Undetermined",
    "title": "Coverage report (config parser)  Folding rule: {fold_version}",
    "parser": "  Parser: {platform} ({kind})",
    "kind_flat": "flat config",
    "group_heading": "== {label} ({exposure}): {files} files",
    "group_failed": " ({failed} failed to parse)",
    "files_heading": "-- Per file (main). Lowest interpreted ratio first --",
    "column_duplicates": "duplicates",
    "column_failed": "failed",
    "total_heading": "-- Reference: total of all files (platforms are mixed, so do not decide the next work from this number) --",
    "total_line": "  Interpreted {interpreted} / total {total} lines ({ratio})",
    "category_heading": "-- By category (interpreted lines) --",
    "none": "  none",
    "uninterpreted": "uninterpreted",
    "pattern_heading": "-- Hits per pattern (!! marks a pattern that never matched) --",
    "shape_heading": "-- Top {top} shapes of uninterpreted lines (rule {fold_version}; scope is the coarse label of the parent) --",
    "others": "  Others: {lines} lines ({kinds} kinds)",
}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)
EXPOSURE_LABELS = {"normal": _T["exposure_normal"], "exposed": _T["exposure_exposed"], "unknown": _T["exposure_unknown"]}


def _pct(part: int, whole: int) -> str:
    return f"{part / whole:.1%}" if whole else "-"


def _top_shapes(group: Group, top: int) -> tuple[list[tuple[str, str, int]], int, int]:
    """上位 top 件の (scope, 形, 件数) と、残り(その他)の行数・形の種類数を返す。"""
    ranked = sorted(group.shapes.items(), key=lambda kv: (-kv[1], kv[0]))
    head = [(scope, shape, count) for (scope, shape), count in ranked[:top]]
    rest = ranked[top:]
    return head, sum(count for _, count in rest), len(rest)


def _fgt_ratio(group: Group) -> float:
    """FortiGate の専用に読めた割合。分母(既定の表を除いた行)が 0 なら 0.0。"""
    return group.fgt_dedicated / group.fgt_base if group.fgt_base else 0.0


def _fgt_text_line(group: Group) -> str:
    return (
        f"  FortiGate の専用に読めた割合(既定の表を除く): {group.fgt_dedicated} / {group.fgt_base} 行"
        f" ({_fgt_ratio(group):.1%})"
    )


def _fgt_generic_blocks(group: Group, top: int) -> list[dict[str, Any]]:
    """汎用の形の行が多いブロックの上位 top 件。同じ数なら名前の順。既定の表のブロックは数えた時点で除いてある。"""
    ranked = sorted(group.fgt_generic_blocks.items(), key=lambda kv: (-kv[1], kv[0]))
    return [{"block": name, "lines": count} for name, count in ranked[:top]]


def _file_record(f: FileResult, platform: str | None) -> dict[str, Any]:
    record = {
        "path": f.path,
        "error": f.error,
        "total": f.total,
        "interpreted": f.interpreted,
        "ratio": None if f.error else round(f.ratio, 4),
        "possibly_out_of_scope": f.possibly_out_of_scope,
    }
    if platform is not None:
        record["duplicates"] = f.duplicates
    return record


def to_json(report: CoverageReport, top: int = DEFAULT_TOP) -> str:
    config_parser_first()
    from driftpilot.config_parser.platforms import config_patterns
    config_parser_first()
    from driftpilot.config_parser.fortinet_tree import PLATFORM as FORTINET
    groups: dict[str, Any] = {}
    patterns = config_patterns(report.platform)
    for exposure, group in report.groups.items():
        if not group.files:
            continue
        head, rest_lines, rest_kinds = _top_shapes(group, top)
        hits = group.hits
        groups[exposure] = {
            "files": [_file_record(f, report.platform) for f in sorted(group.files, key=lambda f: (f.error is not None, f.ratio, f.path))],
            "reference_total": {
                "note": "ファイル群の合計(参考値)。機種が混ざるため、次に実装するものの判断には使わない",
                "total": group.total,
                "interpreted": group.interpreted,
                "ratio": round(group.ratio, 4) if group.total else None,
            },
            "categories": dict(sorted(group.categories.items())),
            "patterns": {p.id: hits[p.id] for p in patterns if p.match is not None},
            "unhit_patterns": group.unhit_patterns,
            "unparsed_shapes": [{"scope": s, "shape": sh, "count": c} for s, sh, c in head],
            "unparsed_other": {"lines": rest_lines, "shapes": rest_kinds},
        }
        if report.platform == FORTINET:
            groups[exposure]["fortinet_dedicated"] = {
                "dedicated": group.fgt_dedicated,
                "total": group.fgt_base,
                "ratio": round(_fgt_ratio(group), 4),
            }
            groups[exposure]["fortinet_generic_blocks"] = _fgt_generic_blocks(group, top)
    payload: dict[str, Any] = {"fold_version": report.fold_version}
    if report.platform is not None:
        payload["platform"] = report.platform
    payload["groups"] = groups
    return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"


def to_text(report: CoverageReport, top: int = DEFAULT_TOP, files: int = DEFAULT_FILES) -> str:
    config_parser_first()
    from driftpilot.config_parser.platforms import config_patterns
    config_parser_first()
    from driftpilot.config_parser.fortinet_tree import PLATFORM as FORTINET
    out = [_T["title"].format(fold_version=report.fold_version)]
    if report.platform is not None:
        kind = "FortiGate" if report.platform == FORTINET else _T["kind_flat"]
        out[0] += _T["parser"].format(platform=report.platform, kind=kind)
    patterns = config_patterns(report.platform)
    for exposure, group in report.groups.items():
        if not group.files:
            continue
        failed = group.failed
        out += [
            "",
            _T["group_heading"].format(label=EXPOSURE_LABELS[exposure], exposure=exposure, files=len(group.files))
            + (_T["group_failed"].format(failed=len(failed)) if failed else "")
            + " ==",
            "",
            _T["files_heading"],
        ]
        rows = sorted(group.measured, key=lambda f: (f.ratio, f.path))
        for f in rows[:files]:
            mark = "  ※パーサー対象外の可能性" if f.possibly_out_of_scope else ""
            dup = f"  {_T['column_duplicates']} {f.duplicates}" if report.platform is not None else ""
            out.append(f"  {_pct(f.interpreted, f.total):>6}  {f.interpreted}/{f.total}  {f.path}{dup}{mark}")
        if len(rows) > files:
            out.append(f"  ... 残り {len(rows) - files} ファイル(--files で件数を変える。json は全件)")
        for f in failed[:files]:
            out.append(f"     {_T['column_failed']}  {f.path}  {f.error}")
        if len(failed) > files:
            out.append(f"  ... 解析失敗の残り {len(failed) - files} ファイル")
        parser = report.platform or "Cisco IOS"
        out.append(f"  (※: 解釈済み率 {OUT_OF_SCOPE_RATIO:.0%} 未満。このパーサーは {parser} 専用)")

        out += [
            "",
            _T["total_heading"],
            _T["total_line"].format(interpreted=group.interpreted, total=group.total, ratio=_pct(group.interpreted, group.total)),
        ]
        if report.platform == FORTINET:
            out.append(_fgt_text_line(group))
        out += [
            "",
            _T["category_heading"],
        ]
        categories = group.categories
        out += [f"  {name:<14}{count}" for name, count in sorted(categories.items())] or [_T["none"]]
        out.append(f"  {_T['uninterpreted']:<12}{group.total - group.interpreted}")

        hits = group.hits
        out += ["", _T["pattern_heading"]]
        for p in patterns:
            if p.match is None:
                continue
            count = hits[p.id]
            out.append(f"  {'!!' if count == 0 else '  '} {p.id:<46}{count}")

        head, rest_lines, rest_kinds = _top_shapes(group, top)
        out += ["", _T["shape_heading"].format(top=top, fold_version=report.fold_version)]
        out += [f"  {count:>7}  [{scope}] {shape}" for scope, shape, count in head] or [_T["none"]]
        if rest_kinds:
            out.append(_T["others"].format(lines=rest_lines, kinds=rest_kinds))
    return "\n".join(out) + "\n"
