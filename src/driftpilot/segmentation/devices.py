"""1 つのログに入っている複数の機器を見つけ、機器ごとの文に分ける(ADR-0194 決定1〜3。REQ-267 §2)。

機器は、プロンプトの hostname で見分ける。プロンプトの候補の見つけ方は `splitter.detect_prompt` と同じ
(`CANDIDATE`・`COMMAND_SHAPED`・コマンドの形が続く行が 1 回以上・出るのが 2 回以上・
ホスト名の頭が文字か数字であること。`*>` などの表の印で始まる候補は数えない)。
hostname は `_host` の結果から、末尾に空白なしで付いたかっこ書き 1 つを外した名前(`edge-a(config-if)#` は `edge-a`)。
FortiGate の形(`fw-01 #`・`fw-01 (root) #`)は `FORTIGATE_PROMPT` の host でまとめる。
アラクサラ AX の形(`AX_PROMPT`。`> `・`# `・`!OFFICE1# `・20文字までのホスト名)も同じ基準で見分け、host の部分でまとめる
(`!` と設定モードは名前に含めない。裸のプロンプトは名前が空の 1 台。ADR-0207)。
裸のプロンプトは、区切りと同じ条件(`splitter._bare_prompt_ok`。設定モードの行・ログインの行・show などの手がかり)を
満たすときだけ数える(`# ` のコメント行を「名前の無い機器」と数えないため。ADR-0207 の 2026-12-23・2026-12-24 の追記。REQ-450)。

Cisco IOS-XR の形(`XR_PROMPT`。`RP/0/RSP0/CPU0:pe1#`・`RP/0/RP0/CPU0:pe1(config-if)#`)も同じ基準で見分け、host の部分でまとめる
(場所と設定モードは名前に含めない。場所だけが違う形は 1 台。ADR-0211 決定7)。XR の形の行は XR の規則だけで読み、
一般の候補・FortiGate の形・AX の形では数えない(ホスト名の短い `RP/0/RSP0/CPU0:R1#` を二重に数えないため)。

括弧の形(`BRACKET_PROMPT`。ヤマハの `[RTX1210] > `・`[RTX1210] # `、Check Point Gaia の expert の `[Expert@gw-lab1:0]# `)も同じ基準で見分け、
括弧の中をホスト名にしてまとめる(`>` と `#` が混ざっても同じ名前の 1 台。ADR-0213 決定8)。FortiGate の形は、`[` で始まるホスト名を数えない。

Cisco ASA の形(`ASA_PROMPT`。`fw-01/pri/act# `・`fw-01/sec/stby# `・`fw-01/ctx1/pri/act(config-if)# `)も同じ基準で見分ける。
機器の名前は行の頭から状態の語の終わりまで(`fw-01/pri/act`。設定モード・終端の記号・空白は含まない。一般の候補で決まった短い ASA のプロンプトの名前と同じ決まり)。
優先度か状態が違う形(`fw-01/pri/act` と `fw-01/sec/stby`)は別の機器(フェイルオーバーの 2 台。ADR-0214 決定7)。

Huawei VRP の形(`<名前>`・`[名前]`・`[~名前]`・`[*名前]`・`[名前-<ビュー>]`。ADR-0248 決定1・ADR-0231 決定4)も見分ける。
形の見分けと正規表現は `splitter` のもの(`_huawei_match`・`_huawei_forms`)を使う。機器の名前は `名前`(`~`・`*`・`-<ビュー>` を含めない。
`<sw1>` と `[~sw1-GigabitEthernet0/0/1]` は同じ 1 台)。`[名前-ビュー]` は、採った名前のうち `名前-` で始まる最も長いものの台に入れる。
基準は今の形と同じ(出るのが 2 回以上・コマンドの形が 1 回以上)で、Huawei だけにもう 1 つ足す: `<名前>` の直後に空白なしでコマンドが続く行が 1 回以上あること
(富士通 Si-R のエラーの行 `<ERROR> xxx : Unknown command` を機器と取り違えないため。本物の Huawei のログは全行で `<名前>` の直後に空白なしでコマンドが続く。ADR-0231 の測定)。
閉じタグ `</名前>` のある名前の `<名前>` の行は数えない(`splitter` と同じ)。

F5 BIG-IP の形(tmsh の `<人>@(<名前>)(…)(tmos)# `・bash の `[<人>@<名前>:<状態>] <場所> # `。ADR-0248 決定1・ADR-0235 決定4)も同じ基準で見分ける。
機器の名前は `<名前>`(人・状態・パーティション・場所を含めない。tmsh と bash が混ざっても同じ名前なら 1 台)。
F5 の形の行は F5 の規則だけで読み、ほかの形では数えない(XR と同じ)。Huawei の名前と採った行も、ほかの形では数えない。

長いホスト名(21〜63 文字。`人@` は省略可)のプロンプト(`LONG_PROMPT`。ADR-0014 の追記)は、ほかのどの形でも機器が見つからなかったときだけ、
同じ基準(出るのが 2 回以上・コマンドの形が 1 回以上)で見分ける(`splitter` の規則 long と同じく、今見つかるログの結果を変えない)。

今の区間の切り分け(`detect_prompt`・`split_log`)は変えない。ここは比較の窓の知らせと書き出しのためだけの部品。
行の中身は変えない(見分けるときだけ、ページ送りの印と制御文字を外した行を見る)。
"""

