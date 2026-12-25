"""比較の画面のタブの名前と印を決める(ADR-0294 決定1・2 / REQ-447 §4)。窓を知らない。

- 名前は、変更後の機器の名前。無ければ変更前の機器の名前、それも無ければ変更後のファイルの名前、変更前のファイルの名前、
  何も無ければ「新しい比較」。2 台以上のログは「<1 台目> ほか N 台」
- 機器の名前は、今ある見分けだけを使う(ログのプロンプト。ADR-0295 の数え方。無ければ config の hostname の 1 つの値)
- 印は 1 つだけ。順は 誤り → 比較中か順番待ち → AI の返事待ち → 新しい返事 → 差分の件数
"""

import re
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from driftpilot.batch_io import counted_devices
from driftpilot.batch_io.hostnames import hostnames_in
from driftpilot.messages import (
    COMPARE_TAB_CONFIRM_WAITING,
    COMPARE_TAB_DEVICES,
    COMPARE_TAB_MARK_AI,
    COMPARE_TAB_MARK_COMPARING,
    COMPARE_TAB_MARK_DIFFS,
    COMPARE_TAB_MARK_ERROR,
    COMPARE_TAB_MARK_NEW,
    COMPARE_TAB_MARK_QUEUED,
    COMPARE_TAB_NEW_NAME,
    COMPARE_TAB_NUMBERED_NAME,
    COMPARE_TAB_SAME_NAME,
    COMPARE_TAB_SAVED_NAME,
    COMPARE_TAB_TITLE_AFTER,
    COMPARE_TAB_TITLE_BEFORE,
)
from driftpilot.screen_model.model import SideSource

MARK_ERROR = "error"
MARK_COMPARING = "comparing"
MARK_QUEUED = "queued"
MARK_AI = "ai"
MARK_NEW = "new"
MARK_DIFFS = "diffs"

_SEPARATORS = re.compile(r"[\\/]")


@dataclass(frozen=True, repr=False)
class TabFacts:
    """タブの行に要る事実(CompareApi が返す。読むだけ)。入力の文と答えの中身は repr に出さない。

    before・after は今の入力。saved_names は開いた保存の結果にあるファイルの名前(開いていなければ None)。
    answer は届いた AI の答えの目印(答えが無ければ None。新しい返事の見分けに使う)。
    needs_confirm は閉じる前に確かめるか(結果か AI の会話がある)。
    """

    before: SideSource | None = None
    after: SideSource | None = None
    saved_names: tuple[str, str] | None = None
    failed: bool = False
    comparing: bool = False
    queued: bool = False
    ai_waiting: bool = False
    confirm_waiting: bool = False
    diffs: int | None = None
    answer: tuple[object, ...] | None = None
    needs_confirm: bool = False


@dataclass(frozen=True)
class TabMark:
    kind: str
    text: str


def device_names(text: str) -> tuple[str, ...]:
    """入力の文の機器の名前(出た順)。分からなければ空。"""
    names = counted_devices(text)
    if names:
        return names
    found = hostnames_in(text)
    return (found.pop(),) if len(found) == 1 else ()


def _base_name(value: str) -> str:
    return _SEPARATORS.split(value)[-1]


def file_name(source: SideSource | None) -> str | None:
    """入力のファイルの名前(フォルダーは外す)。ファイルでない入力(貼り付け)は None。"""
    if source is None or source.path is None:
        return None
    return source.path.name


def _files(facts: TabFacts) -> tuple[str | None, str | None]:
    """(変更後のファイルの名前, 変更前のファイルの名前)。開いた保存の結果では、保存にある名前。"""
    if facts.saved_names is not None:
        before, after = facts.saved_names
        return _base_name(after) or None, _base_name(before) or None
    return file_name(facts.after), file_name(facts.before)


def tab_name(facts: TabFacts, after_devices: Sequence[str] = (), before_devices: Sequence[str] = ()) -> str:
    """タブの名前(同じ名前のタブの見分けは tab_names が足す)。"""
    devices = () if facts.saved_names is not None else (after_devices or before_devices)
    if devices:
        if len(devices) == 1:
            return devices[0]
        return COMPARE_TAB_DEVICES.format(name=devices[0], rest=len(devices) - 1)
    after, before = _files(facts)
    return after or before or COMPARE_TAB_NEW_NAME


