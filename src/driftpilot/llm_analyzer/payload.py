"""LLM へ送る差分の組み立てと打ち切り(ADR-0018 決定1、ADR-0080 決定3、2026-10-16 承認の件数の上限)。

| 比較の結果 | 送るもの |
|---|---|
| 構造化差分がある | 構造化差分(カテゴリ・対象・項目・変更前後の値) |
| show の構造化差分がある | show の行の差分(列と値) |
| 構造化比較(または show の構造化)が動いて 0 件 | 送らない(None を返す。理由は no_structured_diff) |
| 構造化比較が動かなかった(失敗・単純だけ・show のテンプレートが無い)で、行単位の差分がある | 行単位の差分(前後2行と親の行の見出し) |
| 差分が無い | 送らない(None を返す) |

config 全文は既定では送らない。打ち切りは伏せる処理の前の件数で判定し、先頭から上限の件数までを使う。
すべての行は masking.Masker の3段の判定を通る(文脈の行と見出しも)。送らなかった行は Unsent に件数と形だけを残す。
行の差分・文脈の行・全文で、正規化ルールが直した行は、直す前の行でも判定する(ADR-0281 決定2。_judge_rewritten)。

変更後の全文(ADR-0158。利用者が「差分＋全文を送る」を選んだときだけ): include_after_text が真なら、差分の本文を作った後に、
同じ masker・_Sides・_Recorder で変更後の全部の行を _raw_line(context=True) に通す(判定は新しく書かない)。
送れない行は除き、続けて除いた行は FULL_TEXT_OMITTED の1行にまとめる。行番号は付けない。
除いた行は Unsent の context_lines と形の一覧に入り、差分の unsent.lines には入らない。
show の比較でも作る(ADR-0182 決定2。構造化した show でも、_Sides の変更後の行を同じ判定に通す)。
"""

import copy
import json
import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from driftpilot.compare_parts import config_parser_first, diff_engine_first
from driftpilot import i18n
if TYPE_CHECKING:
    from driftpilot.diff_engine import CompareResult, RawCompareResult, ShowCompareResult
    from driftpilot.diff_engine.raw import RawOptionsRecord
    from driftpilot.diff_engine.types import Diff
    from driftpilot.llm_analyzer.masking import LineJudgement, Masker
from driftpilot.llm_analyzer import fields
from driftpilot.llm_analyzer.rewrite_check import masked_values, rewrite_reveals_secret  # noqa: F401 - masked_values は REQ-417 のテストが読む
from driftpilot.llm_analyzer.types import LlmSource, Unsent, UnsentKind, UnsentShape
from driftpilot.llm_constants import DEFAULT_MAX_FULL_TEXT_CHARS

# 送る前の確かめ(送らなかった形の一覧)にだけ出る文。AI に送る本文には入らない(日本語・英語。REQ-258)
_TEXTS_JA = {"show_gate_shape": "[show] 列 {column} の値が秘密語を含む …"}
_TEXTS_EN = {"show_gate_shape": "[show] column {column} has a value containing a secret word ..."}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)

# AI に送る差分の本文に DriftPilot が入れる印・見出し(REQ-260 / ADR-0190 決定3)。日本語の表と英語の表を別々に持ち、
# 読み込むときに言語で 1 つ選ぶ(同じ鍵・同じ差し込みの {…})。機器の config の行そのもの(差分の中身)と伏せる処理は言語で変えない。
# 日本語の版は REQ-259 までの送る文と 1 字も変えない
_MARKS_JA = {
    "side_before": "変更前",
    "side_after": "変更後",
    "run_one": "@@ {side} {first} 行目 @@",
    "run_many": "@@ {side} {first}〜{last} 行目 @@",
    "parent": "  親: {text}",
    "omitted": "(判定不能のため省略)",
    "dropped": "  (判定不能のため {count} 行を除いた)",
    "whole_row": "(行全体)",
    "unknown_command": "(コマンド不明)",
    "whole_header": "--- コマンド: {name}（{kind} の差分）---",
    "whole_header_device": "--- 機器: {device} / コマンド: {name}（{kind} の差分）---",
    "unknown_device": "(機器の名前なし)",
    "device_arrow": "{before} → {after}",
    "device_command": "{device} / {name}",
    "no_diff_head": "差分の無かったコマンド: ",
    "no_diff_none": "なし",
    "name_separator": "、",
    "secret_changed": "(送らない行。値が変わった)",
}
_MARKS_EN = {
    "side_before": "before",
    "side_after": "after",
    "run_one": "@@ {side} line {first} @@",
    "run_many": "@@ {side} lines {first}-{last} @@",
    "parent": "  parent: {text}",
    "omitted": "(omitted: could not be judged)",
    "dropped": "  ({count} lines that could not be judged were removed)",
    "whole_row": "(whole line)",
    "unknown_command": "(unknown command)",
    "whole_header": "--- Command: {name} ({kind} differences) ---",
    "whole_header_device": "--- Device: {device} / Command: {name} ({kind} differences) ---",
    "unknown_device": "(no device name)",
    "device_arrow": "{before} → {after}",
    "device_command": "{device} / {name}",
    "no_diff_head": "Commands with no differences: ",
    "no_diff_none": "none",
    "name_separator": ", ",
    "secret_changed": "(line not sent; its value changed)",
}
_M = i18n.choose(_MARKS_JA, _MARKS_EN)

SECRET_SHOW_REASON = "秘密の一覧のコマンド"
# 出力の無いコマンドを集めた区間の本文を送らなかった理由(ADR-0295 の 2026-12-24 の追記)
TYPED_REASON = "端末で打ったコマンド"

CONTEXT_LINES = 2
# 変更後の全文で、判定できずに除いた行の代わりに置く1行(差分の文脈の行と同じ文。ADR-0158 決定3)
FULL_TEXT_OMITTED_JA = _MARKS_JA["omitted"]
FULL_TEXT_OMITTED_EN = _MARKS_EN["omitted"]
FULL_TEXT_OMITTED = _M["omitted"]
# 変更後の全文の文字数の上限の既定の値(ADR-0158 決定5。ADR-0259 で設定の max_prompt_chars − 余白になった)。
# 超えたら全文も差分も送らない(切り詰めない)
MAX_FULL_TEXT_CHARS = DEFAULT_MAX_FULL_TEXT_CHARS
_SIDE_LABEL = {"before": _M["side_before"], "after": _M["side_after"]}
# リストの項目(要素の総称のパスは `<項目>[]`)
# IR の型(config_parser)を読むので、窓を作るまでに読まないよう、初めて使うときに 1 回だけ作る(ADR-0290)
_list_fields: frozenset[str] | None = None


def _list_field_names() -> frozenset[str]:
    global _list_fields
    if _list_fields is None:
        _list_fields = frozenset(p[:-2] for p in fields.ir_field_paths() if p.endswith("[]"))
    return _list_fields


class _Drop:
    """送らない値の印(リストの要素なら要素ごと落とす)。"""


_DROP = _Drop()


@dataclass(frozen=True)
class AfterText:
    """変更後の全文(伏せた後。ADR-0158 決定2・3)。lines は送る行数(省略の1行は数えない)、omitted は除いた行数。"""

    body: str
    lines: int
    omitted: int


@dataclass(frozen=True)
class LlmInputs:
    """core の _llm_analysis が analyze に渡すのと同じ行(正規化の後と前。ADR-0158 決定7)。

    追加の質問で全文を作り直すときに、core から follow_up へ渡す入れ物(llm_analyzer は core を読まないため、ここに置く)。
    """

    before_lines: list[str]
    after_lines: list[str]
    before_source: list[str]
    after_source: list[str]
    show_command: str | None = None
    # config として比べた機種の系統(行頭スコープ表で読む機種 checkpoint_gaia・fujitsu_sir の未解釈の行だけが使う。ほかは None)。追加の質問で送る内容を作り直すときも同じ判定にする
    platform: str | None = None


@dataclass(frozen=True)
class Payload:
    source: LlmSource
    body: str
    diff_total: int
    sent_diffs: int
    truncated: bool
    unsent: Unsent
    # 変更後の全文(include_after_text が真のときだけ。show の比較でも作る。ADR-0182)
    after_text: AfterText | None = None


class _Recorder:
    """送らなかったものを数える。PEM ブロックは (側, 開始位置) で1件にまとめる。

    割れた秘密の行のかたまり(ADR-0137)は PEM の数に入れず、送らなかった行として1行ずつ数える。形は WRAPPED_SHAPE だけ。
    """

    def __init__(self) -> None:
        self.lines = 0
        self.context_lines = 0
        self.shapes: Counter[tuple[UnsentKind, str, str]] = Counter()
        self.shape_lines: Counter[tuple[UnsentKind, str, str]] = Counter()
        self.blocks: set[tuple[str, int]] = set()

    def line(self, shape: str, *, context: bool = False) -> None:
        if context:
            self.context_lines += 1
        else:
            self.lines += 1
        scope, _, rest = shape.partition("] ")
        key: tuple[UnsentKind, str, str] = ("line", scope.lstrip("["), rest)
        self.shapes[key] += 1
        self.shape_lines[key] += 1

    def block(
        self, block_key: tuple[str, int], scope: str, shape: str, length: int, *, context: bool = False, pem: bool = True
    ) -> None:
        if not pem:
            self.line(f"[{scope}] {shape}", context=context)
            return
        if context:
            self.context_lines += 1
        else:
            self.lines += 1
        if block_key in self.blocks:
            return
        self.blocks.add(block_key)
        key: tuple[UnsentKind, str, str] = ("pem_block", scope, shape)
        self.shapes[key] += 1
        self.shape_lines[key] += length

    def result(self) -> Unsent:
        shapes = [
            UnsentShape(kind, scope, shape, count, self.shape_lines[(kind, scope, shape)])
            for (kind, scope, shape), count in sorted(self.shapes.items(), key=lambda kv: (-kv[1], kv[0]))
        ]
        return Unsent(self.lines, self.context_lines, len(self.blocks), shapes)


