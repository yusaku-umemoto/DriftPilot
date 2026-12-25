"""比較の窓の「状態の変化」のタブの値と処理を持つ部品(REQ-407 / ADR-0266 決定1・5。ADR-0265 の考え)。

compare_api.py の CompareApi から、要約のための値と処理を出したもの。CompareApi は呼ぶだけにする。

- summarizing: 比べる関数を包む。比べ終わった後、同じ裏の処理の中(窓のロックの外)で、組ごとに読む(core.state_summary.read_pair)。
  組の境目で中止を見る。比較の結果は変えない。読みの失敗・想定外の例外は比較を失敗にしない
- StateSummaryState: 窓が持つ値(組ごとの読み・まとめた要約・行の番号)。メモリだけに持ち、設定・ui-state.json・保存・報告書には書かない
- 画面に渡す値(題・行・「ほか N 行」・0 行の文・要約に入らない違いの 1 行)と、その文の組み立て。値は渡された要約だけで決まる
- ロックは窓が取る。この部品は compare_api・session・threading・webview を読まない
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from driftpilot.core import CompareCancelled, CompareOutcome, MultiCompareOutcome
from driftpilot.core.state_summary import (
    REASON_ERROR,
    PairKey,
    PairReading,
    StateSummary,
    build_summary,
    read_pair,
    target_kind,
)
from driftpilot.messages import (
    STATE_VALUE_NONE,
    cli_render_device_command,
    cli_render_device_pair,
    STATE_VALUE_PRESENT,
    state_command_label,
    state_empty,
    state_kind_label,
    state_more_rows,
    state_others,
    state_prefix_count,
    state_route_value,
    state_tab_title,
)

# 表に出す行の上限(これを超えた分は「ほか N 行」にする。ADR-0266 決定5)
STATE_ROW_LIMIT = 1000

_FAILED = PairReading("failed", reason=REASON_ERROR)


@dataclass(frozen=True)
class Summarized:
    """summarizing が返す値。outcome は比べる関数の結果そのまま。readings は今回読んだ組の読み。

    readings が None なのは、読みを作れなかった(想定外の例外)か、まとめての比較の結果ではないとき(要約なし)。
    """

    outcome: Any
    readings: dict[PairKey, PairReading] | None


class _NotRead:
    """「読みを作る回ではなかった」ことを表す印(AI だけの回など、要約を今のまま残す)。"""

    def __repr__(self) -> str:
        return "NOT_READ"


NOT_READ: Any = _NotRead()


def _pair_key(pair: Any) -> PairKey:
    return (pair.before_number, pair.after_number)


def _is_target(pair: Any) -> bool:
    """対象のコマンドの show の組か(core.state_summary.read_pairs と同じ決まり)。"""
    return pair.request.kind == "show" and pair.command is not None and target_kind(pair.command) is not None


def _read_one(pair: Any) -> PairReading:
    """1 組を読む。本文は組の結果の選んだ区間から取る(REQ-406 のテストと同じ取り方)。誤りはその組だけ「要約できなかった」にする。"""
    try:
        segmentation = pair.outcome.segmentation
        before = segmentation["before"].selected.text
        after = segmentation["after"].selected.text
        return read_pair(
            before, after, command=pair.command, platform=pair.request.platform, options=pair.request.raw_options
        )
    except Exception:  # noqa: BLE001 - 要約の失敗で比較を失敗にしない(ADR-0266 決定1)。その組だけ要約できなかったことにする
        return _FAILED


def read_new_pairs(
    outcome: MultiCompareOutcome,
    known: Mapping[PairKey, PairReading],
    should_cancel: Callable[[], bool] | None,
) -> dict[PairKey, PairReading]:
    """known に無い対象の組だけを読む。組の境目で中止を見て、中止なら CompareCancelled を出す。"""
    readings: dict[PairKey, PairReading] = {}
    for pair in outcome.pairs:
        if should_cancel is not None and should_cancel():
            raise CompareCancelled()
        key = _pair_key(pair)
        if key in known or key in readings or not _is_target(pair):
            continue
        readings[key] = _read_one(pair)
    return readings


def summarizing(
    runner: Callable[..., Any], known: Mapping[PairKey, PairReading] | None = None
) -> Callable[..., Summarized]:
    """比べる関数を包む。比べ終わった後(CompareWorker の同じスレッドの中)に、まとめての比較の結果なら組ごとに読む。

    known は「もう読んだ組」(読み直さない)。1 区間どうしの比較の結果では読まない。中止(CompareCancelled)はそのまま出す
    (窓は今と同じ中止の動きになる)。runner の例外もそのまま出す。読みの想定外の例外は readings=None(要約なし)にして、
    比較の結果はそのまま返す。
    """
    already: Mapping[PairKey, PairReading] = dict(known) if known else {}

    def run(request: Any, **kwargs: Any) -> Summarized:
        outcome = runner(request, **kwargs)
        if not isinstance(outcome, MultiCompareOutcome):
            return Summarized(outcome, None)
        try:
            readings: dict[PairKey, PairReading] | None = read_new_pairs(
                outcome, already, kwargs.get("should_cancel")
            )
        except CompareCancelled:
            raise
        except Exception:  # noqa: BLE001 - 要約の失敗で比較を失敗にしない(ADR-0266 決定1)
            readings = None
        return Summarized(outcome, readings)

    return run


def unwrap(value: Any) -> tuple[CompareOutcome | MultiCompareOutcome, Any]:
    """CompareWorker の結果をほどく。包んでいない回は (結果そのまま, NOT_READ)。"""
    if isinstance(value, Summarized):
        return value.outcome, value.readings
    return value, NOT_READ


# --- 文の組み立て(渡した値だけで決まる) ---

# 隣接の種類の前に付ける名前。読めた対象のコマンドの名前(command_key の形)に入っている語で決める
_PROTOCOLS = ("ospf", "bgp", "eigrp")


def neighbor_protocol(command: str | None) -> str:
    """隣接の行のコマンドから OSPF・BGP・EIGRP を返す。分からなければ空の文字。"""
    spec = target_kind(command)
    if spec is None or spec.kind != "neighbor":
        return ""
    return next((name.upper() for name in _PROTOCOLS if name in spec.key.split()), "")


def value_text(value: "str | tuple[str, ...] | None") -> str:
    """セルの値の文。無い側は「（なし）」、状態の列が無くてある側(空の文字・次の宛先が空の経路)は「あり」、
    経路の次の宛先の並びは「A 経由」、ほかの文字は元のまま。"""
    if value is None:
        return STATE_VALUE_NONE
    if isinstance(value, tuple):
        return state_route_value(value) if value else STATE_VALUE_PRESENT
    return value if value != "" else STATE_VALUE_PRESENT


def _neighbor_value(value: "str | tuple[str, ...] | None") -> str:
    """隣接の値。数だけなら BGP の受けた経路の数(つながっている)なので、そう書く。"""
    text = value_text(value)
    return state_prefix_count(text) if text.isdigit() else text


def row_payload(row: Any) -> dict[str, str]:
    """要約の 1 行を、画面に渡す形(どれも文字)にする。隣接は種類に OSPF・BGP・EIGRP を付け、数だけの状態は何の数かを書く。

    複数の機器のログ(row.devices がある行)だけ、機器の名前の項目 device を足す(前と後で違えば「R1 → R2」。ADR-0295 決定5。REQ-445)。
    """
    neighbor = row.kind == "neighbor"
    payload = {
        "kind": state_kind_label(row.kind, neighbor_protocol(row.command) if neighbor else ""),
        "target": row.target,
        "before": _neighbor_value(row.before) if neighbor else value_text(row.before),
        "after": _neighbor_value(row.after) if neighbor else value_text(row.after),
        "command": state_command_label(row.command or "", row.merged),
    }
    if getattr(row, "devices", None) is not None:
        payload["device"] = cli_render_device_pair(*row.devices)
    return payload


def has_devices(summary: StateSummary) -> bool:
    """要約が複数の機器のログのものか(行か「要約に入らない違い」が機器の名前を持つ)。"""
    return bool(summary.other_devices) or any(row.devices is not None for row in summary.rows)


def tab_title(summary: StateSummary | None) -> str | None:
    """タブの題。要約が無い・読めた対象の組が 0 のときは None(タブを出さない)。N は 1,000 行で切る前の行の総数。"""
    if summary is None or summary.read_count == 0:
        return None
    return state_tab_title(len(summary.rows))


def rows_payload(summary: StateSummary | None) -> dict[str, Any]:
    """表の中身。rows は先頭の STATE_ROW_LIMIT 行、more は超えたときの「ほか N 行」、empty は 0 行のときの文、
    others は要約に入らない違いの 1 行(無ければ None)。

    複数の機器のログのときだけ、devices(真)を足し、行に device、「要約に入らない違い」の名前を「R1 / show x」の形にする(REQ-445)。
    """
    if summary is None:
        return {"rows": [], "more": None, "empty": None, "others": None}
    total = len(summary.rows)
    names = list(summary.other_commands)
    with_devices = has_devices(summary)
    if with_devices and len(summary.other_devices) == len(names):
        names = [
            cli_render_device_command(cli_render_device_pair(*devices), name)
            for name, devices in zip(names, summary.other_devices, strict=True)
        ]
    payload = {
        "rows": [row_payload(row) for row in summary.rows[:STATE_ROW_LIMIT]],
        "more": state_more_rows(total - STATE_ROW_LIMIT) if total > STATE_ROW_LIMIT else None,
        "empty": state_empty(summary.read_count) if total == 0 else None,
        "others": state_others(names) if names else None,
    }
    if with_devices:
        payload["devices"] = True
    return payload


# --- 窓が持つ値 ---


class StateSummaryState:
    """組ごとの読み・まとめた要約・行の番号。メモリだけ。

    読みの鍵は区間の番号の組(組の番号は選び直しで振り直されるが、区間の番号は変わらない)。
    revision は、まとめを作り直す・消すたびに進める(画面は変わったときだけ行を取り直す)。クリアでも戻さない。
    """

    def __init__(self) -> None:
        self._readings: dict[PairKey, PairReading] = {}
        self._summary: StateSummary | None = None
        self._revision = 0

    def __eq__(self, other: object) -> bool:
        """持っている値(読みと要約)が同じか。番号は比べない(TableFilters と同じ。クリアが新しい窓と同じ状態に戻ったかを確かめるのに使う)。"""
        if not isinstance(other, StateSummaryState):
            return NotImplemented
        return self._readings == other._readings and self._summary == other._summary

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        return f"StateSummaryState(readings={len(self._readings)}, summary={self._summary!r})"

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def summary(self) -> StateSummary | None:
        return self._summary

    def reset(self) -> None:
        """読みも要約も消す(クリア・新しい 1 組の結果・保存した結果を開く・まとめの結果を消すとき)。番号は進める。"""
        self._readings = {}
        self._summary = None
        self._revision += 1

    def replace(self, outcome: MultiCompareOutcome, readings: Mapping[PairKey, PairReading]) -> None:
        """新しく比べた結果。読みを入れ替えて、まとめを作る。"""
        self._readings = dict(readings)
        self._build(outcome)

    def merge(self, outcome: MultiCompareOutcome, readings: Mapping[PairKey, PairReading]) -> None:
        """手で組にした・組を戻した回。読みに足して、まとめ直す。"""
        self._readings.update(readings)
        self._build(outcome)

    def rebuild(self, outcome: MultiCompareOutcome) -> None:
        """組を外す・対象から外す・区間を戻すとき。読み直さず、まとめだけを作り直す。"""
        self._build(outcome)

    def finish(self, outcome: MultiCompareOutcome, readings: Any, *, merge: bool) -> None:
        """比べ終わったとき(窓の _done_multi)に呼ぶ。readings は summarizing が読んだ値。

        NOT_READ(AI だけの回・自動送信。包まなかった回)は今の要約を残す。None(読みを作れなかった)は消す。
        ほかは、merge が真(手で組にした・組を戻した回)なら足し、偽(新しく比べた回)なら入れ替える。
        """
        if readings is NOT_READ:
            return
        if readings is None:
            self.reset()
        elif merge:
            self.merge(outcome, readings)
        else:
            self.replace(outcome, readings)

    def known(self) -> dict[PairKey, PairReading]:
        """裏の処理に渡す、読みの写し(裏の処理が読んでいる間に窓の値を触らせない)。"""
        return dict(self._readings)

    def _build(self, outcome: MultiCompareOutcome) -> None:
        try:
            self._summary = build_summary(outcome, self._readings)
        except Exception:  # noqa: BLE001 - まとめの失敗で比較の結果を壊さない。タブを出さない
            self._summary = None
        self._revision += 1

    # --- 画面に渡す値 ---

    def title(self) -> str | None:
        return tab_title(self._summary)

    def has_rows(self) -> bool:
        return self.title() is not None and self._summary is not None and len(self._summary.rows) > 0

    def payload(self) -> dict[str, Any]:
        return {"revision": self._revision, **rows_payload(self._summary)}
