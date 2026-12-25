"""比べるための区切り(ADR-0295 決定1・2。REQ-444)。

複数の機器が入ったログは、先に機器ごとに分けてから `split_log` に通す(区間の番号は通しで付け直し、区間に機器の名前を入れる)。
機器と数える名前は `devices.split_by_counted_device` の決まり。プロンプトを利用者が指定したとき・機器が 2 台未満のときは、
今の `split_log` をそのまま呼ぶ(1 台以下のログの結果は 1 文字も変えない)。メモリーの中だけで行い、ファイルは書かない。
機器を見つける処理は 1 つの文につき 1 回だけ(ADR-0258 の「1 回だけ作って渡す」を守る。値は呼び出しの中の変数にだけ持つ)。

2 台以上のログでは、機器ごとに、区間にならない「出力の無いコマンド」を 1 つの区間に集めて最後に足す(ADR-0295 の 2026-12-24 の追記)。
打った設定だけが違う機器・打った設定しか無い機器が、比べる対象から黙って消えないため。もう片方が 1 台のログでも同じにそろえる(`align_sides`)。
両側とも、数えた機器が 1 台以下なら足さない(今の `split_log` のまま)。

devices.py は splitter を読むので、輪にならないようにこのファイルに分けた。
"""

import dataclasses
from collections.abc import Sequence
from dataclasses import dataclass

from driftpilot import i18n
from driftpilot.segmentation.devices import prompt_device, split_by_counted_device
from driftpilot.segmentation.error_output import is_error_output
from driftpilot.segmentation.joined_commands import is_quiet
from driftpilot.segmentation.splitter import PromptSource, Segment, SplitResult, split_log, split_log_silent

# 出力の無いコマンドを集めた区間の、コマンドの名前
_TEXTS_JA = {"typed_command": "（出力の無いコマンド）"}
_TEXTS_EN = {"typed_command": "(commands with no output)"}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)
TYPED_COMMAND = _T["typed_command"]
_TYPED_COMMANDS = frozenset({_TEXTS_JA["typed_command"], _TEXTS_EN["typed_command"]})
# 集めないコマンド(小文字)。ログの取り方・モードの出入りだけで、機器を変えない。画面の行数などは is_quiet で見る
_SESSION_COMMANDS = frozenset({"exit", "quit", "logout", "logoff", "end", "return", "enable", "en", "disable"})


def is_typed_command(command: str | None) -> bool:
    """出力の無いコマンドを集めた区間の名前か(どちらの言語で比べた結果でも当たる)。

    AI に送る文・マスキングした出力を作る側が、この区間の本文を 1 行も出さないために使う。端末で 1 行ずつ打った設定は字下げが無く、
    `vrrp 1` の下の `authentication text …` のような、親の行で見分ける秘密を見落とすため(ADR-0295 の 2026-12-24 の追記)。
    """
    return command in _TYPED_COMMANDS


@dataclass(frozen=True)
class CompareSplit:
    """比べるための区切りの結果と、数えた機器の名前(ログに最初に出た順)。

    devices は、2 台以上のとき全部の名前。1 台のときはその名前(機器が見つからなくても、区切りがプロンプトを採れたときはその名前)、
    見つからないとき・プロンプトを指定したときは空。
    split.segments の機器の名前(Segment.device)は、2 台以上のときだけ入る。
    typed は、1 台のログの出力の無いコマンドを集めた区間(split.segments には入れない。相手の側が 2 台以上のとき align_sides が足す)。
    """

    split: SplitResult
    devices: tuple[str, ...]
    typed: Segment | None = None

    @property
    def multi(self) -> bool:
        return len(self.devices) >= 2


def _prompt_given(prompt: str | Sequence[str] | None) -> bool:
    if isinstance(prompt, str):
        return bool(prompt)
    return any(p for p in (prompt or ()))


def _typed_segment(result: SplitResult, silent: Sequence[str]) -> Segment | None:
    """機器 1 台分の、出力の無いコマンドを集めた区間(コマンドを打った順に 1 行ずつ)。集めるものが無ければ None。

    ログの取り方だけのコマンド(exit・terminal length 0 など)は入れない。
    ただし、比べる区間(エラーの出力でない区間)が 1 つも無い機器は、機器ごと結果から消えないように、打ったコマンドを全部入れて必ず作る。
    """
    lines = tuple(c for c in silent if c.lower() not in _SESSION_COMMANDS and not is_quiet(c))
    if not lines:
        if any(not is_error_output(seg) for seg in result.segments):
            return None
        lines = tuple(silent)
    return Segment(len(result.segments) + 1, TYPED_COMMAND, (), lines, len(lines), typed=True)


def split_devices(text: str, prompt: str | Sequence[str] | None = None) -> CompareSplit:
    """比べるための区切りと機器の名前を返す(機器を見つけるのは 1 回)。"""
    if _prompt_given(prompt):
        return CompareSplit(split_log(text, prompt), ())
    parts = split_by_counted_device(text)
    if len(parts) < 2:
        result, silent = split_log_silent(text)
        name = parts[0].hostname if parts else prompt_device(result.prompts)
        if name is None:
            return CompareSplit(result, ())
        return CompareSplit(result, (name,), _typed_segment(result, silent))
    segments: list[Segment] = []
    prompts: list[str] = []
    sources: list[PromptSource] = []
    marks = 0
    for part in parts:
        result, silent = split_log_silent(part.text)
        typed = _typed_segment(result, silent)
        for seg in (*result.segments, *(() if typed is None else (typed,))):
            segments.append(dataclasses.replace(seg, number=len(segments) + 1, device=part.hostname))
        prompts += [p for p in result.prompts if p not in prompts]
        sources.append(result.prompt_source)
        marks += result.pager_marks
    source: PromptSource = "auto" if "auto" in sources else "none"
    return CompareSplit(SplitResult(tuple(prompts), source, tuple(segments), marks), tuple(part.hostname for part in parts))


def align_sides(before: CompareSplit, after: CompareSplit) -> tuple[CompareSplit, CompareSplit]:
    """片側だけが 2 台以上のとき、1 台の側にも出力の無いコマンドの区間を足して、同じ形で比べられるようにする。ほかのときはそのまま。"""
    if not (before.multi or after.multi):
        return before, after
    return _with_typed(before), _with_typed(after)


def _with_typed(side: CompareSplit) -> CompareSplit:
    if side.typed is None:
        return side
    split = dataclasses.replace(side.split, segments=(*side.split.segments, side.typed))
    return dataclasses.replace(side, split=split, typed=None)


def split_for_compare(text: str, prompt: str | Sequence[str] | None = None, *, other_multi: bool = False) -> SplitResult:
    """片側だけの、比べるための区切り。引数と返す値は `split_log` と同じ(2 台以上のときだけ機器ごとに分ける)。

    other_multi は、もう片方が 2 台以上のログか(真なら、1 台の側にも `align_sides` と同じ区間を足す)。
    """
    side = split_devices(text, prompt)
    return (_with_typed(side) if other_multi else side).split