class _Sides:
    """両側の行と、そこから決まる祖先・PEM ブロック。

    lines は正規化後の行(行単位の差分の行番号と送る文字列はこちら)、source は正規化前の区間の全行。
    正規化は行数を変えないため、同じ位置が同じ行を指す。PEM ブロックの範囲と祖先は**正規化前の全行**から求める
    (正規化ルールが `-----BEGIN` の行を書き換えても、ブロックを見失わないため)。正規化後の全行で見つかったブロックも足す。
    差分の行は、全行での位置でブロックの中かどうかを引く(差分の行だけからは求めない。本体の1行だけが差分に出ることがある)。
    割れた秘密の行のかたまり(ADR-0137)も同じブロックとして持つ。かたまりは判定に使う masker と同じ秘密語で求める。
    masker が PlainMasker(マスキングしない)のときは、ブロックを 1 つも持たない(ADR-0287。何も止めない)。
    """

    def __init__(
        self,
        before: Sequence[str],
        after: Sequence[str],
        before_source: Sequence[str] | None,
        after_source: Sequence[str] | None,
        masker: Masker,
    ) -> None:
        from driftpilot.llm_analyzer.masking import PlainMasker, ancestors_with_blocks, block_index, pem_blocks
        self.lines = {"before": list(before), "after": list(after)}
        self.source = {
            "before": list(before if before_source is None else before_source),
            "after": list(after if after_source is None else after_source),
        }
        # 正規化前の全行のブロックは 1 回だけ求め、祖先(ancestors_by_indent と同じ)とブロックの両方に使う
        source_blocks = {s: block_index(v, masker) for s, v in self.source.items()}
        self.ancestors = {s: ancestors_with_blocks(self.source[s], source_blocks[s]) for s in self.source}
        self.blocks: dict[str, dict[int, int]] = {}
        # PEM ブロックの開始位置(これ以外の開始位置は、割れた秘密の行のかたまり)
        self.pem_starts: dict[str, set[int]] = {}
        plain = isinstance(masker, PlainMasker)  # マスキングしないときは塊を持たない(PEM も割れた秘密の行も止めない。ADR-0287)
        for side in self.lines:
            if plain:
                self.blocks[side] = {}
                self.pem_starts[side] = set()
                continue
            merged = source_blocks[side]  # 祖先はもう求めたので、この辞書に足してよい
            # 正規化の前と後が同じ行なら、後の行のブロックと PEM は前の行と同じなので求め直さない(足しても変わらない)
            texts = [self.source[side]]
            if self.lines[side] != self.source[side]:
                texts.append(self.lines[side])
                for position, start in block_index(self.lines[side], masker).items():
                    merged.setdefault(position, start)
            self.blocks[side] = merged
            self.pem_starts[side] = {s for t in texts for s, _ in pem_blocks(t)}
        # unparsed の行(字下げを除く)が PEM ブロックの中の行かどうかを、両側の全文(正規化の前と後)から引く
        self.pem_text: dict[str, tuple[str, int]] = {}
        for side, index in self.blocks.items():
            for position, start in index.items():
                for texts in (self.source[side], self.lines[side]):
                    if position < len(texts):
                        self.pem_text.setdefault(_block_text(texts[position]), (side, start))

    def ancestors_at(self, side: str, index: int) -> tuple[str, ...]:
        found = self.ancestors[side]
        return found[index] if index < len(found) else ()

    def before_rules(self, side: str, index: int) -> str | None:
        """ルールで直した行なら、直す前の行(同じ位置の正規化前の行)。直していない行・直す前の行が無い位置は None。

        ルールは 1 行ずつ当てるので、直す前と後の行の数は同じ(core.compare._analysis_inputs。ADR-0281 決定2)。
        """
        source = self.source[side]
        if index >= len(source):
            return None
        original = source[index]
        return original if original != self.lines[side][index] else None

    def block_length(self, side: str, start: int) -> int:
        return sum(1 for s in self.blocks[side].values() if s == start)

    def block_shape(self, side: str, start: int) -> tuple[str, str]:
        from driftpilot.llm_analyzer.masking import PEM_BEGIN, WRAPPED_SHAPE, pem_start_shape, scope_label
        scope = scope_label(self.ancestors_at(side, start))
        if start not in self.pem_starts[side]:  # 割れた秘密の行のかたまりは、行の中身を形に残さない(ADR-0137 決定4)
            return scope, WRAPPED_SHAPE
        # 開始行は、-----BEGIN を含むほう(正規化の前か後)から形を作る
        candidates = [t[start] for t in (self.source[side], self.lines[side]) if start < len(t)]
        text = next((t for t in candidates if PEM_BEGIN in t), candidates[0])
        return scope, pem_start_shape(text)

    def record_block(self, block_key: tuple[str, int], rec: "_Recorder", *, context: bool = False) -> None:
        side, start = block_key
        scope, shape = self.block_shape(side, start)
        pem = start in self.pem_starts[side]
        rec.block(block_key, scope, shape, self.block_length(side, start), context=context, pem=pem)


def _dump(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, default=str)


# --- 構造化差分(基準1) ---


def _block_text(text: str) -> str:
    """ブロックの行を文字で引くときの鍵。空白の並びを 1 つに詰める(読み方が語の間の空白を詰めて持つ行も、表の行のように
    空白を 2 つ以上並べた元の行に当てるため。伏せる側に倒れるだけ)。"""
    return " ".join(text.split())


def _block_hit(text: str, sides: _Sides, *, partial: bool = False) -> tuple[str, int] | None:
    """text がブロック(PEM・割れた秘密の行のかたまり)の中の行なら、そのブロックの (側, 開始位置)。

    partial が真なら、text の語の並びがブロックの行の語の並びの一部(語の切れ目で)に当たる場合も当てる。
    行の頭の語や名前を外して持つ項目(NEC IX の `ike proposal <名前> <残り>` の残り・1 行の ACL の `permit …`・名前など。
    ADR-0209、REQ-292)は、元の行と文字列が同じにならないため。伏せる側に倒れるだけなので、同じ語の並びが
    ブロックの行にあれば当てる。
    """
    hit = sides.pem_text.get(_block_text(text))
    if hit is not None or not partial:
        return hit
    words = " ".join(text.split())
    if not words:
        return None
    padded = f" {words} "
    for line, found in sides.pem_text.items():
        if padded in f" {' '.join(line.split())} ":
            return found
    return None


def _name_in_block(diff: Diff, sides: _Sides, rec: _Recorder) -> bool:
    """差分の見出しに出る名前(ACL の名前・ipsec の塊の鍵の最後の語)がブロックの行の中にあれば、記録して True。

    これらは項目の値としては判定されず、元の行から外して持つため、ブロックの行に当たったかをここで見る。
    """
    names: list[str] = []
    if diff["category"] in ("acls", "ipv6_acls") and diff["name"]:
        names.append(str(diff["name"]))
    if diff["category"] == "ipsec" and len(diff["path"]) >= 2 and diff["path"][0] == "blocks":
        key_words = str(diff["path"][1]).split()
        if key_words:
            names.append(key_words[-1])
    for name in names:
        hit = _block_hit(name, sides, partial=True)
        if hit is not None:
            sides.record_block(hit, rec)
            return True
    return False


# 未解釈の行を 2 つの判定で通す機種: 行頭スコープ表で読む機種(FLAT_PLATFORMS の scopes が空でないもの。checkpoint_gaia・fujitsu_sir)。
# 木の祖先が「行頭の語と添字」を切り出したものなので、秘密を示す語が祖先の側にあると祖先の中では見られない。この表で読む機種が増えれば自動で入る
# 機種の表(config_parser)は窓を作るまでに読まないため、初めて使うときに 1 回だけ作る(ADR-0290)。
# モジュールの外からは今までの名前 _JOINED_LINE_PLATFORMS のまま読める(下の __getattr__)
_joined_line_platforms: frozenset[str] | None = None


def _joined_line_platform_names() -> frozenset[str]:
    global _joined_line_platforms
    if _joined_line_platforms is None:
        config_parser_first()
        from driftpilot.config_parser.platforms import FLAT_PLATFORMS

        _joined_line_platforms = frozenset(name for name, flat in FLAT_PLATFORMS.items() if flat.scopes)
    return _joined_line_platforms


def __getattr__(name: str) -> Any:
    if name == "_JOINED_LINE_PLATFORMS":
        return _joined_line_platform_names()
    if name == "_LIST_FIELDS":
        return _list_field_names()
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def joined_line_unsent(
    parents: Sequence[str], text: str, platform: str | None, masker: Masker, rec: _Recorder
) -> bool:
    """未解釈の行(祖先の行から順に parents、最後が text)を、行頭スコープ表で読む機種のときだけ送らないか。送らなければ記録して真。

    行頭スコープ表で読む機種(checkpoint_gaia・fujitsu_sir)の行は、残りの部分をスコープの名前を祖先にして判定した結果と、
    スコープの名前と残りをつないだ 1 行を祖先なしで判定した結果の両方が「そのまま送る」のときだけ送る
    (config_parser.gaia.first_not_plain。読み方と同じ判定)。語 `snmp`・`authentication` のように秘密を示す語が
    スコープの名前の側にある行を、祖先の中では見られずに送ってしまうのを防ぐ。
    ほかの機種(platform が上の機種でない・None)と、祖先の無い行は何もしない(今までと同じ結果)。
    """
    from driftpilot.llm_analyzer.masking import scope_label
    config_parser_first()
    from driftpilot.config_parser.gaia import first_not_plain, joined_line, scope_side_not_plain
    if platform not in _joined_line_platform_names() or not parents:
        return False
    ancestors = tuple(p.strip() for p in parents)
    judged = first_not_plain(masker, text, ancestors)
    if judged is None:
        return False
    if scope_side_not_plain(masker, ancestors):
        # 秘密を示す語がスコープの名前の側にあるときは、残りのどの語が値か分からないので、場所だけの形にする
        # (残りだけの判定の形は、残りの中の最初の秘密の語より前の語をそのまま持つ。`auth-pass-phrase <値> authentication-protocol …` の値が形に残る)
        shape = f"[{scope_label(ancestors)}] …"
    else:
        # 「伏せる」の判定には形が無い。空の形を記録しないよう、つないだ 1 行の判定の形、それも無ければ場所だけの形にする(値を含まない)
        shape = judged.shape or masker.judge_alone(joined_line(ancestors, text), ()).shape or f"[{scope_label(ancestors)}] …"
    rec.line(shape)
    return True


