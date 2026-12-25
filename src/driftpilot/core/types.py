"""core の要求と結果の型(ADR-0015 決定2・決定5)。

要求はパスを持たない。ファイルの読み込みは入口の責務で、core はテキストと表示名の組を受け取る。
結果は警告・注意の文面を持たない(kind と detail の構造だけ)。
"""

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, Literal

if TYPE_CHECKING:
    from driftpilot.diff_engine import (
        CompareResult,
        NormalizationRule,
        RawCompareResult,
        SafetyWarning,
        ShowCompareResult,
    )
    from driftpilot.diff_engine.exposure_check import ExposureNotice, ExposureSide
    from driftpilot.diff_engine.normalization import ExclusionReason
from driftpilot.llm_analyzer.types import LlmAnalysis, SentCompare
from driftpilot.raw_keys import DEFAULT_RAW_OPTIONS, RawOptions
from driftpilot.segmentation import InputNote, Segment, SplitResult

_DIFF_TYPE_NAMES = (
    ("driftpilot.diff_engine", ("CompareResult", "NormalizationRule", "RawCompareResult", "SafetyWarning", "ShowCompareResult")),
    ("driftpilot.diff_engine.exposure_check", ("ExposureNotice", "ExposureSide")),
    ("driftpilot.diff_engine.normalization", ("ExclusionReason",)),
)


def bind_diff_types() -> None:
    """注釈に使う差分の部品の型の名前(上の 8 つ)を、このモジュールの名前として結び付ける(ADR-0290)。

    窓を作るまでに差分の部品(hier_config・pydantic を読む)を読まないよう、注釈のためだけの import は TYPE_CHECKING の下にある。
    保存した結果を開く処理(storage/record.py の from_record)は typing.get_type_hints でこのモジュールの型の注釈を実行時に
    読み解くので、読む前にこれを呼ぶ。何回呼んでも同じ結果(すでに結ばれていれば何もしない)。
    """
    import importlib

    from driftpilot.compare_parts import diff_engine_first

    diff_engine_first()  # 先読みと同時でも行き詰まらないよう、パッケージから先に読む
    namespace = globals()
    for module_name, names in _DIFF_TYPE_NAMES:
        module = importlib.import_module(module_name)
        for name in names:
            namespace[name] = getattr(module, name)


# 結果の JSON 契約の版。上げる条件は docs/notes/req-13-core.md。ここ1か所にだけ置く
SCHEMA_VERSION = "1"

Mode = Literal["structured", "raw", "both"]
KindChoice = Literal["config", "show", "auto"]
Status = Literal["no_difference", "difference", "needs_selection", "error"]
SelectionReason = Literal["segment", "ambiguous_format"]
SideName = Literal["before", "after"]
SIDES: tuple[SideName, ...] = ("before", "after")


@dataclass(frozen=True)
class SideInput:
    """比較の片側。表示名(ファイル名や貼り付けの名前)と、読み込み済みのテキスト。

    notes は読み込みで入力の形を戻した知らせ(文字コードなど。ADR-0138 決定7)。core が警告 input_form にする。
    """

    text: str
    name: str
    notes: tuple[InputNote, ...] = ()


@dataclass(frozen=True)
class SideSelection:
    """区間の選択指定。command は原文の部分一致、number は1始まりの順番。両方なしなら自動(1区間のときだけ)。"""

    command: str | None = None
    number: int | None = None


@dataclass(frozen=True)
class CompareRequest:
    before: SideInput
    after: SideInput
    mode: Mode = "both"
    kind: KindChoice = "config"
    platform: str | None = None
    show_command: str | None = None
    prompt: str | None = None
    before_selection: SideSelection = field(default_factory=SideSelection)
    after_selection: SideSelection = field(default_factory=SideSelection)
    rules: list[NormalizationRule] | None = None  # 読み込み済み
    enabled_rule_ids: list[str] | None = None
    # show の表の比較で値の違いを変更の列にしない列の名前(比較の窓のこの窓だけの設定。REQ-367)。CLI・組のファイルは作らない(いつも空)。
    # raw_options を最後の項目のままにするため、その前に置く(どの呼び出しも名前で渡す)
    skip_columns: tuple[str, ...] = ()
    # 単純比較の設定(ADR-0166)。単純比較だけに効き、構造化比較は変えない
    raw_options: RawOptions = DEFAULT_RAW_OPTIONS


@dataclass(frozen=True)
class SideSegmentation:
    """片側の切り分け結果。selected は選べた区間(選択待ちの側は None)。"""

    name: str
    split: SplitResult
    selected: Segment | None


