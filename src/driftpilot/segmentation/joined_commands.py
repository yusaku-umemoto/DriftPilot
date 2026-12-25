"""出力の無いコマンドの後ろに show などがくっついた行を、後ろのコマンドとして読む(ADR-0263 決定1。REQ-401)。

`sw1#ter len 0 show run` のように、2 つのコマンドが 1 行にくっついたログで、頭の「出力の無いコマンド」を外し、
残りが「見るためのコマンド」のときだけ、残りを区間のコマンドにする。それ以外は元のコマンドのまま返す。

- 出力の無いコマンドの一覧(QUIET_COMMANDS)と、見るためのコマンドの判定(is_view)は、この関数(strip_quiet_commands)の隣のここに置く。
  一覧に無い機種のコマンドは分けない。足すときは ADR-0263 決定1 の表に足す
- 2 つの間は、空白 1 つ以上。出力の無いコマンドが数で終わるときは空白が無くてもよい(`ter len 0show run`)
- 間に、そのログで採ったプロンプトと同じ文字が挟まっていてもよい(`ter len 0sw1#show run`)。同じ文字でなければ分けない
- 出力の無いコマンドが続けて並んでいてもよい(`ter len 0 ter wid 0 show run`)
"""

import re
from collections.abc import Sequence


def _abbreviations(word: str, shortest: int) -> str:
    """語を `shortest` 文字以上の前の部分に略してよい形を、長いほうから並べた正規表現(`ter` から `terminal` まで)。"""
    return "(?:" + "|".join(word[:n] for n in range(len(word), shortest - 1, -1)) + ")"


_TER = _abbreviations("terminal", 3)
_LEN = _abbreviations("length", 3)
_WID = _abbreviations("width", 3)
_MON = _abbreviations("monitor", 3)
_NUM = r"\d+"
_S = r"\s+"

# 出力の無いコマンドの一覧(ADR-0263 決定1 の表)。大文字と小文字は区別しない。どれも、前の空白は 1 個に詰めた後のコマンドに当てる
QUIET_COMMANDS: tuple[re.Pattern[str], ...] = tuple(
    re.compile(p, re.IGNORECASE)
    for p in (
        # terminal length <数>・terminal width <数>
        rf"{_TER}{_S}{_LEN}{_S}{_NUM}",
        rf"{_TER}{_S}{_WID}{_S}{_NUM}",
        # terminal pager <数>・terminal pager lines <数>・pager <数>・pager lines <数>
        rf"(?:{_TER}{_S})?pager(?:{_S}lines)?{_S}{_NUM}",
        # terminal monitor・terminal no monitor
        rf"{_TER}{_S}(?:no{_S})?{_MON}",
        # no page・no paging(長いほうから当てる)
        rf"no{_S}(?:paging|page)",
        # screen-length <数>・screen-length <数> temporary・screen-length disable
        rf"screen-length{_S}(?:{_NUM}(?:{_S}temporary)?|disable)",
        # set cli screen-length <数>・set cli screen-width <数>・set cli pager off
        rf"set{_S}cli{_S}(?:screen-length{_S}{_NUM}|screen-width{_S}{_NUM}|pager{_S}off)",
        # console lines <数>・console lines infinity・console columns <数>
        rf"console{_S}(?:lines{_S}(?:{_NUM}|infinity)|columns{_S}{_NUM})",
        # set clienv rows <数>
        rf"set{_S}clienv{_S}rows{_S}{_NUM}",
    )
)

# 見るためのコマンドの頭の語(小文字)。`show`・`display`・`more` は、後ろに 1 語以上あるときだけ見るためのコマンドとする。`dir` は後ろが無くてもよい
_SHOW_WORDS = frozenset({"show", "sh", "sho"})
_DISPLAY_WORDS = frozenset("display"[:n] for n in range(3, len("display") + 1))
_NEEDS_ARGUMENT = _SHOW_WORDS | _DISPLAY_WORDS | {"more"}


def _head_do(command: str) -> str:
    """頭の `do `(大文字・小文字は区別しない)を外す。後ろに語が無ければそのまま。"""
    head, _, tail = command.partition(" ")
    if head.lower() == "do" and tail.strip():
        return tail.strip()
    return command