def _judge_line(
    text: str, ancestors: tuple[str, ...], masker: Masker, sides: _Sides, rec: _Recorder, *, partial: bool = False
) -> str | _Drop:
    hit = _block_hit(text, sides, partial=partial)
    if hit is not None:
        sides.record_block(hit, rec)
        return _DROP
    judged = masker.judge(text, ancestors)
    if judged.text is None:
        rec.line(_shape_outside_blocks(judged.shape or "", ancestors, sides))
        return _DROP
    return judged.text


def _shape_outside_blocks(shape: str, ancestors: Sequence[str], sides: _Sides) -> str:
    """形の場所(一番外側の祖先の先頭の語)がブロックの中の行から来ているなら、場所を top にした形。

    読み方が、秘密の列のある表の本体の行(先頭の語がコミュニティ名など)を、後ろの字下げした行の祖先にすることがある。
    送らないと決めた行の語を、形の場所に出さない(2026-12-12 のコーパスの調べの J-2)。
    """
    from driftpilot.llm_analyzer.masking import scope_label
    if not ancestors or _block_text(ancestors[0]) not in sides.pem_text:
        return shape
    label = f"[{scope_label(ancestors)}] "
    return f"[{scope_label(())}] {shape.removeprefix(label)}" if shape.startswith(label) else shape


def _judge_parent(parent: str, ancestors: Sequence[str], masker: Masker, sides: _Sides, rec: _Recorder) -> str | None:
    """見出しに出す祖先の行の判定。ブロックの中の行は送らない(送らないと決めた行を見出しで送る側に戻さない)。"""
    hit = sides.pem_text.get(_block_text(parent))
    if hit is not None:
        sides.record_block(hit, rec, context=True)
        return None
    judged = masker.judge(parent, ancestors)
    if judged.text is None:
        rec.line(_shape_outside_blocks(judged.shape or "", ancestors, sides), context=True)
        return None
    return judged.text


def _judge_field(
    value: str, prefix: str, ancestors: tuple[str, ...], masker: Masker, sides: _Sides, rec: _Recorder
) -> str | _Drop:
    """行の頭の語を外して持つ項目は、語を前に付けた元の行の形で判定し、送るときは語を外す。"""
    from driftpilot.llm_analyzer.masking import scope_label
    judged = _judge_line(prefix + value, ancestors, masker, sides, rec, partial=True)
    if judged is _DROP or not prefix:
        return judged
    if judged.startswith(prefix):
        return judged[len(prefix):]
    # 伏せた位置が前に付けた語にかかった。値の形に戻せないので送らない
    rec.line(f"[{scope_label(ancestors)}] {prefix}…")
    return _DROP


_PATH_SEPARATOR = " > "  # 読み方(config_parser)が、ブロックの中の行を道すじ 1 つの文字列にするときの区切り


def _hidden_head_secret(value: str, path: str, ancestors: tuple[str, ...], masker: Masker, rec: _Recorder) -> bool:
    """値の全体は「そのまま送る」でも、元の行の頭から見れば秘密の行なら、記録して True(2026-12-11 の安全点検)。

    行の頭の形(GATE_HEADS)・形の一覧(UNSENT_FORMS)は行の頭から当てる。読み方が値を道すじ(`<親> > <子> > <行>`)にしたり、
    頭の語を外したりすると、秘密語の無い秘密の行(`authentication mode hmac-sha-256 <値>` など)が当たらなくなる。
    そこで、道すじの最後の行を前の段を祖先にして判定し、頭の語を外す項目(fields.LINE_HEAD_CHECKS)は語を付けた行でも判定する。
    どれかが「そのまま送る」「送る(pass)」でなければ送らない。送る側に戻すことはしない(一方通行)。
    """
    from driftpilot.llm_analyzer.masking import scope_label
    candidates: list[tuple[str, tuple[str, ...]]] = []
    if _PATH_SEPARATOR in value:
        *parents, leaf = value.split(_PATH_SEPARATOR)
        candidates.append((leaf, ancestors + tuple(p.strip() for p in parents)))
    body = value[3:] if value.startswith("no ") else value
    candidates += [(head + body, ancestors) for head in fields.line_head_checks(path)]
    for line, scope in candidates:
        judged = masker.judge(line, scope)
        if judged.decision not in ("plain", "pass"):
            rec.line(judged.shape or f"[{scope_label(scope)}] …")
            return True
    return False


# 行として判定しない(伏せる表を通さない)が、元の行がブロック(折り返した秘密の行のかたまりなど)の中なら送らない項目。
# NEC IX の `ip filter <ACL 名> <番号> in|out` の行(ADR-0209 決定6、REQ-292)も、ここに入る
_BLOCK_CHECKED_PATHS = frozenset({"interfaces.*.access_groups[]"})


# 読み方が「型」として持つ項目(2026-12-12 のコーパスの調べ)。読み方は `username … password|secret` と `enable password|secret` の
# 後ろが 2 語のとき、1 語目を型、2 語目を値にしていたため、ASA の `username <名前> password <値> encrypted|pbkdf2|nt-encrypted|mschap` と、
# 空白のある平文のパスワード(`enable password <語1> <語2>`)は型の項目に値が入った。REQ-425 で読み方の側を直し、今は型の項目に
# 型の語か None しか入らない(config_parser/type_words.py)。型は伏せない項目(fields.UNMASKED_FIELDS)なので、
# 読み方の取りこぼしに備えた二重の守りとして、決まった型の語でない値は値の項目と同じ記号に伏せる。決まった型の語は今までどおり送る
TYPE_WORD_FIELDS = frozenset({"global.users.*.secret_type", "global.enable_secret.type", "global.enable_password.type"})
# REQ-425: 読み方の側(config_parser/global_.py)も、型の欄に型の語だけを入れるよう直した。ここの止めは二重の守りとして残す。
# 型の語: 1〜2 桁の数字(IOS・NX-OS の 0・5・7・8・9 など)、方式の名前(Arista の sha512 など)、ASA の後ろの方式の語。
# 語の一覧は config_parser.type_words が 1 か所で持つ


def is_type_word(value: str) -> bool:
    """型の項目の値が、決まった型の語か(1〜2 桁の数字か、方式の名前・ASA の後ろの方式の語。大文字・小文字は問わない)。"""
    config_parser_first()
    from driftpilot.config_parser.type_words import is_sendable_type_word
    return is_sendable_type_word(value)


def _key_in_block(key: str, sides: _Sides, rec: _Recorder) -> bool:
    """ipsec の塊の鍵の最後の語(名前)がブロックの行の中にあれば、記録して True。"""
    key_words = key.split()
    hit = _block_hit(key_words[-1], sides, partial=True) if key_words else None
    if hit is None:
        return False
    sides.record_block(hit, rec)
    return True


def _unseen(text: str) -> bool:
    """見えない文字(ADR-0142 決定1)があるか。見分けは masking.has_unseen_char をそのまま使う。

    ASCII の印字できる文字だけの値には見えない文字が無いので、文字の種類を 1 字ずつ見ずに偽を返す(速さのため。REQ-422 §2 の 6)。
    """
    from driftpilot.llm_analyzer.masking import has_unseen_char
    return not (text.isascii() and text.isprintable()) and has_unseen_char(text)


def _never(text: str) -> bool:
    """見えない文字で止めない(マスキングしないとき。ADR-0287)。"""
    return False


def _unseen_drop(rec: _Recorder) -> _Drop:
    """見えない文字のある値・名前を送らないと記録する。形は `<見えない文字のある行>` だけで、値・項目の名前を残さない(ADR-0142 決定2)。"""
    from driftpilot.llm_analyzer.masking import UNSEEN_SHAPE, scope_label
    rec.line(f"[{scope_label(())}] {UNSEEN_SHAPE}")
    return _DROP


def unseen_target(diff: Diff, rec: _Recorder, masker: Masker | None = None) -> bool:
    """差分の対象の名前・項目の道すじ(見出しの `カテゴリ 対象 / 項目`)に見えない文字があれば、記録して True(REQ-422 §2 の 2)。

    構造化比較の値・名前は行として判定しない所があるため、ここで見る(ADR-0142 の「どの入口から来ても止まる」。ADR-0281 追記の穴 7)。
    マスキングしないとき(masker が PlainMasker)は止めない(ADR-0287)。
    """
    from driftpilot.llm_analyzer.masking import PlainMasker
    if isinstance(masker, PlainMasker):
        return False
    texts = [str(diff["name"])] if diff["name"] else []
    texts += [str(part) for part in diff["path"]]
    if any(_unseen(text) for text in texts):
        _unseen_drop(rec)
        return True
    return False