def tab_names(entries: Sequence[tuple[str, TabFacts]]) -> list[str]:
    """(名前, 事実) の並びから、出す名前の並び。同じ名前が 2 つ以上あれば、ファイルの名前を添える。それでも同じで、
    フォルダーが違えば、ファイルの名前の前にフォルダーの名前を付ける(「02_x/after.txt」)。
    保存した結果を開いたタブは、見分けた後の名前の頭に「保存: 」を付ける(後ろが切れても残るように。REQ-448 §4)。
    そこまでしても同じ名前が残れば、2 つ目から並びの順の番号を付ける(ADR-0294 の 2026-12-25 の追記)。"""
    counts = Counter(name for name, _facts in entries)
    result = []
    for name, facts in entries:
        after, before = _files(facts)
        file = after or before
        if counts[name] > 1 and file is not None and file != name:
            name = COMPARE_TAB_SAME_NAME.format(name=name, file=file)
        result.append(name)
    longer = [_with_folder(name, facts) for name, (_name, facts) in zip(result, entries)]
    # フォルダーの名前を付けて違いが出るときだけ付ける(同じファイルを 2 回開いたときは付けない)
    kinds: dict[str, set[str]] = {}
    for name, long in zip(result, longer):
        kinds.setdefault(name, set()).add(long)
    told = [long if len(kinds[name]) > 1 else name for name, long in zip(result, longer)]
    return _numbered(
        [
            COMPARE_TAB_SAVED_NAME.format(name=name) if facts.saved_names is not None else name
            for name, (_name, facts) in zip(told, entries)
        ]
    )


def _numbered(names: Sequence[str]) -> list[str]:
    """同じ名前の 2 つ目から「R9 (2)」「R9 (3)」にする。1 つ目と、1 つしかない名前は変えない。

    番号を付けた名前がほかのタブの名前と同じになるときは、その番号を飛ばす。
    """
    used = set(names)
    seen: set[str] = set()
    result = []
    for name in names:
        if name in seen:
            number = 2
            while COMPARE_TAB_NUMBERED_NAME.format(name=name, number=number) in used:
                number += 1
            name = COMPARE_TAB_NUMBERED_NAME.format(name=name, number=number)
            used.add(name)
        seen.add(name)
        result.append(name)
    return result


def _with_folder(name: str, facts: TabFacts) -> str:
    """名前の中のファイルの名前の前に、入っているフォルダーの名前を付ける。ファイルでない入力・開いた保存の結果ではそのまま。"""
    if facts.saved_names is not None:
        return name
    source = facts.after if file_name(facts.after) is not None else facts.before
    file = file_name(source)
    if source is None or source.path is None or file is None or file not in name or not source.path.parent.name:
        return name
    head, _found, tail = name.rpartition(file)
    return f"{head}{source.path.parent.name}/{file}{tail}"


def tab_title(name: str, facts: TabFacts) -> str:
    """タブの title(名前の全部と、変更前と変更後のファイル。確認を待っていれば、その文も)。"""
    lines = [name]
    if facts.saved_names is not None:
        before, after = facts.saved_names
    else:
        before = facts.before.name if facts.before is not None else ""
        after = facts.after.name if facts.after is not None else ""
    if before:
        lines.append(COMPARE_TAB_TITLE_BEFORE.format(name=before))
    if after:
        lines.append(COMPARE_TAB_TITLE_AFTER.format(name=after))
    if facts.confirm_waiting:
        lines.append(COMPARE_TAB_CONFIRM_WAITING)
    return "\n".join(lines)


def tab_mark(facts: TabFacts, unread: bool) -> TabMark | None:
    """タブの印(一度に 1 つ)。無ければ None。"""
    if facts.failed:
        return TabMark(MARK_ERROR, COMPARE_TAB_MARK_ERROR)
    if facts.comparing:
        return TabMark(MARK_COMPARING, COMPARE_TAB_MARK_COMPARING)
    if facts.queued:
        return TabMark(MARK_QUEUED, COMPARE_TAB_MARK_QUEUED)
    if facts.ai_waiting:
        return TabMark(MARK_AI, COMPARE_TAB_MARK_AI)
    if unread:
        return TabMark(MARK_NEW, COMPARE_TAB_MARK_NEW)
    if facts.diffs is not None:
        return TabMark(MARK_DIFFS, COMPARE_TAB_MARK_DIFFS.format(count=facts.diffs))
    return None