def is_view(command: str) -> bool:
    """見るためのコマンドか。頭の `do` を外して見る。大文字と小文字は区別しない。"""
    # pairing は splitter を読み込み、splitter はこの部品を読み込むので、ここで読み込む(上で読み込むと輪になる)
    from driftpilot.segmentation.pairing import _is_write_terminal

    words = _head_do(command.strip()).lower().split()
    if not words:
        return False
    first = words[0]
    if first in _NEEDS_ARGUMENT:
        return len(words) >= 2
    if first == "dir":
        return True
    return _is_write_terminal(words)


def _prompt_forms(prompts: Sequence[str]) -> list[str]:
    """プロンプトを、前後の空白を除き中の空白を詰めた形にして、長い順に返す(コマンドは `_display_command` で空白が詰めてあるため)。"""
    forms = {" ".join(p.split()) for p in prompts}
    return sorted((f for f in forms if f), key=len, reverse=True)


def _skip_prompt(s: str, pos: int, prompts: list[str]) -> int | None:
    """位置 pos から採ったプロンプトと同じ文字(と、その後ろの空白)を読み飛ばした位置。当たらなければ None。"""
    for p in prompts:
        if s.startswith(p, pos):
            end = pos + len(p)
            while end < len(s) and s[end].isspace():
                end += 1
            return end
    return None


def is_quiet(command: str) -> bool:
    """コマンドの全体が、出力の無いコマンドの一覧(QUIET_COMMANDS)のどれかか。"""
    return any(p.fullmatch(command.strip()) for p in QUIET_COMMANDS)


def _skip_gap(s: str, end: int, prompts: list[str]) -> tuple[int, int] | None:
    """出力の無いコマンドの後ろ(位置 end)の区切りを読み飛ばす。(コマンドの終わりの位置, 次のコマンドの始まりの位置) を返す。区切りでなければ None。

    区切りは、空白 1 つ以上・(空白)+ 採ったプロンプトと同じ文字 +(空白)・数で終わるコマンドの後ろの空白なし、のどれか。
    コマンドが数で終わり、空白なしで採ったプロンプトが続くときは、プロンプトが数字で始まる(`1F-SW01#`・`3750-sw1#`)と、値の数字の並びが
    プロンプトの頭の数字まで取っているので、終わりの位置を 1 字ずつ短くして(値の数字は少なくとも 1 字残す)、プロンプトが始まる所で区切る。
    """
    pos = end
    while pos < len(s) and s[pos].isspace():
        pos += 1
    after_prompt = _skip_prompt(s, pos, prompts)
    if after_prompt is not None:
        return end, after_prompt
    if pos > end:
        return end, pos
    if s[end - 1].isdigit():
        start = end
        while start > 0 and s[start - 1].isdigit():
            start -= 1
        for shorter in range(end - 1, start, -1):
            after_prompt = _skip_prompt(s, shorter, prompts)
            if after_prompt is not None:
                return shorter, after_prompt
        return end, end
    return None


def _match_quiet(s: str, pos: int) -> int | None:
    """位置 pos から出力の無いコマンドが当たるとき、その終わりの位置。当たらなければ None。"""
    for pattern in QUIET_COMMANDS:
        m = pattern.match(s, pos)
        if m:
            return m.end()
    return None


def strip_quiet_commands(command: str, prompts: Sequence[str]) -> tuple[str, str]:
    """コマンドの頭の出力の無いコマンドを外す。(外したコマンドの文字, 残ったコマンド) を返す。

    1 つ以上外せて、残りが見るためのコマンドのときだけ外す。外さないときは ("", 元のコマンド)。
    外したコマンドの文字は、ログの元の大文字・小文字のまま空白 1 つでつなぐ(途中のプロンプトは入れない)。
    残ったコマンドは頭の `do` を外した形で返す。
    途中に挟まるプロンプトは、`prompts` のどれかと同じ文字のときだけ外す。
    """
    s = command.strip()
    forms = _prompt_forms(prompts)
    quiet: list[str] = []
    pos = 0
    while True:
        end = _match_quiet(s, pos)
        if end is None:
            break
        gap = _skip_gap(s, end, forms) if end < len(s) else None
        if gap is None:
            # 区切りが無い(行が出力の無いコマンドで終わる・別の字が続く)。外せない
            return "", command
        quiet_end, nxt = gap
        quiet.append(s[pos:quiet_end])
        pos = nxt
    remaining = s[pos:]
    if not quiet or not is_view(remaining):
        return "", command
    return " ".join(quiet), _head_do(remaining)