def _mask_tree(value: Any, path: str, masker: Masker, sides: _Sides, rec: _Recorder) -> Any:
    """構造化比較の値を送る形にする。送れない値は _DROP(辞書の中ならその辞書ごと、リストの要素ならその要素を外す)。

    見えない文字(ADR-0142 決定1)のある文字列・辞書の鍵は送らない(REQ-422)。伏せずに送るとき(PlainMasker)は止めない(ADR-0287)。
    行として判定する項目は判定(masker.judge)が見えない文字を見るので、ここでは重ねて見ない。
    """
    from driftpilot.llm_analyzer.masking import PlainMasker
    unseen = _never if isinstance(masker, PlainMasker) else _unseen
    if value is None:
        return None
    if path in fields.MASKED_FIELDS:
        if isinstance(value, str) and unseen(value):
            return _unseen_drop(rec)
        return masker.mask_value(value)
    if path in TYPE_WORD_FIELDS and isinstance(value, str) and not is_type_word(value):
        # 型の語でない値(値が先に来る形・空白のある値の 1 語目)は、値の項目と同じに伏せる
        return _unseen_drop(rec) if unseen(value) else masker.mask_value(value)
    if path in _BLOCK_CHECKED_PATHS and isinstance(value, str):
        # ACL の名前を持つ行は行として判定しない(ADR-0018 決定2)ので、ブロックの行の中にあるかだけを見る
        hit = _block_hit(value, sides, partial=True)
        if hit is not None:
            sides.record_block(hit, rec)
            return _DROP
    ancestors = fields.line_ancestors(path)
    if ancestors is not None and isinstance(value, str):
        judged = _judge_field(value, fields.line_prefix(path), ancestors, masker, sides, rec)
        if judged == value and _hidden_head_secret(value, path, ancestors, masker, rec):
            return _DROP
        return judged
    if isinstance(value, dict):
        out = {}
        for key, item in value.items():
            if unseen(str(key)):  # 鍵に見えない文字があれば、値が送れないときと同じく、その辞書ごと送らない
                return _unseen_drop(rec)
            if path == "ipsec.blocks" and _key_in_block(str(key), sides, rec):
                continue  # 塊の鍵の名前がブロックの行の中にあれば、その塊は送らない
            masked = _mask_tree(item, fields.child(path, str(key)), masker, sides, rec)
            if masked is _DROP:  # 項目の値が送れない(ACL のエントリの text など)なら、その辞書ごと送らない
                return _DROP
            out[str(key)] = masked
        return out
    if isinstance(value, (list, tuple)):
        items = [_mask_tree(item, f"{path}[]", masker, sides, rec) for item in value]
        return [item for item in items if item is not _DROP]
    if isinstance(value, str) and unseen(value):
        return _unseen_drop(rec)
    return value


def _value_path(diff: Diff, value: Any) -> str:
    base = fields.diff_base(diff["category"], diff["path"])
    # 集合として比べるリストの増減は、要素1つが値になる
    if base in _list_field_names() and not isinstance(value, (list, tuple)):
        return f"{base}[]"
    return base


def _structured_line(diff: Diff, masker: Masker, sides: _Sides, rec: _Recorder, platform: str | None = None) -> str | None:
    diff_engine_first()
    from driftpilot.diff_engine.secret_values import CATEGORY as SECRET_VALUES
    op = diff["op"]
    if diff["category"] == "unparsed":
        line_path = diff["before"] if op == "removed" else diff["after"]
        *parents, text = line_path
        if joined_line_unsent(parents, text, platform, masker, rec):
            return None
        masked = _judge_line(text, tuple(p.strip() for p in parents), masker, sides, rec)
        if masked is _DROP:
            return None
        # 祖先の行も送る内容に入るため、同じ判定を通す(送れない祖先は文脈の行として数えて省く)
        shown = []
        for depth, parent in enumerate(parents):
            judged = _judge_parent(parent, tuple(p.strip() for p in parents[:depth]), masker, sides, rec)
            shown.append(_M["omitted"] if judged is None else judged.strip())
        return f"[{op}] unparsed: {' > '.join([*shown, str(masked).strip()])}"
    if unseen_target(diff, rec, masker):
        return None
    if diff["category"] == SECRET_VALUES:
        return _secret_value_line(diff, masker, sides, rec)
    if _name_in_block(diff, sides, rec):
        return None
    before = _mask_tree(diff["before"], _value_path(diff, diff["before"]), masker, sides, rec)
    after = _mask_tree(diff["after"], _value_path(diff, diff["after"]), masker, sides, rec)
    if before is _DROP or after is _DROP:
        return None
    where = diff["category"] + (f" {diff['name']}" if diff["name"] else "")
    item = " > ".join(diff["path"])
    return f"[{op}] {where}{' / ' + item if item else ''}: {_dump(before)} -> {_dump(after)}"


def secret_value_texts(
    diff: Diff, masker: Masker, sides: _Sides, rec: _Recorder
) -> tuple[list[str], str | None, str | None]:
    """伏せる値だけが変わった行の差分(ADR-0269)の、親の行・変更前の行・変更後の行を判定した文。

    親の行は見出しと同じ判定(送れない親は省略の印)。変更前と変更後の行は同じ masker で判定するので、同じ値は同じ `<secret:N>`、
    違う値は違う番号になる。送らない行は None(記録は判定が残す)。伏せる判定では「そのまま送る」行(名前の語で秘密と見た行)も、
    値を出さないよう None にする。マスキングしないとき(PlainMasker)はこの分かれに入らず、行をそのまま入れる(ADR-0287)。
    """
    from driftpilot.llm_analyzer.masking import PlainMasker, scope_label
    plain = isinstance(masker, PlainMasker)
    parents = [p for p in (diff["name"] or "").split(" > ") if p]
    shown = []
    for depth, parent in enumerate(parents):
        judged = _judge_parent(parent, tuple(parents[:depth]), masker, sides, rec)
        shown.append(_M["omitted"] if judged is None else judged.strip())
    ancestors = tuple(parents)
    texts: list[str | None] = []
    for value in (diff["before"], diff["after"]):
        if not plain and masker.judge_alone(str(value), ancestors).decision in ("plain", "pass"):
            # 伏せる判定では送る行でも、読み方が秘密として値を捨てた行。値を出さない(場所と項目の見出しだけを記録する)
            rec.line(f"[{scope_label(ancestors)}] {' > '.join(diff['path'])} …")
            texts.append(None)
            continue
        judged = _judge_line(str(value), ancestors, masker, sides, rec, partial=True)
        texts.append(None if judged is _DROP else str(judged).strip())
    return shown, texts[0], texts[1]


def _secret_value_line(diff: Diff, masker: Masker, sides: _Sides, rec: _Recorder) -> str:
    shown, before, after = secret_value_texts(diff, masker, sides, rec)
    where = f"{diff['category']}" + (f" {' > '.join(shown)}" if shown else "")
    item = " > ".join(diff["path"])
    head = f"[{diff['op']}] {where}{' / ' + item if item else ''}: "
    if before is None or after is None:
        return head + _M["secret_changed"]
    return head + f"{before} -> {after}"


def _structured_body(
    diffs: list[Diff], masker: Masker, sides: _Sides, rec: _Recorder, platform: str | None = None
) -> tuple[list[str], int]:
    out: list[str] = []
    for diff in diffs:
        lines_before = rec.lines
        line = _structured_line(diff, masker, sides, rec, platform)
        if line is None:
            continue
        dropped = rec.lines - lines_before
        out.append(line + (_M["dropped"].format(count=dropped) if dropped else ""))
    return out, len(out)


# --- show の構造化差分 ---


def _show_gate(diff: dict[str, Any], masker: Masker) -> Any:
    """show の差分の行で、秘密の列の最初の列の名前。無ければ None。

    秘密の列は、秘密語を含む値(masker.gated)のある列か、名前が秘密語を含み(masker.is_secret_column。`COMMUNITY` など)
    空でない値のある列(REQ-277)。行ごと(before と after の両方)に見るので、別の列だけが変わった差分も、同じ行に
    秘密の列の値があれば送らない。
    AI に送る道(_show_body)と、人に渡す出力(redact。ADR-0156 決定2)の両方で使う。
    不具合の調べ(2026-12-09)の B3: 値は行の判定(masker.judge_alone)にも通し、伏せるか送らないになる値(`$6$…`・`名前: 値` など)も
    秘密の値にする。入れ子の辞書・リストは中まで見る(辞書の鍵も列の名前として見る)。返すのは一番外側の列の名前。
    マスキングしないとき(masker が PlainMasker)は止めない(深い入れ子の上限でも止めない。ADR-0287)。
    """
    from driftpilot.llm_analyzer.masking import PlainMasker
    if isinstance(masker, PlainMasker):
        return None
    rows = [r for r in (diff.get("before"), diff.get("after")) if r]
    for row in rows:
        if not isinstance(row, dict):
            if _show_secret_value(None, row, masker):
                return _M["whole_row"]
            continue
        for column, value in row.items():
            if _show_secret_value(column, value, masker):
                return column
    return None


# 入れ子をたどる深さの上限(これより深い値は秘密の側に倒す)
_SHOW_DEPTH = 20


def _show_has_value(value: Any, depth: int = 0) -> bool:
    """値が空でないか(入れ子の中に空でない値が 1 つでもあれば真)。"""
    if depth > _SHOW_DEPTH:
        return True
    if isinstance(value, dict):
        return any(_show_has_value(v, depth + 1) for v in value.values())
    if isinstance(value, (list, tuple)):
        return any(_show_has_value(v, depth + 1) for v in value)
    return value is not None and bool(str(value).strip())