@dataclass(frozen=True)
class Candidate:
    """選択待ちの候補1件。"""

    side: SideName
    segment: Segment


@dataclass(frozen=True)
class CompareError:
    """status=error の内容。stage は分岐に使える工程名、message は利用者向けの文。"""

    code: str
    stage: str
    message: str
    detail: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ComparisonExclusion:
    """比較から外した値の件数と理由(ADR-0025 決定6)。文面は持たない(入口が reason から作る)。

    rule_id は外したルール、counts は側ごとの当たった行数。どちらかの側が1件以上のときだけ結果に入る。
    """

    reason: ExclusionReason
    rule_id: str
    counts: dict[SideName, int]


@dataclass(frozen=True)
class AutoPlatform:
    """機種を自動にしたときの判定(ADR-0151 決定1・2)。

    used は比較に使った系統(fujitsu_sir・yamaha・fortinet・juniper_junos・paloalto_panos・checkpoint_gaia・f5_bigip。None は指定なし=Cisco 系)。before・after は片側ごとの判定
    (fujitsu_sir・yamaha・fortinet・juniper_junos・paloalto_panos・checkpoint_gaia・f5_bigip・a・None=判定なし)。conflict は両側の判定が違ったこと(AI に送らない)。
    """

    used: str | None
    before: str | None
    after: str | None
    conflict: bool = False


@dataclass(frozen=True)
class AddedCompares:
    """最初の送信で足した別の比較(REQ-449)。title は題、text は送った節の全部(伏せた後。repr に出さない)。"""

    title: str
    text: str = field(repr=False)
    compares: tuple[SentCompare, ...] = ()


@dataclass(frozen=True)
class Conversation:
    """比較の窓での AI とのやり取り(ADR-0179 決定2)。保存の result.conversation に入る。差分の判定には使わない。

    first_request は最初の依頼の文(打った文か「プロンプト『…』で解析」など。決定1)、profile は送り先の AI プロファイルの
    名前だけ(接続先・キー・CLI の場所は入れない)、turns は追加の質問のやり取り (質問, 回答) の順の並び。
    考えている内容(ADR-0169)は入れない。
    """

    first_request: str | None = None
    profile: str | None = None
    turns: tuple[tuple[str, str], ...] = ()
    # 会話に足した差分(REQ-434 / ADR-0285 決定8)。(質問の位置, 題, 送った形の節の文)の並び。質問の位置は turns の番号で、その質問の直前に足した。
    # 足した差分が無い会話は空(保存のバイトは今と同じ)
    added: tuple[tuple[int, str, str], ...] = ()
    # 足した差分のうち、別の比較を足した件(REQ-449)。(質問の位置, 足したタブの並び)。題と文は added の同じ位置の件が持つ
    added_compares: tuple[tuple[int, tuple[SentCompare, ...]], ...] = ()
    # 最初の送信で足した別の比較(REQ-449)。その文は AI に送った文(llm.payload)に入っている。吹き出しと保存にだけ使う
    first_added: AddedCompares | None = None


@dataclass(frozen=True)
class CompareOutcome:
    status: Status
    mode: Mode
    schema_version: str = SCHEMA_VERSION
    kind: Literal["config", "show"] | None = None
    has_diff: bool = False
    segmentation: dict[SideName, SideSegmentation] | None = None
    structured: CompareResult | None = None
    raw: RawCompareResult | None = None
    show: ShowCompareResult | None = None
    default_exposure: dict[SideName, ExposureSide] | None = None
    warnings: list[SafetyWarning] = field(default_factory=list)
    notices: list[ExposureNotice] = field(default_factory=list)
    candidates: list[Candidate] = field(default_factory=list)
    selection_reason: SelectionReason | None = None
    selection_detail: dict[str, Any] = field(default_factory=dict)
    error: CompareError | None = None
    # LLM 解析の注釈(ADR-0018 決定5)。差分の判定には使わない。比較まで進まなかった結果では None
    llm: LlmAnalysis | None = None
    # 比較から外した値(FortiGate の再暗号化される値など。ADR-0025 決定6)。黙って無視しないために件数を返す
    exclusions: list[ComparisonExclusion] = field(default_factory=list)
    # 機種を自動にして config と決まったときの判定(ADR-0151)。自動でないとき・show のときは None
    auto_platform: AutoPlatform | None = None
    # 比較の窓での AI とのやり取り(ADR-0179 決定2)。保存するときだけ窓が入れる。core は入れない(いつも None)
    conversation: Conversation | None = None


class CompareCancelled(Exception):
    """should_cancel が真を返したときに送出する。status は増やさない。"""
