"""出力の行と本物の機器のプロンプトを見分けるための、機器で打つコマンドの一覧(ADR-0295 の 2026-12-24 の追記)。

`devices` が、2 台以上の名前が見つかったログで、その名前を機器と数えるかを決めるのに使う。
条件はわざと狭くしてある。出力の行を機器と取り違えると差分が消えるが、数えない名前の行は前の機器の本文に残り、差分も残るため。
英文や別の道具のプロンプト(`db> set name x`・`pager# more a.txt`)にもよく出る語(set・clear・more・delete・test など)は足さない。
"""

import re

from driftpilot.segmentation.joined_commands import is_quiet

# 後ろに何が続いても(続かなくても)機器で打つコマンドと見る語
_ANY = frozenset(
    "sh sho show dis disp displ displa display get diag diagnose exec execute fnsysctl dir cat "
    "ping ping6 traceroute tracert ssh telnet tmsh vtysh "
    "undo sysname undebug "
    "ls cd pwd uptime uname ifconfig netstat df ps grep sudo systemctl journalctl".split()
)
# 引数の無い形だけ
_BARE = frozenset("system-view wr write commit save reload exit quit logout end return en enable disable".split())
# 語だけでは決めない形: 設定に入る・保存する・設定の写し・Linux の ip
_SHAPES = re.compile(
    r"conf(?:i|ig|igu|igur|igure)?(?:\s+(?:t|te|ter|term\w*|exclusive|private|session|system|firewall|vdom|global|router|vpn|user|log|switch\S*)(?:\s.*)?)?"
    r"|(?:wr|write)\s+(?:mem\w*|term\w*|erase)|copy\s+run\S*\s+(?:start|tftp|ftp|sftp|scp|flash|usb|bootflash)\S*"
    r"|ip\s+(?:-\S+\s+)*(?:a|addr|address|r|route|l|link|n|neigh)(?:\s.*)?",
    re.IGNORECASE,
)
# 名前の後ろ: 設定モードのかっこ書き(省略可)+ 括弧の形の `]`(省略可)+ 終端
_AFTER_NAME = re.compile(r"(?P<mode>\s?\([^()]{1,79}\))?\]?\s{0,20}[#>$]\s*(?P<rest>.*)$")


def is_device_command(command: str) -> bool:
    """機器で打つコマンドか(空白は 1 個に詰めた後の文)。出力の無いコマンド(`terminal length 0` など)と秘密の一覧のコマンド(略した形も)を含む。"""
    from driftpilot.llm_analyzer.mask_patterns import secret_show_command  # import の輪を作らないよう、使うときに読む

    words = command.split()
    if not words:
        return False
    head = words[0].lower()
    if head in _ANY or (len(words) == 1 and head in _BARE):
        return True
    return bool(_SHAPES.fullmatch(command)) or is_quiet(command) or secret_show_command(command) is not None


def after_name(text: str) -> tuple[str, str] | None:
    """機器の名前の後ろの文を (設定モードなどのかっこ書き, コマンド) に分ける。プロンプトの形でなければ None。"""
    m = _AFTER_NAME.match(text)
    return None if m is None else ((m.group("mode") or "").strip(), m.group("rest"))
