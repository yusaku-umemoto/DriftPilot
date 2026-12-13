"""比較の窓の保存・HTML と CSV の出力のうち、渡した値だけで決まる部分(ADR-0265 決定2 / REQ-405)。

窓(CompareApi)の値・ロック・ダイアログには触らない。compare_api・session・threading・webview・wx は読まない。
窓に残すのは、ロックの中で読む → ロックの外でダイアログを待つ → もう一度確かめる、という流れと、窓の値の書き換え・知らせの組み立て。

- save_file(payload, target, lines=...): 3 つの保存(1 つの結果・まとめての結果・保存し直し)に共通の書き出し。
  書けたときの状態の文か、失敗の文を FileResult で返す。上書きしない決まりは storage と batch_io が守る
- report_plan(...): 1 組の結果か、まとめての結果かで、報告書の作り手と AI の解析の一覧を決める。
  渡すのはロックの中で写した値だけ(やり取りは list の写し)
- write_report(plan, kind, saved_at, target, ...): 報告書の組み立てと書き出し(窓はロックの外で呼ぶ)。
  伏せるときは秘密の語で伏せ、伏せられなければ書かない。伏せずに出すときは語を使わない(ADR-0257)
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime
from functools import partial
from pathlib import Path
from typing import Any

from driftpilot.batch_io import ResultsWriteError, write_new_bytes
from driftpilot.core import CompareOutcome, MultiCompareOutcome
from driftpilot.llm_analyzer.types import LlmAnalysis
from driftpilot.messages import EXPORT_REDACT_FAILED, export_saved, export_saved_unmasked, saved_notice
from driftpilot.screen_model.model import (
    RedactError,
    Report,
    ScreenInput,
    attachments_sent_multi,
    attachments_sent_outcome,
    compare_report,
    export_bytes,
    export_words,
    multi_report,
    save_multi,
    save_result,
    whole_holder,
)
from driftpilot.storage import StorageError


@dataclass(frozen=True)
class FileResult:
    """書き出しの結果。status(書けたときの状態の文)と failure(失敗の文)のどちらか一方だけが入る。"""

    status: str | None = None
    failure: str | None = None


def save_file(payload: Any, target: str | Path, *, lines: bool) -> FileResult:
    """保存を書く。lines が偽なら 1 つの結果(save_result の記録)、真ならまとめての結果(save_multi の行の並び。.jsonl)。

    失敗(上書きしない・書けない)は failure に例外の文を入れて返す。窓の値には触らない。
    """
    if lines:
        try:
            written = save_multi(payload, target)
        except ResultsWriteError as exc:
            return FileResult(failure=str(exc))
        return FileResult(status=saved_notice(written))
    try:
        saved = save_result(payload, target)
    except StorageError as exc:
        return FileResult(failure=str(exc))
    return FileResult(status=saved)


@dataclass(frozen=True)
class ReportPlan:
    """報告書の作り手(build は words を受け取って Report を作る)と、秘密の語を集める AI の解析の一覧。"""

    build: Callable[..., Report]
    analyses: list[LlmAnalysis | None]


def report_plan(
    inp: ScreenInput,
    *,
    outcome: CompareOutcome | None,
    multi: MultiCompareOutcome | None,
    turns: list[tuple[str, str]],
    first_request: str | None,
    held: int | None,
    masked: bool,
    attachments_sent: bool = False,
) -> ReportPlan:
    """1 組の結果(outcome)か、まとめての結果(multi)かで、報告書の作り手と AI の解析の一覧を決める。

    1 組のとき、最初の依頼の文も AI の答えの前に出す(ADR-0179 決定1)。
    まとめてのとき、やり取りは全体で 1 つ。全体の答えを入れた組(whole_holder)の行に付け、無ければ
    held(組を選んで聞いた答えの組。REQ-312 §4.3)の行に付ける。どちらも無ければ付けない(ADR-0152 決定7・決定10)。
    どちらの結果も無いときは ValueError(窓は出力してよいか確かめてから呼ぶ)。
    attachments_sent が真(続けての質問でファイルのままの添付を渡した会話。REQ-423)なら、やり取りを付ける組の解析に
    伏せていない添付の印を付けてから作る(伏せる出力はその答えとやり取りを入れない)。
    """
    if outcome is not None:
        if attachments_sent:
            outcome = attachments_sent_outcome(outcome)
        build = partial(compare_report, inp, outcome, turns=turns, first_request=first_request, masked=masked)
        return ReportPlan(build=build, analyses=[outcome.llm])
    if multi is None:
        raise ValueError("no result to report")
    if attachments_sent:
        multi = attachments_sent_multi(multi, held)
    analyses = [*(pair.outcome.llm for pair in multi.pairs), multi.llm]
    holder = whole_holder(multi)
    if holder is None:
        holder = held
    turns_of: Mapping[int, Sequence[tuple[str, str]]] = {holder: turns} if holder is not None else {}
    first_requests: Mapping[int, str | None] = {holder: first_request} if holder is not None else {}
    build = partial(multi_report, inp, multi, turns=turns_of, first_requests=first_requests, masked=masked)
    return ReportPlan(build=build, analyses=analyses)


def write_report(
    plan: ReportPlan,
    kind: str,
    saved_at: datetime,
    target: str | Path,
    *,
    masked: bool,
    settings_words: Sequence[str] | None,
) -> FileResult:
    """報告書を組み立てて、新しいファイルに書く(上書きしない)。

    settings_words は今の設定の秘密の語。伏せずに出すとき(settings_words が None)は語を使わない(ADR-0257 決定2)。
    伏せられなければ(RedactError)書かず、行の中身を入れない決まった文で失敗にする。
    """
    words = export_words(settings_words, plan.analyses) if settings_words is not None else []
    try:
        data = export_bytes(plan.build(words=words), kind, saved_at)
    except RedactError:
        return FileResult(failure=EXPORT_REDACT_FAILED)
    try:
        written = write_new_bytes(data, target)
    except ResultsWriteError as exc:
        return FileResult(failure=str(exc))
    return FileResult(status=export_saved(written) if masked else export_saved_unmasked(written))