import collections
import re
from collections.abc import Sequence
from dataclasses import dataclass

from driftpilot.segmentation.device_commands import after_name, is_device_command
from driftpilot.segmentation.splitter import (
    ASA_PROMPT,
    AX_PROMPT,
    BRACKET_PROMPT,
    CANDIDATE,
    COMMAND_SHAPED,
    LONG_PROMPT,
    MAX_PROMPT_LEN,
    PAGER,
    _asa_command,
    _bare_prompt_ok,
    _clean_line,
    _erase_pager,
    _f5_match,
    _fortigate_match,
    _host,
    _host_head_ok,
    _huawei_forms,
    _huawei_match,
    _strip_dollar,
    _within_limit,
    _xr_command,
    _xr_match,
)

# hostname の末尾に空白なしで付いたかっこ書き 1 つ(Cisco 系の設定モードのプロンプト: edge-a(config-if))
_MODE_SUFFIX = re.compile(r"(?<=\S)\([^()]*\)$")  # 直前が空白のかっこ書きは外さない
# ファイル名に使えない文字(Windows)と制御文字
_UNSAFE = re.compile(r'[\\/:*?"<>|\x00-\x1f\x7f]')
_RESERVED = frozenset({"CON", "PRN", "AUX", "NUL", *(f"COM{n}" for n in range(1, 10)), *(f"LPT{n}" for n in range(1, 10))})
LOG_SUFFIX = ".log"


@dataclass(frozen=True)
class DeviceText:
    """1 台分の文。text は、その機器の行を出た順につないだもの(行の中身と改行はそのまま)。"""

    hostname: str
    text: str


def device_key(prefix: str) -> str:
    """一般の形のプロンプトの文字列から、機器の名前を求める。名前が空なら空の文字列。"""
    host = _host(prefix)
    stripped = _MODE_SUFFIX.sub("", host)
    return stripped or host