def _show_secret_value(column: Any, value: Any, masker: Masker, depth: int = 0) -> bool:
    """列 column の値 value に秘密があるか。列の名前が秘密で値が空でないか、値(入れ子の中も)が秘密の形か。"""
    if depth > _SHOW_DEPTH:
        return True
    if column is not None and masker.is_secret_column(column) and _show_has_value(value):
        return True
    if isinstance(value, dict):
        return any(_show_secret_value(k, v, masker, depth + 1) for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return any(_show_secret_value(None, v, masker, depth + 1) for v in value)
    if not isinstance(value, str):
        return False
    if masker.gated(value):
        return True
    return masker.judge_alone(value).decision in ("mask", "unsent")


def _show_body(diffs: list[dict[str, Any]], masker: Masker, rec: _Recorder) -> tuple[list[str], int]:
    """show の行には表を持たない。秘密語を含む値があれば、その差分は送らない(REQ-16 Q5)。"""
    out: list[str] = []
    for diff in diffs:
        found = _show_gate(diff, masker)
        if found is not None:
            rec.line(_T["show_gate_shape"].format(column=found))
            continue
        label = diff.get("key") if diff.get("key") is not None else _M["whole_row"]
        if diff["op"] == "changed":
            detail = _dump(diff["fields"])
        else:
            detail = _dump(diff["before"] if diff["op"] == "removed" else diff["after"])
        out.append(f"[{diff['op']}] {label}: {detail}")
    return out, len(out)


# --- 行単位の差分 ---


def _runs(diffs: list[dict[str, Any]]) -> list[tuple[str, list[int]]]:
    """同じ側で行番号が続く差分を1つのまとまりにする。返すのは (側, 0始まりの位置の列)。"""
    runs: list[tuple[str, list[int]]] = []
    for d in diffs:
        side = "before" if d["op"] == "removed" else "after"
        index = (d["before_line_no"] if side == "before" else d["after_line_no"]) - 1
        if runs and runs[-1][0] == side and runs[-1][1][-1] == index - 1:
            runs[-1][1].append(index)
        else:
            runs.append((side, [index]))
    return runs


def _judge_rewritten(line: str, original: str, ancestors: tuple[str, ...], masker: Masker) -> LineJudgement:
    """ルールで直した行(line)を、直す前の行(original)でも判定する(ADR-0281 決定2。REQ-417)。

    直す前の行を同じ祖先で判定し(使い捨ての記号表)、「送らない」なら直した後の行も送らない(形は直す前の行の判定の形)。
    それ以外は直した後の行を今までどおり判定し、rewrite_reveals_secret(REQ-419 の構造化比較の前の本文と同じ判定)が真なら
    送らない(伏せた値が送る文か直した後の行に残る・値を取り出せない・伏せていた行が「そのまま送る」になる)。形は直す前の行の頭から秘密語までの形
    (値を含めない)。偽なら今までどおりの判定を返す。
    """
    from driftpilot.llm_analyzer.masking import LineJudgement, scope_label, unsent_shape
    first = masker.judge_alone(original, ancestors)
    if first.decision == "unsent":
        return first
    mark = len(masker.symbols)
    judged = masker.judge(line, ancestors)
    if not rewrite_reveals_secret(original, first, line, judged):
        return judged
    masker.symbols._truncate(mark)  # 送らない行の値で記号の番号を進めない(Masker の送らない行と同じ)
    shape = f"[{scope_label(ancestors)}] {unsent_shape(' '.join(original.split()), frozenset(masker.secret_words))}"
    return LineJudgement("unsent", None, first.pattern_id, shape)


def _raw_line(side: str, index: int, masker: Masker, sides: _Sides, rec: _Recorder, *, context: bool) -> str | None:
    from driftpilot.llm_analyzer.masking import PlainMasker
    blocks = sides.blocks[side]
    if index in blocks:
        sides.record_block((side, blocks[index]), rec, context=context)
        return None
    line, ancestors = sides.lines[side][index], sides.ancestors_at(side, index)
    original = sides.before_rules(side, index)
    if original is not None and not isinstance(masker, PlainMasker):  # 伏せずに送るときは今のまま(ADR-0270)
        judged = _judge_rewritten(line, original, ancestors, masker)
    else:
        judged = masker.judge(line, ancestors)
    if judged.text is None:
        rec.line(judged.shape or "", context=context)
        return None
    return judged.text


def _raw_body(
    diffs: list[dict[str, Any]], all_diffs: list[dict[str, Any]], masker: Masker, sides: _Sides, rec: _Recorder
) -> tuple[list[str], int]:
    changed = {"before": set(), "after": set()}
    for d in all_diffs:
        if d["op"] == "removed":
            changed["before"].add(d["before_line_no"] - 1)
        else:
            changed["after"].add(d["after_line_no"] - 1)
    out: list[str] = []
    sent = 0
    for side, positions in _runs(diffs):
        mark = "-" if side == "before" else "+"
        body: list[str] = []
        for index in positions:
            text = _raw_line(side, index, masker, sides, rec, context=False)
            if text is not None:
                body.append(f"{mark} {index + 1:5d}  {text}")
                sent += 1
        if not body:
            continue
        lines = sides.lines[side]
        first, last = positions[0], positions[-1]
        side_label = _SIDE_LABEL[side]
        if first != last:
            head = [_M["run_many"].format(side=side_label, first=first + 1, last=last + 1)]
        else:
            head = [_M["run_one"].format(side=side_label, first=first + 1)]
        parents = sides.ancestors_at(side, first)
        for depth, parent in enumerate(parents):
            judged = _judge_parent(parent, parents[:depth], masker, sides, rec)
            head.append(_M["parent"].format(text=_M["omitted"] if judged is None else judged))
        before_ctx: list[str] = []
        for index in range(first - 1, max(first - 1 - CONTEXT_LINES, -1), -1):
            if index in changed[side]:
                break
            text = _raw_line(side, index, masker, sides, rec, context=True)
            before_ctx.insert(0, f"  {index + 1:5d}  {text}" if text is not None else f"  {index + 1:5d}  {_M['omitted']}")
        after_ctx: list[str] = []
        for index in range(last + 1, min(last + 1 + CONTEXT_LINES, len(lines))):
            if index in changed[side]:
                break
            text = _raw_line(side, index, masker, sides, rec, context=True)
            after_ctx.append(f"  {index + 1:5d}  {text}" if text is not None else f"  {index + 1:5d}  {_M['omitted']}")
        out += [*head, *before_ctx, *body, *after_ctx]
    return out, sent


_CONTEXT_LINE = re.compile(r"^ {2}\s*\d+ {2}")  # 単純比較の文脈の行(変わっていない前後の行): 「  行番号  文」


def pick_body_lines(body: str) -> tuple[str, ...]:
    """送る差分の本文(または足す差分の本文)から、100 ページを超える PDF のページを選ぶ材料にする行だけを取り出す(REQ-438)。

    変わった行だけを使う。区切りの行(=== … ===)・単純比較の見出し(@@ … @@)・親の行・文脈の行(変わっていない前後の行)・
    判定できずに省いた印・全コマンド比較の「差分の無かったコマンド」の行は、変わっていないので材料にしない
    (変わっていない行のページ=目次などが先頭に来たり、30 ページの上限が文脈の行で埋まったりするため)。
    構造化・show の行と、単純比較の「+ 行番号  文」「- 行番号  文」の行は残す。pick_lines が使う行(変わった行だけ)と同じ範囲にそろえる。
    """
    parent_head = _M["parent"].split("{text}")[0].strip()
    omitted = _M["omitted"]
    kept: list[str] = []
    for line in body.splitlines():
        text = line.strip()
        if (
            not text
            or text.startswith("===")
            or text.startswith("@@ ")
            or text.startswith(parent_head)
            or text.startswith(omitted)
            or text.startswith(WHOLE_NO_DIFF_HEAD)
            or _CONTEXT_LINE.match(line)
        ):
            continue
        kept.append(line)
    return tuple(kept)


def pick_lines(
    *,
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    before_lines: Sequence[str],
    after_lines: Sequence[str],
    masker: Masker,
    max_diffs: int,
    before_source: Sequence[str] | None = None,
    after_source: Sequence[str] | None = None,
    show_command: str | None = None,
    prefer: Literal["structured", "raw"] | None = None,
) -> tuple[str, ...]:
    """100 ページを超える PDF のページを手元で選ぶためだけの、単純比較の差分の行(ADR-0288 の追記。REQ-438)。

    送る差分が構造化(や show の表)のときも、同じ比較の単純比較の差分(元の設定の行。例 `lan 0 vrrp group 0 preempt off`)があれば、
    その行で引く。送る差分が単純比較のときは、本文の行をそのまま使うので空を返す。
    ★ この行は AI に送る文に入れない(選んだページの PDF と対応の 1 行以外は何も増えない)。使うのは手元のページ選びだけ。
    伏せる判定は、送る差分と同じ(伏せる側では伏せた後の行 = 秘密の値は <secret:N> になって引く語から外れる。送らない行は材料にしない。
    伏せない側ではそのままの行)。使い捨ての複製の判定を使うので、送る文の <secret:N> の番号・記録は変わらない。
    親の行は " > " でつなぐ(本文の行の形と同じ)。秘密の show コマンドの比較・差分が無い・行の取り出しに失敗したときは空。
    """
    from driftpilot.llm_analyzer.mask_patterns import secret_show_command
    from driftpilot.segmentation import is_typed_command
    if is_typed_command(show_command):
        return ()
    try:
        found = source_of(structured, raw, show, prefer)
        lines = _raw_result_of(raw, show)
        if found is None or found[0] == "raw" or lines is None or not lines.diffs or secret_show_command(show_command) is not None:
            return ()
        local = copy.deepcopy(masker)
        sides = _Sides(before_lines, after_lines, before_source, after_source, local)
        rec = _Recorder()  # 使い捨て(送らなかった行の記録には足さない)
        out: list[str] = []
        for d in lines.diffs[:max_diffs]:
            side = "before" if d["op"] == "removed" else "after"
            index = (d["before_line_no"] if side == "before" else d["after_line_no"]) - 1
            text = _raw_line(side, index, local, sides, rec, context=False)
            if text is None:
                continue  # 送らない判定の行(見えない文字・PEM など)は材料にしない
            parents = sides.ancestors_at(side, index)
            shown = [
                judged
                for depth, parent in enumerate(parents)
                if (judged := _judge_parent(parent, parents[:depth], local, sides, rec)) is not None
            ]
            out.append(" > ".join([*shown, text]))
        return tuple(out)
    except Exception:  # noqa: BLE001 - 手元の材料が作れなくても解析・送信は止めない(構造化の行だけで選ぶ)
        return ()


def _after_text(masker: Masker, sides: _Sides, rec: _Recorder) -> AfterText:
    """変更後の全部の行を、差分と同じ判定(_raw_line の文脈の行)に通した全文。続けて除いた行は省略の1行にまとめる。"""
    out: list[str] = []
    sent = 0
    omitted = 0
    previous_omitted = False
    for index in range(len(sides.lines["after"])):
        text = _raw_line("after", index, masker, sides, rec, context=True)
        if text is None:
            omitted += 1
            if not previous_omitted:
                out.append(FULL_TEXT_OMITTED)
            previous_omitted = True
            continue
        out.append(text)
        sent += 1
        previous_omitted = False
    return AfterText("\n".join(out), sent, omitted)


# --- 単純比較の設定の 1 行(ADR-0166 決定11。REQ-227 §6) ---
# llm_analyzer は messages を読まないので、言葉をここに置く(画面の言葉 messages.RAW_* と同じことをテストで確かめる)
# REQ-228 §8.3 の移動・比べ方の言葉も含む(画面の言葉 messages.RAW_MOVES_LABEL などと同じことをテストで確かめる)。
# REQ-260: 言語で 1 つ選ぶ(日本語の版は今までの文と 1 字も変えない。英語の版の名前は messages_en.py の画面の名前と同じ)
_RAW_OPTIONS_JA = {
    "head": "単純比較の設定: ",
    "ignore": "無視する行 {count} 件",
    "replace": "置き換え {count} 組",
    "space": {
        "off": "空白も比べる",
        "trailing": "行末の空白を無視",
        "amount": "空白の数を無視",
        "all": "空白をすべて無視",
    },
    "blank": "空行を無視",
    "case": "大文字と小文字を無視",
    "separator": "・",
    "tail": "。無視した行 {ignored} 行と、同じとみなした行 {equated} 組は差分に入れていません",
    "moves": "移動を検出",
    "algorithm": {"minimal": "比べ方: 最小", "patience": "比べ方: patience"},
    "algorithm_fell_back": "比べ方: 最小（変更が多いため標準で比べました）",
    "moves_count": "移動 {count} か所",
    "moves_skipped": "移動は差分が多いため探していません",
    "sentence": "。",
}
_RAW_OPTIONS_EN = {
    "head": "Simple comparison settings: ",
    "ignore": "Ignore lines: {count}",
    "replace": "Replacements: {count}",
    "space": {
        "off": "Compare whitespace",
        "trailing": "Ignore trailing whitespace",
        "amount": "Ignore amount of whitespace",
        "all": "Ignore all whitespace",
    },
    "blank": "Ignore blank lines",
    "case": "Ignore case",
    "separator": ", ",
    "tail": ". {ignored} ignored lines and {equated} equated pairs are not included in the differences",
    "moves": "Detect moves",
    "algorithm": {"minimal": "Algorithm: minimal", "patience": "Algorithm: patience"},
    "algorithm_fell_back": "Algorithm: minimal (compared with standard because there are many changes)",
    "moves_count": "Moves: {count}",
    "moves_skipped": "Moves were not searched because there are many differences.",
    "sentence": ". ",
}
_R = i18n.choose(_RAW_OPTIONS_JA, _RAW_OPTIONS_EN)
RAW_OPTIONS_HEAD = _R["head"]
RAW_OPTIONS_IGNORE = _R["ignore"]
RAW_OPTIONS_REPLACE = _R["replace"]
RAW_OPTIONS_SPACE = _R["space"]
RAW_OPTIONS_BLANK = _R["blank"]
RAW_OPTIONS_CASE = _R["case"]
RAW_OPTIONS_SEPARATOR = _R["separator"]
RAW_OPTIONS_TAIL = _R["tail"]
RAW_OPTIONS_MOVES = _R["moves"]
RAW_OPTIONS_ALGORITHM = _R["algorithm"]
RAW_OPTIONS_ALGORITHM_FELL_BACK = _R["algorithm_fell_back"]
RAW_OPTIONS_MOVES_COUNT = _R["moves_count"]
RAW_OPTIONS_MOVES_SKIPPED = _R["moves_skipped"]
RAW_OPTIONS_SENTENCE = _R["sentence"]


def raw_options_line(record: RawOptionsRecord) -> str:
    """送る文の頭の 1 行。既定でない設定の名前と件数だけ(利用者の式・置き換える文字は入れない)。"""
    plain = record.options
    parts: list[str] = []
    if plain.get("ignore_lines"):
        parts.append(RAW_OPTIONS_IGNORE.format(count=len(plain["ignore_lines"])))
    if plain.get("replacements"):
        parts.append(RAW_OPTIONS_REPLACE.format(count=len(plain["replacements"])))
    space = plain.get("whitespace", "off")
    if space != "off":
        parts.append(RAW_OPTIONS_SPACE.get(space, ""))
    if plain.get("ignore_blank_lines"):
        parts.append(RAW_OPTIONS_BLANK)
    if plain.get("ignore_case"):
        parts.append(RAW_OPTIONS_CASE)
    if plain.get("detect_moves"):
        parts.append(RAW_OPTIONS_MOVES)
    algorithm = plain.get("algorithm", "standard")
    if algorithm == "minimal" and record.algorithm_used == "standard":
        parts.append(RAW_OPTIONS_ALGORITHM_FELL_BACK)
    elif algorithm in RAW_OPTIONS_ALGORITHM:
        parts.append(RAW_OPTIONS_ALGORITHM[algorithm])
    ignored = sum(len(v) for v in record.ignored.values())
    line = (
        RAW_OPTIONS_HEAD
        + RAW_OPTIONS_SEPARATOR.join(p for p in parts if p)
        + RAW_OPTIONS_TAIL.format(ignored=ignored, equated=len(record.equated))
    )
    # 行の移動(REQ-228 §8.3)。数だけ(移動した行は差分の行のまま送る。送った数・打ち切りの数には入れない)
    if record.moves_skipped:
        line += RAW_OPTIONS_SENTENCE + RAW_OPTIONS_MOVES_SKIPPED
    elif record.moves:
        line += RAW_OPTIONS_SENTENCE + RAW_OPTIONS_MOVES_COUNT.format(count=len(record.moves))
    return line


def _raw_result_of(raw: RawCompareResult | None, show: ShowCompareResult | None) -> RawCompareResult | None:
    """行の差分の結果。raw があればそれ、無ければ show の中の行の差分(REQ-312 の prefer="raw")。"""
    if raw is not None:
        return raw
    return show.raw if show is not None else None


def source_of(
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    prefer: Literal["structured", "raw"] | None = None,
) -> tuple[LlmSource, list[Any]] | None:
    """送る差分の種類と一覧。送るものが無ければ None。

    構造化比較(または show の構造化)が動いたときは、その差分だけを見る(0 件なら行の差分があっても送らない。ADR-0080 決定3)。
    prefer は表示中の差分への質問だけが渡す(REQ-312 / ADR-0218 決定2)。None なら上の決まりのまま。
    "raw" は行の差分(raw、無ければ show.raw)だけ。"structured" は構造化比較、無ければ show の表の差分だけ
    (show が both でも、表に出ない行の差分は入れない)。どちらも 0 件なら None。
    """
    if prefer == "raw":
        lines = _raw_result_of(raw, show)
        return ("raw", list(lines.diffs)) if lines is not None and lines.diffs else None
    if prefer == "structured":
        if structured is not None:
            return ("structured", list(structured.diffs)) if structured.diffs else None
        if show is not None and show.method in ("structured", "both"):
            return ("show", list(show.diffs)) if show.diffs else None
        return None
    if structured is not None:
        return ("structured", list(structured.diffs)) if structured.diffs else None
    if show is not None and show.method == "both":
        return "show", [*show.diffs, *(show.raw.diffs if show.raw else [])]
    if show is not None and show.method == "structured":
        return ("show", list(show.diffs)) if show.diffs else None
    if show is not None and show.method == "raw":
        raw = show.raw
    if raw is not None and raw.diffs:
        return "raw", list(raw.diffs)
    return None


def build_payload(
    *,
    structured: "CompareResult | None",
    raw: "RawCompareResult | None",
    show: "ShowCompareResult | None",
    before_lines: Sequence[str],
    after_lines: Sequence[str],
    masker: "Masker",
    max_diffs: int,
    before_source: Sequence[str] | None = None,
    after_source: Sequence[str] | None = None,
    include_after_text: bool = False,
    show_command: str | None = None,
    prefer: Literal["structured", "raw"] | None = None,
    platform: str | None = None,
) -> Payload | None:
    """送る内容を組み立てる。差分が無ければ None。打ち切りは伏せる前の件数で決める。

    prefer は source_of と同じ(表示中の差分への質問だけ。REQ-312)。None なら今と同じ結果。
    platform は config として比べた機種の系統。行頭スコープ表で読む機種(checkpoint_gaia・fujitsu_sir)のときだけ、未解釈の行を 2 つの判定で通す(joined_line_unsent)。
    None・ほかの機種は今と同じ結果。

    include_after_text が真なら、差分の本文を作った後に変更後の全文も作る(ADR-0158。show の比較でも作る。ADR-0182 決定2)。
    偽なら今と同じ結果。
    """
    from driftpilot.llm_analyzer.mask_patterns import secret_show_command
    from driftpilot.segmentation import is_typed_command
    found = source_of(structured, raw, show, prefer)
    if found is None:
        return None
    source, diffs = found
    selected = diffs[:max_diffs]
    rec = _Recorder()
    secret = secret_show_command(show_command)  # 略した形も当たる。記録には一覧の文を書く(ADR-0202 決定3)
    # 文脈・親の行の判定より先に止め、元の行から記録の形を作らない。
    # 出力の無いコマンドを集めた区間は、手で設定の区間と組にして構造化比較になっても止める(ADR-0295 の 2026-12-24 の追記)
    # 秘密の一覧のコマンドの区間は、設定として比べて構造化比較になったときも止める(ADR-0202 の 2026-12-25 の追記)
    typed = is_typed_command(show_command)
    if typed or (source in ("raw", "structured") and secret is not None):
        unsent = f"[{show_command}] {TYPED_REASON}" if typed else f"[{secret}] {SECRET_SHOW_REASON}"
        for _ in selected:
            rec.line(unsent)
        after_text = None
        if include_after_text:
            for _ in after_lines:
                rec.line(unsent, context=True)
            after_text = AfterText("", 0, len(after_lines))
        return Payload(source, "", len(diffs), 0, len(diffs) > max_diffs, rec.result(), after_text)
    sides = _Sides(before_lines, after_lines, before_source, after_source, masker)
    if source == "structured":
        lines, sent = _structured_body(selected, masker, sides, rec, platform)
    elif source == "show":
        table_count = len(show.diffs)
        lines, sent = _show_body(selected[:table_count], masker, rec)
        if show.method == "both" and prefer != "structured":
            # prefer が structured のときは表の差分だけ(表に出ない行の差分と単純比較の設定の 1 行は入れない。REQ-312)
            raw_selected = selected[table_count:]
            if secret is not None:
                for _ in raw_selected:
                    rec.line(f"[{secret}] {SECRET_SHOW_REASON}")
            else:
                raw_lines, raw_sent = _raw_body(raw_selected, show.raw.diffs, masker, sides, rec)
                if show.raw.options is not None:
                    raw_lines = [raw_options_line(show.raw.options), *raw_lines]
                lines += raw_lines
                sent += raw_sent
    else:
        lines, sent = _raw_body(selected, diffs, masker, sides, rec)
        options_of = _raw_result_of(raw, show) if prefer == "raw" else raw
        if options_of is not None and options_of.options is not None:
            # 単純比較の設定の 1 行(ADR-0166)。件数だけで、利用者の式と置き換える文字は入れない。送った数には数えない
            lines = [raw_options_line(options_of.options), *lines]
    # 全文は差分の後に、同じ masker・sides・rec で作る(同じ値は差分と同じ <secret:N>。数は全文の後で取る)
    after_text = None
    if include_after_text:
        if show is not None and show.method == "both" and secret is not None:
            for _ in after_lines:
                rec.line(f"[{secret}] {SECRET_SHOW_REASON}", context=True)
            after_text = AfterText("", 0, len(after_lines))
        else:
            after_text = _after_text(masker, sides, rec)
    return Payload(source, "\n".join(lines), len(diffs), sent, len(diffs) > max_diffs, rec.result(), after_text)


def build_after_text(
    *,
    before_lines: Sequence[str],
    after_lines: Sequence[str],
    masker: Masker,
    before_source: Sequence[str] | None = None,
    after_source: Sequence[str] | None = None,
    show_command: str | None = None,
) -> AfterText:
    """変更後の全文だけを作る(全部の組をまとめて送った答えへの追加の質問。ADR-0152 決定10)。

    判定は build_payload の全文と同じ(_Sides と _after_text をそのまま使う)。masker は差分の本文を作り直した判定器を渡す
    (同じ値は最初の送信と同じ <secret:N> になる)。
    """
    from driftpilot.llm_analyzer.mask_patterns import secret_show_command
    from driftpilot.segmentation import is_typed_command
    if is_typed_command(show_command) or secret_show_command(show_command) is not None:
        return AfterText("", 0, len(after_lines))
    rec = _Recorder()
    sides = _Sides(before_lines, after_lines, before_source, after_source, masker)
    return _after_text(masker, sides, rec)


# --- 全部の組をまとめて1回で送る(ADR-0152 決定3・決定4・決定9) ---

# 区切りの行と差分の無かったコマンドの行で、コマンドが分からない組の名前
# (REQ-260: 印は言語で 1 つ選ぶ。区切りの行の形は prompt.WHOLE_SEPARATOR_QUOTE が引く形と同じ並び)
WHOLE_UNKNOWN_COMMAND = _M["unknown_command"]
# 判定できずに送らない名前の代わり(差分の文脈の行と同じ文)
WHOLE_NAME_OMITTED = FULL_TEXT_OMITTED
WHOLE_NO_DIFF_HEAD = _M["no_diff_head"]
WHOLE_NO_DIFF_NONE = _M["no_diff_none"]
WHOLE_NAME_SEPARATOR = _M["name_separator"]
_KIND_LABEL = {"config": "config", "show": "show"}


WHOLE_UNKNOWN_DEVICE = _M["unknown_device"]
# 組の機器の名前(変更前, 変更後)。機器の名前を持たない側は None(ADR-0295 決定5。REQ-444)
DevicePair = tuple[str | None, str | None]


@dataclass(frozen=True)
class DeviceCommand:
    """差分の無かったコマンド 1 つ。2 台以上の機器のログのときだけ、機器の名前(変更前, 変更後)を付けて渡す。"""

    command: str | None
    devices: DevicePair


def whole_header(name: str, kind: str, device: str | None = None) -> str:
    """組の区切りの行。name は判定を通した後の名前。device は判定を通した後の機器の名前(2 台以上のときだけ渡す)。"""
    if device is None:
        return _M["whole_header"].format(name=name, kind=kind)
    return _M["whole_header_device"].format(device=device, name=name, kind=kind)


@dataclass(frozen=True)
class WholeSection:
    """全部の組をまとめて送るときの組1つ(ADR-0152 決定3)。行は core の _llm_analysis が analyze に渡すのと同じ。

    command は変更前の区間の元のコマンドの文(コマンド不明は None)、kind は組の種類(分からなければ None)。
    """

    command: str | None
    kind: Literal["config", "show"] | None
    structured: CompareResult | None
    raw: RawCompareResult | None
    show: ShowCompareResult | None
    before_lines: Sequence[str]
    after_lines: Sequence[str]
    before_source: Sequence[str] | None
    after_source: Sequence[str] | None
    show_command: str | None = None
    # config として比べた機種の系統(LlmInputs.platform と同じ)
    platform: str | None = None
    # 組の機器の名前(変更前, 変更後)。2 台以上の機器のログのときだけ入る(None は 1 台以下のログ。区切りの行は今のまま。ADR-0295 決定5)
    devices: DevicePair | None = None


@dataclass(frozen=True)
class WholeBody:
    """全部の組をまとめた差分の本文(ADR-0152 決定3)。body は区切りの行と各組の差分と、最後の「差分の無かったコマンド」の行。

    本文に入れた組が無ければ body は空で、最後の行も作らない(名前だけでは送らない。決定9)。
    件数は差分が1件以上あった組(build_payload が None でない組)の和。sent は本文に入れた組の番号(sections の位置)、
    sources は本文に入れた組の差分の種類(出てきた順、重ねない)。sent_range は組ごとの min(件数, 上限) の和、
    omitted は組ごとに上限を超えて送らなかった件数の和。structured_zero は構造化比較が動いて 0 件の組(行の差分はある)があるか。
    """

    body: str
    sources: tuple[LlmSource, ...]
    diff_total: int
    sent_diffs: int
    sent_range: int
    omitted: int
    truncated: bool
    unsent: Unsent
    sent: tuple[int, ...]
    found: bool
    structured_zero: bool
    # 本文に入れた組の種類(組の順。区切りの行の config / show と同じ。ADR-0152 決定5 の「送る組が全部 show」の判定に使う)
    kinds: tuple[str, ...] = ()
    # 本文に機器の名前を付けた区切りの行があるか(真なら決まりに機器ごとの書き方を足す。ADR-0295 決定5)
    devices: bool = False


def _merge_unsent(parts: Sequence[Unsent]) -> Unsent:
    """組ごとの送らなかったものを足す(形は core.batch_llm._merge_shapes と同じ合算と並び)。"""
    totals: dict[tuple[UnsentKind, str, str], list[int]] = {}
    for part in parts:
        for s in part.shapes:
            count = totals.setdefault((s.kind, s.scope, s.shape), [0, 0])
            count[0] += s.count
            count[1] += s.lines
    shapes = [UnsentShape(kind, scope, shape, c, n) for (kind, scope, shape), (c, n) in totals.items()]
    return Unsent(
        lines=sum(p.lines for p in parts),
        context_lines=sum(p.context_lines for p in parts),
        blocks=sum(p.blocks for p in parts),
        shapes=sorted(shapes, key=lambda s: (-s.count, s.scope, s.shape)),
    )


def _judge_name(command: str | None, masker: Masker, rec: _Recorder, unknown: str = WHOLE_UNKNOWN_COMMAND) -> str:
    """区切りの行と差分の無かったコマンドの行に出す名前(ADR-0152 決定4)。秘密語の判定(masker.judge)を通す。

    送れない名前は WHOLE_NAME_OMITTED にし、送らなかった文脈の行として数える。コマンド不明は WHOLE_UNKNOWN_COMMAND
    (機器の名前なしは unknown に WHOLE_UNKNOWN_DEVICE を渡す)。
    """
    if command is None:
        return unknown
    judged = masker.judge(command, ())
    if judged.text is None:
        rec.line(judged.shape or "", context=True)
        return WHOLE_NAME_OMITTED
    return judged.text


def _judge_device(devices: DevicePair, masker: Masker, rec: _Recorder) -> str:
    """機器の名前の表示(ADR-0295 決定5)。コマンドの名前と同じ判定(_judge_name)を、変更前・変更後の順に通す。

    両側が同じ名前なら 1 つ、違えば「前 → 後」(名前の無い側は WHOLE_UNKNOWN_DEVICE)。送れない名前は WHOLE_NAME_OMITTED。
    """
    before, after = devices
    first = _judge_name(before, masker, rec, WHOLE_UNKNOWN_DEVICE)
    if before == after:
        return first
    return _M["device_arrow"].format(before=first, after=_judge_name(after, masker, rec, WHOLE_UNKNOWN_DEVICE))


def _device_command(command: str | DeviceCommand | None, masker: Masker, rec: _Recorder) -> str:
    """差分の無かったコマンドの行の 1 つ(機器の名前があれば「機器 / コマンド」。機器 → コマンドの順に判定する)。"""
    if not isinstance(command, DeviceCommand):
        return _judge_name(command, masker, rec)
    device = _judge_device(command.devices, masker, rec)
    return _M["device_command"].format(device=device, name=_judge_name(command.command, masker, rec))


def whole_body(
    sections: Sequence[WholeSection],
    masker: Masker,
    max_diffs: int,
    *,
    unchanged: Sequence[str | DeviceCommand | None] = (),
) -> WholeBody:
    """全部の組の差分を1つの本文にする(ADR-0152 決定3・決定4・決定9)。masker は全部の組で1つ(同じ値は同じ <secret:N>)。

    順は固定(追加の質問で作り直すときに同じ番号になるように): 組の順に、区切りの行の名前を判定してから build_payload を呼ぶ。
    build_payload が None の組(差分なし・構造化が 0 件)と、送れる差分が 0 件の組は本文に入れない(その組の名前の記録も数えない)。
    本文に入れた組があるときだけ、最後に unchanged(両側があって差分の無かった組のコマンド)の名前を順に判定して1行足す。
    名前は件数と上限に数えない。

    組が機器の名前(section.devices)を持つときは、区切りの行に機器の名前を付ける(ADR-0295 決定5)。
    機器の名前もコマンドの名前と同じ判定を通し(機器 → コマンドの順)、送れない名前は省略の文にして送らなかった行として数える。
    """
    parts: list[str] = []
    unsents: list[Unsent] = []
    sources: list[LlmSource] = []
    kinds: list[str] = []
    sent: list[int] = []
    diff_total = sent_diffs = sent_range = omitted = 0
    truncated = found = structured_zero = with_devices = False
    for index, section in enumerate(sections):
        names = _Recorder()
        device = _judge_device(section.devices, masker, names) if section.devices is not None else None
        name = _judge_name(section.command, masker, names)
        payload = build_payload(
            structured=section.structured,
            raw=section.raw,
            show=section.show,
            before_lines=section.before_lines,
            after_lines=section.after_lines,
            before_source=section.before_source,
            after_source=section.after_source,
            masker=masker,
            max_diffs=max_diffs,
            show_command=section.show_command,
            platform=section.platform,
        )
        if payload is None:
            if section.raw is not None and section.raw.diffs:
                structured_zero = True
            continue
        found = True
        diff_total += payload.diff_total
        sent_range += min(payload.diff_total, max_diffs)
        omitted += max(0, payload.diff_total - max_diffs)
        truncated = truncated or payload.truncated
        unsents.append(payload.unsent)
        if payload.sent_diffs == 0:
            continue
        sent_diffs += payload.sent_diffs
        unsents.append(names.result())
        kind = section.kind or ("show" if payload.source == "show" else "config")
        kinds.append(kind)
        parts.append("\n".join([whole_header(name, _KIND_LABEL[kind], device), payload.body]))
        with_devices = with_devices or device is not None
        sent.append(index)
        if payload.source not in sources:
            sources.append(payload.source)
    if parts:
        names = _Recorder()
        shown = [_device_command(command, masker, names) for command in unchanged]
        unsents.append(names.result())
        parts.append(WHOLE_NO_DIFF_HEAD + (WHOLE_NAME_SEPARATOR.join(shown) if shown else WHOLE_NO_DIFF_NONE))
    return WholeBody(
        body="\n\n".join(parts),
        sources=tuple(sources),
        diff_total=diff_total,
        sent_diffs=sent_diffs,
        sent_range=sent_range,
        omitted=omitted,
        truncated=truncated,
        unsent=_merge_unsent(unsents),
        sent=tuple(sent),
        found=found,
        structured_zero=structured_zero,
        kinds=tuple(kinds),
        devices=with_devices,
    )


# --- ほかの Pilot へ返す、伏せた差分の本文(ADR-0203 決定5。REQ-286) ---

# masked_payload.txt だけの印。AI に送る本文の印の表(_MARKS_JA・_MARKS_EN。REQ-260 が値を固定している)には足さない
_MASKED_MARKS_JA = {"pair_not_sent": "（AI に送らない組のため省略）"}
_MASKED_MARKS_EN = {"pair_not_sent": "(omitted: this pair is not sent to the AI)"}
_MM = i18n.choose(_MASKED_MARKS_JA, _MASKED_MARKS_EN)
MASKED_FINGERPRINT_LINE = "# masking_fingerprint: {digest}"
MASKED_HEADING = "## {name}"


@dataclass(frozen=True)
class MaskedSection:
    """伏せた本文の組 1 つ。command は変更前の区間の元のコマンドの文(コマンド不明は None)。

    section が None の組は AI に送らない組(見出しと省略の 1 行だけを書く)。
    """

    command: str | None
    section: WholeSection | None
    # 組の機器の名前(変更前, 変更後)。2 台以上の機器のログのときだけ入る。見出しは「## 機器 / コマンド」(ADR-0295 決定5)
    devices: DevicePair | None = None


@dataclass(frozen=True)
class MaskedBody:
    """伏せた差分の本文。text は指紋の行から始まるファイルの中身、not_sent は判定できず送らない側にした行の数。"""

    text: str
    not_sent: int


def masked_body(sections: Sequence[MaskedSection], *, extra_words: Sequence[str] = (), headings: bool) -> MaskedBody:
    """AI に送るときと同じ伏せ方で、差分の本文だけを作る(指示文・前提の文は入れない。AI は呼ばない)。

    判定器は全部の組で 1 つ(同じ値は同じ <secret:N>)。組ごとに build_payload を、その組の差分の件数を上限にして呼ぶ(打ち切らない)。
    headings が真なら、組ごとに「## 名前」の見出しを付ける(名前も秘密語の判定を通す)。本文が空の組は書かない。
    送らない組(section が None)は、見出しと省略の 1 行だけにする。先頭の行は伏せる表の指紋。
    """
    from driftpilot.llm_analyzer.masking import Masker, normalize_words
    from driftpilot.llm_analyzer.mask_patterns import masking_fingerprint
    masker = Masker(secret_words=normalize_words(extra_words))
    parts: list[str] = []
    not_sent = 0
    for item in sections:
        names = _Recorder()
        if not headings:
            name = ""
        elif item.devices is not None:
            name = _device_command(DeviceCommand(item.command, item.devices), masker, names)
        else:
            name = _judge_name(item.command, masker, names)
        heading = [MASKED_HEADING.format(name=name)] if headings else []
        not_sent += names.lines + names.context_lines
        section = item.section
        if section is None:
            parts.append("\n".join([*heading, _MM["pair_not_sent"]]))
            continue
        found = source_of(section.structured, section.raw, section.show)
        payload = build_payload(
            structured=section.structured,
            raw=section.raw,
            show=section.show,
            before_lines=section.before_lines,
            after_lines=section.after_lines,
            before_source=section.before_source,
            after_source=section.after_source,
            masker=masker,
            max_diffs=max(1, len(found[1]) if found is not None else 1),
            show_command=section.show_command,
            platform=section.platform,
        )
        if payload is None:
            continue
        not_sent += payload.unsent.lines + payload.unsent.context_lines
        if payload.sent_diffs == 0 or not payload.body:
            continue
        parts.append("\n".join([*heading, payload.body]))
    first = MASKED_FINGERPRINT_LINE.format(digest=masking_fingerprint().digest)
    return MaskedBody("\n\n".join([first, *parts]) + "\n", not_sent)


# --- config の「道すじ・値」の一覧を伏せる入口(ADR-0223 決定4。REQ-319) ---


@dataclass(frozen=True)
class FactValue:
    """FactMasker.value の答え。sent が偽なら送らない(value は None)。dropped は送らなかった要素・値の数。

    値 1 つの項目は、送れなければ dropped=1。リストの項目は、落とした要素の数が dropped で、残りが無ければ sent は偽。
    """

    sent: bool
    value: Any
    dropped: int


class FactMasker:
    """config の「道すじ・値」の一覧の値を、構造化の差分の値を AI に送るときと同じ決まりで伏せる(ADR-0223 決定4)。

    今の関数(_mask_tree・_block_hit・_key_in_block・_judge_line・_judge_parent)を呼んで包むだけで、新しい決まりは持たない。
    判定器は 1 つ(同じ値は同じ <secret:N>)。lines は区間を選んだ後の本文の行(割れた秘密の行のかたまり・PEM のブロックを求める)。
    """

    def __init__(self, lines: Sequence[str], extra_words: Sequence[str] = (), platform: str | None = None) -> None:
        # platform は読んだ機種の系統。行頭スコープ表で読む機種(checkpoint_gaia・fujitsu_sir)のときだけ、読めなかった行を 2 つの判定で通す(joined_line_unsent)
        from driftpilot.llm_analyzer.masking import Masker, normalize_words
        self._platform = platform
        self._masker = Masker(secret_words=normalize_words(extra_words))
        self._sides = _Sides((), lines, (), lines, self._masker)
        self._rec = _Recorder()

    def value(self, value: Any, path: str) -> FactValue:
        """葉の値 1 つ(値、または値だけのリスト)を伏せる。path は葉の総称のパス(fields.py の書き方)。"""
        masked = _mask_tree(value, path, self._masker, self._sides, self._rec)
        if masked is _DROP or masked is None:
            return FactValue(False, None, 1)
        if isinstance(value, (list, tuple)):
            dropped = len(value) - len(masked)
            return FactValue(bool(masked), masked if masked else None, dropped)
        return FactValue(True, masked, 0)

    def path_unseen(self, parts: Sequence[Any]) -> bool:
        """葉の道すじ(辞書の鍵・欄の名前)に見えない文字があれば、記録して True(unseen_target と同じ決まり。REQ-422)。"""
        if any(isinstance(part, str) and _unseen(part) for part in parts):
            _unseen_drop(self._rec)
            return True
        return False

    def name_in_block(self, name: str) -> bool:
        """名前(ACL の名前・ipsec の塊の鍵の最後の語)がブロックの行の中にあれば、記録して True(_name_in_block と同じ判定)。"""
        hit = _block_hit(name, self._sides, partial=True)
        if hit is None:
            return False
        self._sides.record_block(hit, self._rec)
        return True

    def key_in_block(self, key: str) -> bool:
        """ipsec の塊の鍵の最後の語がブロックの行の中にあれば、記録して True(_key_in_block と同じ)。"""
        return _key_in_block(key, self._sides, self._rec)

    def unparsed(self, lines: Sequence[str]) -> tuple[list[str], int] | None:
        """読めなかった行(祖先の行から順、最後がその行)を判定する(_structured_line の unparsed の枝と同じ順)。

        送る行の並びと、送れず省略の文に置き換えた祖先の数を返す。その行そのものが送れなければ None。
        """
        if not lines:
            return None
        *parents, text = lines
        if joined_line_unsent(parents, text, self._platform, self._masker, self._rec):
            return None
        masked = _judge_line(text, tuple(p.strip() for p in parents), self._masker, self._sides, self._rec)
        if masked is _DROP:
            return None
        shown: list[str] = []
        omitted = 0
        for depth, parent in enumerate(parents):
            judged = _judge_parent(
                parent, tuple(p.strip() for p in parents[:depth]), self._masker, self._sides, self._rec
            )
            if judged is None:
                shown.append(_M["omitted"])
                omitted += 1
            else:
                shown.append(judged.strip())
        return [*shown, str(masked).strip()], omitted