def _lines(text: str) -> list[str]:
    """改行を残したまま行に分ける(つなぎ直すともとの文になる)。"""
    parts = text.split("\n")
    lines = [part + "\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _plain(line: str) -> str:
    """見分けるための行: 行末の改行を外し、ページ送りの印と制御文字を消したもの。書き出す行には使わない。

    バックスペースは直前の 1 文字を消してから外す(`splitter._clean_line` と同じ。`R1#shwo\\b\\bow run` は `R1#show run`)。
    """
    body = line.rstrip("\n")
    body = PAGER.sub(_erase_pager, body)
    return _clean_line(body)


def _general_hosts(plains: list[str]) -> list[str]:
    """一般の形のプロンプトで機器と決まった名前(ログに最初に出た順)。"""
    freq: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue  # XR の形の行は XR の規則だけで数える
        m = CANDIDATE.match(line)
        if not m or not _within_limit(m.group("prefix")):
            continue
        key = device_key(m.group("prefix"))
        if not key or not _host_head_ok(key):
            continue
        freq[key] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[key] += 1
    return [key for key in freq if score[key] >= 1 and freq[key] >= 2]


def _long_match(line: str) -> re.Match | None:
    """行が長いホスト名のプロンプト(上限の 20 文字を超える `LONG_PROMPT`)で始まるときだけ当たりを返す。"""
    m = LONG_PROMPT.match(line)
    return m if m and len(m.group("prefix")) > MAX_PROMPT_LEN else None


def _long_hosts(plains: list[str]) -> list[str]:
    """長いホスト名のプロンプトで機器と決まった名前(ログに最初に出た順。ADR-0014 の追記)。名前は `device_key` と同じ決まり。"""
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue
        m = _long_match(line)
        if not m:
            continue
        key = device_key(m.group("prefix"))
        total[key] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[key] += 1
    return [key for key in total if score[key] >= 1 and total[key] >= 2]


def _fortigate_hosts(plains: list[str]) -> list[str]:
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue
        m = _fortigate_match(line)
        if not m:
            continue
        host = m.group("host")
        total[host] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[host] += 1
    return [host for host in total if score[host] >= 1 and total[host] >= 2]


def _bracket_hosts(plains: list[str]) -> list[str]:
    """括弧の形のプロンプトで機器と決まった名前(括弧の中。ログに最初に出た順)。`>` と `#` の違いは名前に含めない。"""
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue
        m = BRACKET_PROMPT.match(line)
        if not m:
            continue
        host = m.group("host")
        total[host] += 1
        if COMMAND_SHAPED.match(m.group("rest").strip()):
            score[host] += 1
    return [host for host in total if score[host] >= 1 and total[host] >= 2]


def _asa_name(m: re.Match) -> str:
    """ASA の形の行の機器の名前: 行の頭から状態の語の終わりまで(`fw-01/pri/act`)。設定モード・終端の記号・空白は含まない。"""
    return m.group(0)[: m.end("state")]


def _asa_hosts(plains: list[str]) -> list[str]:
    """ASA の形のプロンプトで機器と決まった名前(ログに最初に出た順)。優先度か状態が違う形は別の名前。"""
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue
        m = ASA_PROMPT.match(line)
        if not m:
            continue
        name = _asa_name(m)
        total[name] += 1
        if COMMAND_SHAPED.match(_asa_command(m)):
            score[name] += 1
    return [name for name in total if score[name] >= 1 and total[name] >= 2]


def _ax_hosts(plains: list[str]) -> list[str]:
    """AX の形のプロンプトで機器と決まった名前(ログに最初に出た順)。裸のプロンプトの名前は空の文字列。

    空の名前は、区切りと同じ条件(`_bare_prompt_ok`)を満たすときだけ返す。
    """
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        if _xr_match(line):
            continue
        m = AX_PROMPT.match(line)
        if not m:
            continue
        host = m.group("host")
        if not _host_head_ok(host):
            continue
        total[host] += 1
        if COMMAND_SHAPED.match(_strip_dollar(m.group("rest"))):
            score[host] += 1
    hosts = [host for host in total if score[host] >= 1 and total[host] >= 2]
    if "" in hosts and not _bare_prompt_ok(plains):
        hosts.remove("")
    return hosts


def _xr_hosts(plains: list[str]) -> list[str]:
    """XR の形のプロンプトで機器と決まった名前(ログに最初に出た順)。場所と設定モードは名前に含めない。"""
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        m = _xr_match(line)
        if not m:
            continue
        host = m.group("host")
        total[host] += 1
        if COMMAND_SHAPED.match(_xr_command(m)):
            score[host] += 1
    return [host for host in total if score[host] >= 1 and total[host] >= 2]


def _f5_hosts(plains: list[str]) -> list[str]:
    """F5 の形のプロンプトで機器と決まった名前(ログに最初に出た順)。人・状態・パーティション・場所は名前に含めない。tmsh と bash はまとめて数える。"""
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        m = _f5_match(line)
        if not m:
            continue
        host, _prefix, rest = m
        total[host] += 1
        if COMMAND_SHAPED.match(rest.strip()):
            score[host] += 1
    return [host for host in total if score[host] >= 1 and total[host] >= 2]


def _huawei_name(plain: str, names_by_length: list[str]) -> str | None:
    """この行が、名前の組に入る Huawei の形のプロンプトの行ならその名前(`~`・`*`・`-ビュー` を含めない)。そうでなければ None。

    `<名前>` はその名前。`[名前]`・`[~名前]`・`[*名前]`・`[名前-ビュー]` は、括弧の中と同じか `名前-` で始まる最も長い名前
    (`names_by_length` は長い順)。
    """
    m = _huawei_match(plain)
    if not m:
        return None
    kind, host, _prefix, _rest = m
    if kind == "user":
        return host if host in names_by_length else None
    for name in names_by_length:
        if host == name or host.startswith(name + "-"):
            return name
    return None


def _huawei_hosts(plains: list[str]) -> list[str]:
    """Huawei の形のプロンプトで機器と決まった名前(ログに最初に出た順)。

    候補は、`<名前>` の形でコマンドを打った行があり(閉じタグのある名前は除く)、その直後に空白なしでコマンドが続く行が 1 回以上ある名前。
    その中で、出るのが 2 回以上・コマンドの形が 1 回以上のものを採る。
    """
    _forms, _total, _score, user = _huawei_forms(plains)
    glued: collections.Counter = collections.Counter()
    for line in plains:
        m = _huawei_match(line)
        if not m or m[0] != "user" or user[m[1]] < 1:
            continue
        after = line[len(m[2]) :]
        if after[:1] not in ("", " ") and COMMAND_SHAPED.match(m[3].strip()):
            glued[m[1]] += 1
    names = sorted((h for h in glued if glued[h] >= 1), key=len, reverse=True)
    if not names:
        return []
    total: collections.Counter = collections.Counter()
    score: collections.Counter = collections.Counter()
    for line in plains:
        name = _huawei_name(line, names)
        if name is None:
            continue
        m = _huawei_match(line)
        shaped = bool(COMMAND_SHAPED.match(m[3].strip()))
        if m[0] == "user" and not shaped:
            continue  # `<名前>` の行は、後ろがコマンドの形のときだけ数える
        total[name] += 1
        if shaped:
            score[name] += 1
    return [name for name in total if score[name] >= 1 and total[name] >= 2]


def _line_host(plain: str, known: frozenset[str], huawei: tuple[str, ...] = ()) -> str | None:
    """この行が、機器と決まった名前のプロンプトの行ならその名前。そうでなければ None。

    huawei は、採った Huawei の名前(長い順)。XR → F5 → Huawei → 今までの順に見る。
    """
    m = _xr_match(plain)
    if m:
        # XR の形の行は XR の規則だけで読む(ほかの規則へは進まない)
        return m.group("host") if m.group("host") in known else None
    m5 = _f5_match(plain)
    if m5:
        # F5 の形の行は F5 の規則だけで読む(XR と同じ)
        return m5[0] if m5[0] in known else None
    if huawei:
        name = _huawei_name(plain, list(huawei))
        if name is not None:
            return name
    m = CANDIDATE.match(plain)
    if m and _within_limit(m.group("prefix")):
        key = device_key(m.group("prefix"))
        if _host_head_ok(key) and key in known:
            return key
    m = _fortigate_match(plain)
    if m and m.group("host") in known:
        return m.group("host")
    m = BRACKET_PROMPT.match(plain)
    if m and m.group("host") in known:
        return m.group("host")
    m = ASA_PROMPT.match(plain)
    if m and _asa_name(m) in known:
        return _asa_name(m)
    m = AX_PROMPT.match(plain)
    if m and _host_head_ok(m.group("host")) and m.group("host") in known:
        return m.group("host")
    m = _long_match(plain)
    if m and device_key(m.group("prefix")) in known:
        return device_key(m.group("prefix"))
    return None


def _hosts_in_order(lines: list[str]) -> tuple[list[str], list[str | None]]:
    """(機器の名前を最初に出た順, 行ごとの機器の名前)。行ごとの名前は、機器のプロンプトの行ならその名前、ほかは None。"""
    plains = [_plain(line) for line in lines]
    # F5 の bash の形(`[root@bigip1:Active] config # `)は Huawei の括弧の形にも当たるので、F5 の形の行は Huawei の数えるところから除く
    not_f5 = [p for p in plains if not _f5_match(p)]
    huawei = tuple(sorted(_huawei_hosts(not_f5), key=len, reverse=True))
    # ほかの形には、F5 の形の行と、採った Huawei の名前の行を除いた並びを渡す(二重に数えない)
    rest = [p for p in not_f5 if not (huawei and _huawei_name(p, list(huawei)) is not None)]
    found = (
        set(_f5_hosts(plains))
        | set(huawei)
        | set(_general_hosts(rest))
        | set(_fortigate_hosts(rest))
        | set(_xr_hosts(rest))
        | set(_bracket_hosts(rest))
        | set(_asa_hosts(rest))
        | set(_ax_hosts(rest))
    )
    if not found:
        # 長いホスト名のプロンプトは、ほかのどの形でも見つからなかったときだけ見る(ADR-0014 の追記)
        found = set(_long_hosts(rest))
    known = frozenset(found)
    hosts = [_line_host(plain, known, huawei) for plain in plains]
    order = list(dict.fromkeys(host for host in hosts if host is not None))
    return order, hosts


def find_devices(text: str) -> tuple[str, ...]:
    """機器の名前を、ログに最初に出た順に返す。見つからなければ空。"""
    order, _hosts = _hosts_in_order(_lines(text))
    return tuple(order)


def split_by_device(text: str) -> tuple[DeviceText, ...]:
    """機器ごとの文に分ける。1 台なら全文を 1 つ、0 台なら空を返す。

    行は、その行より前で最後に出た機器のプロンプトの行の機器に入れる。最初のプロンプトより前の行は最初の機器に入れる。
    同じ機器が何度も出てくれば、出た順に 1 つの文につなぐ。
    """
    lines = _lines(text)
    # 行ごとの判定は、機器を見つけるときの 1 回を使い回す。前は見つけた名前(order)だけで判定し直していたが、
    # _line_host は名前の集まりの中にある名前しか返さず、1 回目に返した名前は全部 order に入るので、
    # order で判定し直しても全部の行で同じ答えになる
    order, hosts = _hosts_in_order(lines)
    if not order:
        return ()
    if len(order) == 1:
        return (DeviceText(order[0], text),)
    parts: dict[str, list[str]] = {host: [] for host in order}
    current = order[0]
    for line, host in zip(lines, hosts):
        if host is not None:
            current = host
        parts[current].append(line)
    return tuple(DeviceText(host, "".join(parts[host])) for host in order)


# 機器と数えない名前に含まれる文字(ADR-0295 決定2 と 2026-12-24 の追記): 引用符・かっこ・`$`、ホスト名に無い記号(空白は別に見る)
_NOT_DEVICE_CHARS = frozenset("\"'(){}$*=<>|,;?#")


def _name_ok(name: str) -> bool:
    """機器の名前として数えてよい字だけの名前か。空の名前、空白・引用符・かっこ・ホスト名に無い記号を含む名前、`-` で終わる名前(`core1->`)は数えない。"""
    return bool(name) and not name.endswith("-") and not any(ch.isspace() or ch in _NOT_DEVICE_CHARS for ch in name)


def _is_evidence(plain: str, host: str) -> bool:
    """機器 host のプロンプトの行が、本物の機器の証拠になるか。

    XR・F5・ASA の形は、出力の行と取り違えない形なので、それだけで証拠にする。
    ほかの形は、設定モード(`(config…)`)か、後ろが機器で打つコマンド(`device_commands.is_device_command`)のとき。
    """
    if _xr_match(plain) or _f5_match(plain) or ASA_PROMPT.match(plain):
        return True
    huawei = _huawei_match(plain)
    if huawei:
        return is_device_command(" ".join(huawei[3].split()))
    after = after_name(plain[plain.find(host) + len(host) :])
    if after is None:
        return False
    mode, rest = after
    return mode.startswith("(conf") or is_device_command(" ".join(_strip_dollar(rest).split()))


def _counted(lines: list[str], order: list[str], hosts: list[str | None]) -> list[str]:
    """比べるときに機器と数える名前(ログに最初に出た順)。

    名前の字で選び(`_name_ok`)、2 つ以上残ったときは、証拠になる行(`_is_evidence`)が 1 行も無い名前を除く。
    """
    names = [host for host in order if _name_ok(host)]
    if len(names) < 2:
        return names
    waiting = set(names)
    for line, host in zip(lines, hosts):
        if host in waiting and _is_evidence(_plain(line), host):
            waiting.discard(host)
            if not waiting:
                break
    return [name for name in names if name not in waiting]


def prompt_device(prompts: Sequence[str]) -> str | None:
    """区切りが採ったプロンプトの文字列から、機器の名前を求める。機器が 1 台も見つからないログ(プロンプトが 1 回だけ)に使う。

    名前の決まりは機器を見つけるときと同じ。数えてよい名前(`_name_ok`)が無ければ None。
    """
    for prompt in prompts:
        names: list[str] = []
        if m := _xr_match(prompt):
            names.append(m.group("host"))
        elif f5 := _f5_match(prompt):
            names.append(f5[0])
        else:
            if (hw := _huawei_match(prompt)) and hw[0] == "user":
                names.append(hw[1])
            if (m := CANDIDATE.match(prompt)) and _within_limit(m.group("prefix")):
                names.append(device_key(m.group("prefix")))
            if m := _fortigate_match(prompt):
                names.append(m.group("host"))
            if m := BRACKET_PROMPT.match(prompt):
                names.append(m.group("host"))
            if m := ASA_PROMPT.match(prompt):
                names.append(_asa_name(m))
            if m := AX_PROMPT.match(prompt):
                names.append(m.group("host"))
            if m := _long_match(prompt):
                names.append(device_key(m.group("prefix")))
        for name in names:
            if _name_ok(name) and _host_head_ok(name):
                return name
    return None


def counted_devices(text: str) -> tuple[str, ...]:
    """比べるときに機器と数える名前(ADR-0295 決定2)を、ログに最初に出た順に返す。見つからなければ空。"""
    lines = _lines(text)
    return tuple(_counted(lines, *_hosts_in_order(lines)))


def split_by_counted_device(text: str) -> tuple[DeviceText, ...]:
    """比べるための機器ごとの文(ADR-0295 決定1・2)。`split_by_device` と同じ分け方で、機器と数えない名前を除く。

    除いた名前の行は、直前の(数えた)機器に入れる。最初の数えた機器より前の行は最初の機器に入れる。
    機器を見つける処理は 1 回だけ行う。数えた機器が 1 台なら全文を 1 つ、0 台なら空を返す。
    """
    lines = _lines(text)
    order, hosts = _hosts_in_order(lines)
    counted = _counted(lines, order, hosts)
    if not counted:
        return ()
    if len(counted) == 1:
        return (DeviceText(counted[0], text),)
    parts: dict[str, list[str]] = {host: [] for host in counted}
    current = counted[0]
    for line, host in zip(lines, hosts):
        if host is not None and host in parts:
            current = host
        parts[current].append(line)
    return tuple(DeviceText(host, "".join(parts[host])) for host in counted)


def is_multi_device(text: str) -> bool:
    """機器が 2 つ以上のログか。"""
    return len(find_devices(text)) >= 2


def _safe_stem(hostname: str) -> str:
    stem = _UNSAFE.sub("_", hostname).rstrip(". \t")
    if not stem:
        stem = "_"
    if stem.split(".", 1)[0].upper() in _RESERVED:
        stem = "_" + stem
    return stem


def device_filenames(*sides: tuple[str, ...] | list[str]) -> dict[str, str]:
    """hostname → ファイル名(`<hostname>.log`)の表。名前は渡した順(変更前、変更後)に、最初に出た順で並べて決める。

    同じ hostname は、どの側でも同じ名前になる。使えない文字は `_`、末尾の `.`・空白は除く、予約の名前は頭に `_`。
    大文字・小文字を区別せずに同じ名前になる違う hostname は、2 つ目から `-2`・`-3` を付ける。
    """
    names: dict[str, str] = {}
    taken: set[str] = set()
    for side in sides:
        for hostname in side:
            if hostname in names:
                continue
            stem = _safe_stem(hostname)
            candidate = stem + LOG_SUFFIX
            n = 1
            while candidate.casefold() in taken:
                n += 1
                candidate = f"{stem}-{n}{LOG_SUFFIX}"
            taken.add(candidate.casefold())
            names[hostname] = candidate
    return names
