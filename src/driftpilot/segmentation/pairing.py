"""変更前と変更後の区間をコマンドで組にする(ADR-0084 決定1、REQ-121 §2)。

省略したコマンド(`show int status` と `show interfaces status`)は同じものとして扱う。
`|` の後ろ(パイプ)はそのまま残す(`show run | section x` は `show run` と別のコマンド)。
"""

import re
import warnings
from collections import defaultdict, deque
from collections.abc import Sequence
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path

from driftpilot.segmentation.splitter import Segment

# 既知の語の表のうち、show-commands の表の外から足す語(REQ-121 §2)
BASE_WORDS = ("show", "running-config", "startup-config", "interfaces", "status", "version")
# `write terminal` は `show running-config` と同じ内容の表示(ADR-0152 決定1)。語の補完では拾えないので固定の対応にする
WRITE_TERMINAL_KEY = "show running-config"

# 別の語の前の部分そのものになっている語を、長いほうにまとめる固定の対応表。表から計算しない
# (計算すると、表に ipv6 を足したときに ip が ipv6 にまとまり、show ip route と show ipv6 route が同じ組になる)
ALIASES = {"interface": "interfaces"}

# 直後の 1 語が名前になる語(補った後の形)。名前は補わず、打ったままの大文字小文字で持つ
NAME_KEYWORDS = frozenset({
    "vrf", "access-list", "access-lists", "route-map", "route-maps", "prefix-list", "prefix-lists",
    "community", "community-list", "group", "name", "instance", "context", "tag",
})
# 直後の語が数字を含むときだけ名前(インターフェース・アドレス・番号)とみなす語。名前は補わず小文字で持つ
DIGIT_NAME_KEYWORDS = frozenset({"interface", "interfaces", "vlan", "neighbor", "neighbors"})

# 既知の語の表。初めて使うときに作る(coverage_show の読み込みの途中で segmentation が読まれるため、import を輪にしない)
_VOCABULARY: frozenset[str] | None = None


def _vocabulary() -> frozenset[str]:
    global _VOCABULARY
    if _VOCABULARY is None:
        from driftpilot.coverage_show.commands import SHOW_COMMANDS

        words = {*BASE_WORDS, *(w for c in SHOW_COMMANDS for w in c.command.lower().split())}
        _VOCABULARY = frozenset(ALIASES.get(w, w) for w in words)
    return _VOCABULARY


def _complete(word: str, vocabulary: frozenset[str]) -> str:
    word = ALIASES.get(word, word)
    if word in vocabulary:
        return word
    hits = [v for v in vocabulary if v.startswith(word)]
    return hits[0] if len(hits) == 1 else word


# ntc-templates の索引の Command の列の語。種類ごとに (種類, 値 1, 値 2) の形で持つ(ADR-0202 決定1)
#   ("abbr", 要る部分, 全部の形)  `sy[[stem]]` → ("abbr", "sy", "system")
#   ("plain", 語, 語)             `info`
#   ("regex", 正規表現, "")       `(\S+)` `\d+` など。打った語に全体が当たるか
_Matcher = tuple[str, "str | re.Pattern[str]", str]
_REGEX_CHARS = frozenset("\\.^$*+?{}[]()|")
_ABBREVIATED = re.compile(r"([^\\.^$*+?{}\[\]()|]+)\[\[([^\\.^$*+?{}\[\]()|]+)\]\]")

# 語の数ごとの索引の行。初めて使うときに読む(coverage_show と同じく import の輪を作らない)
_INDEX: dict[int, list[tuple[_Matcher, ...]]] | None = None


def _index_path() -> Path:
    import ntc_templates

    return Path(ntc_templates.__file__).parent / "templates" / "index"


def _parse_word(word: str) -> _Matcher | None:
    """索引の語 1 つを読む。正規表現として読めない語、または警告が出る語は None(その行は使わない)。"""
    found = _ABBREVIATED.fullmatch(word)
    if found:
        need, rest = found.group(1).lower(), found.group(2).lower()
        return ("abbr", need, need + rest)
    if not _REGEX_CHARS.intersection(word):
        return ("plain", word.lower(), word.lower())
    with warnings.catch_warnings():
        warnings.simplefilter("error")  # FutureWarning など、警告が出る語は使わない(外には 1 つも出さない)
        try:
            return ("regex", re.compile(word, re.IGNORECASE), "")
        except (re.error, Warning, RecursionError, OverflowError):
            return None


def _load_index() -> dict[int, list[tuple[_Matcher, ...]]]:
    global _INDEX
    if _INDEX is None:
        index: dict[int, list[tuple[_Matcher, ...]]] = defaultdict(list)
        try:
            lines = _index_path().read_text(encoding="utf-8").splitlines()
        except (OSError, UnicodeDecodeError):
            lines = []
        header_seen = False
        for line in lines:
            stripped = line.strip()
            if not stripped or stripped.startswith("#"):
                continue
            if not header_seen:  # 最初の行は見出し(Template, Hostname, Platform, Command)
                header_seen = True
                continue
            fields = stripped.split(",", 3)
            if len(fields) < 4 or not fields[3].strip():
                continue
            matchers = [_parse_word(w) for w in fields[3].split()]
            if any(m is None for m in matchers):
                continue
            index[len(matchers)].append(tuple(m for m in matchers if m is not None))
        _INDEX = dict(index)
    return _INDEX


def _word_sentence(matcher: _Matcher, typed: str) -> str | None:
    """索引の語に打った語が当たるなら、キーに使う形(略し方つきは全部の形、略し方の無い語はそのまま、正規表現は打った語)。"""
    kind, first, second = matcher
    if kind == "abbr":
        assert isinstance(first, str)
        return second if typed.startswith(first) and second.startswith(typed) else None
    if kind == "plain":
        return second if typed == first else None
    assert isinstance(first, re.Pattern)
    return typed if first.fullmatch(typed) else None


@lru_cache(maxsize=4096)
def _index_key(head: str) -> str | None:
    """`|` の前の部分を索引で照らす。当たった文がすべて同じならその文、当たりが無い・文が分かれるなら None。"""
    words = head.split()
    if not words:
        return None
    sentences: set[str] = set()
    for matchers in _load_index().get(len(words), ()):
        parts = [_word_sentence(m, w) for m, w in zip(matchers, words, strict=True)]
        if all(part is not None for part in parts):
            sentences.add(" ".join(p for p in parts if p is not None))
            if len(sentences) > 1:
                return None
    return next(iter(sentences)) if sentences else _loose_index_key(words)


def _loose_word(matcher: _Matcher, typed: str) -> str | None:
    """1 文字の短い打ち方(`sh ip o n` の `o`)も認める照らし方。決定1 の照らし方で当たればその形、
    当たらなくても打った語が 1 文字で全部の形の頭の字なら全部の形。

    2 文字以上の短い打ち方は認めない(コーパスで `show system ha` が索引の `show system hardware` になった。`ha` は FortiGate の本物の語)。
    """
    word = _word_sentence(matcher, typed)
    if word is not None:
        return word
    kind, _first, second = matcher
    return second if kind != "regex" and len(typed) == 1 and second.startswith(typed) else None


def _is_short(matcher: _Matcher, typed: str) -> bool:
    """決定1 の照らし方では当たらない 1 文字の打ち方か。"""
    return _word_sentence(matcher, typed) is None and _loose_word(matcher, typed) is not None


def _same_word(a: str, b: str) -> bool:
    """同じ語とみなすか。索引の書き方の揺れ(`neighbor` と `neighbors`)だけを同じにする。`ip` と `ipv6` は別。"""
    return a == b or a + "s" == b or b + "s" == a


def _unique_at(words: list[str], i: int) -> bool:
    """i 番目の打った語が、その位置で 1 つの語に決まるか。

    前の語が(短い打ち方も認めて)当たる索引の行を、語の数を問わずに全部見て、i 番目の語のうち打った語で始まるものを集める。
    集まった語が 1 つ(`_same_word` の揺れは 1 つ)のときだけ決まる。i 番目が正規表現の語で打った語に当たる行があれば(引数かもしれない)決まらない。
    """
    found: set[str] = set()
    for count, rows in _load_index().items():
        if count <= i:
            continue
        for matchers in rows:
            if any(_loose_word(m, w) is None for m, w in zip(matchers[:i], words[:i], strict=True)):
                continue
            kind, first, second = matchers[i]
            if kind == "regex":
                assert isinstance(first, re.Pattern)
                if first.fullmatch(words[i]):
                    return False
                continue
            if second.startswith(words[i]):
                found.add(second)
    if not found:
        return False
    base = min(found, key=len)
    return all(_same_word(base, w) for w in found)


def _loose_index_key(words: list[str]) -> str | None:
    """決定1 の照らし方で当たりが無いとき、要る部分より短い 1 文字の打ち方(`o` など)も認めて照らし直す(ADR-0202 の追記)。

    語の数が同じ索引の行で、短い打ち方も認めて当たる文がすべて同じで、短い打ち方をした位置のどれもが
    その位置で 1 つの語に決まる(`_unique_at`)ときだけ、その文を返す。決まらなければ None(補わない。補い違えると別のコマンドと組になるため)。
    """
    sentences: set[str] = set()
    short: set[int] = set()
    for matchers in _load_index().get(len(words), ()):
        parts = [_loose_word(m, w) for m, w in zip(matchers, words, strict=True)]
        if any(part is None for part in parts):
            continue
        sentences.add(" ".join(p for p in parts if p is not None))
        if len(sentences) > 1:
            return None
        short.update(i for i, (m, w) in enumerate(zip(matchers, words, strict=True)) if _is_short(m, w))
    if not sentences or not short:
        return None
    if not all(_unique_at(words, i) for i in sorted(short)):
        return None
    return next(iter(sentences))


def command_key(text: str, platform: str | None = None) -> str:
    """組にするためのコマンドの名前。空白を詰めて小文字にする(名前を取る語の直後の名前は除く)。

    `write terminal` は固定の対応。次に ntc-templates の索引で照らし、略し方でそろえる(ADR-0202 決定1。
    `get sys stat` → `get system status`)。索引で決まらなければ、語ごとに既知の語の表で一意に前方一致すれば完全な語にする。
    一意でなければ元の語のまま。`|` の後ろは置き換えず、「前の部分 | 後ろの部分」の形にそろえる。
    索引で当たりが無いときは、1 文字の打ち方(`sh ip o n` の `o`)も、その位置で 1 つの語に決まるときだけ認めて照らし直す(`_loose_index_key`)。
    名前を取る語(`vrf`・`access-list` など。NAME_KEYWORDS)の直後の 1 語は、補わず打ったままの大文字小文字に戻す
    (`vrf B` と `vrf brief`、`vrf A` と `vrf a` を同じキーにしない)。
    platform は REQ-121 の形どおり受け取るが、今は使わない(機種ごとの語の表は無い)。
    """
    original_head, bar, tail = " ".join(text.split()).partition("|")
    tail = tail.lower()
    original = original_head.split()
    words = [w.lower() for w in original]
    if _is_write_terminal(words):
        key = WRITE_TERMINAL_KEY
    else:
        indexed = _index_key(" ".join(words))
        if indexed is not None:
            completed = indexed.split()
        else:
            vocabulary = _vocabulary()
            completed = [_complete(w, vocabulary) for w in words]
        if len(completed) == len(words):
            completed = _keep_names(completed, original)
        key = " ".join(completed)
    if bar:
        key = f"{key} | {tail.strip()}".strip()
    return key


def _keep_names(completed: list[str], original: list[str]) -> list[str]:
    """名前を取る語の直後の 1 語(名前)を、補わず打ったままの大文字小文字に戻す。

    `show ip route vrf B`・`vrf BR`・`vrf brief` が同じキーにならないように、また `vrf A` と `vrf a` を分けるため。
    直後の語が既知の語の表にそのままある語なら、その語(小文字)のまま。インターフェースの名前は機器が大文字小文字を
    区別しないので、数字を含む語だけ補わずに小文字のままにする(`show int stat` の補完は残す)。
    """
    vocabulary = _vocabulary()
    result = list(completed)
    for i in range(1, len(completed)):
        keyword = completed[i - 1]
        typed = original[i]
        lowered = typed.lower()
        if keyword in NAME_KEYWORDS:
            result[i] = lowered if ALIASES.get(lowered, lowered) in vocabulary else typed
        elif keyword in DIGIT_NAME_KEYWORDS and any(ch.isdigit() for ch in typed):
            result[i] = lowered
    return result


def _is_write_terminal(words: list[str]) -> bool:
    """ちょうど2語で、1語目が write の2文字以上の前の部分、2語目が terminal の前の部分か(ADR-0152 決定1。`wr t` など)。"""
    if len(words) != 2:
        return False
    first, second = words
    return len(first) >= 2 and "write".startswith(first) and "terminal".startswith(second)


@dataclass(frozen=True)
class SegmentPair:
    """組1つ。key はコマンドの名前(コマンド不明の組は None)。相手なしは片方が None。"""

    key: str | None
    before: Segment | None
    after: Segment | None


def pair_segments(before: tuple[Segment, ...], after: tuple[Segment, ...]) -> list[SegmentPair]:
    """同じコマンドの名前の区間を、出てきた順に1つずつ組にする。残りは相手なし。

    コマンド不明の区間は、両側とも1区間だけのときだけ組にする。それ以外は相手なし。
    並びは変更前の出てきた順(組と変更前だけの区間)、続けて変更後だけの区間を出てきた順に。
    """
    unknown_before = [s for s in before if s.command is None]
    unknown_after = [s for s in after if s.command is None]
    pair_unknown = len(unknown_before) == 1 and len(unknown_after) == 1
    waiting: dict[str, deque[Segment]] = defaultdict(deque)
    for seg in after:
        if seg.command is not None:
            waiting[command_key(seg.command)].append(seg)
    used: set[int] = set()
    pairs: list[SegmentPair] = []
    for seg in before:
        if seg.command is None:
            partner = unknown_after[0] if pair_unknown else None
            pairs.append(SegmentPair(None, seg, partner))
        else:
            key = command_key(seg.command)
            partner = waiting[key].popleft() if waiting[key] else None
            pairs.append(SegmentPair(key, seg, partner))
        if partner is not None:
            used.add(partner.number)
    for seg in after:
        if seg.number not in used:
            pairs.append(SegmentPair(None if seg.command is None else command_key(seg.command), None, seg))
    return pairs


def pair_within(segments: Sequence[Segment]) -> list[SegmentPair]:
    """1つのログの中で、同じコマンドの名前の区間を出てきた順に2つずつ組にする(ADR-0152 決定2)。先が変更前、後が変更後。

    3回あれば1回目と2回目を組にし、3回目は余り。余りとコマンド不明の区間は SegmentPair(key, 区間, None)。
    並びは組の先の区間(余りはその区間)の出てきた順。
    """
    waiting: dict[str, Segment] = {}
    found: list[tuple[int, SegmentPair]] = []
    for seg in segments:
        if seg.command is None:
            found.append((seg.number, SegmentPair(None, seg, None)))
            continue
        key = command_key(seg.command)
        first = waiting.pop(key, None)
        if first is None:
            waiting[key] = seg
        else:
            found.append((first.number, SegmentPair(key, first, seg)))
    found += [(seg.number, SegmentPair(key, seg, None)) for key, seg in waiting.items()]
    return [pair for _number, pair in sorted(found, key=lambda item: item[0])]


def has_repeats(segments: Sequence[Segment]) -> bool:
    """同じコマンドの名前の区間が2つ以上あるか(コマンド不明の区間は数えない。ADR-0152 決定2)。"""
    keys = [command_key(seg.command) for seg in segments if seg.command is not None]
    return len(keys) != len(set(keys))


# --- 機器ごとの組(ADR-0295 決定3。REQ-444) ---
# 今の関数(pair_segments・pair_within・has_repeats)の決まりは変えず、機器ごとに呼ぶだけ。
# 区間の機器は「seg.device。無ければ、その側の 1 台の名前(own)。それも無ければ None(名前の無い機器)」で決める。
# 名前の無い機器の区間は、名前のある機器の区間とは組にならない。


_USER_AT = re.compile(r"^[^\s@]+@(?=.)")


def device_pair_name(name: str | None) -> str | None:
    """同じ機器かを見るときの名前。「人@機器」の「人@」を外す(ログインした人が違っても同じ機器。表示の名前には使わない)。"""
    return None if name is None else _USER_AT.sub("", name)


def segment_device(seg: Segment, own: str | None = None) -> str | None:
    """区間の機器の名前(区間が持つ名前、無ければその側の 1 台の名前 own、それも無ければ None)。"""
    return seg.device if seg.device is not None else own


def _group_by_device(segments: Sequence[Segment], own: str | None) -> dict[str | None, list[Segment]]:
    """機器の名前(`device_pair_name`)ごとの区間(機器は最初に出た順。機器の中は今の順)。"""
    groups: dict[str | None, list[Segment]] = {}
    for seg in segments:
        groups.setdefault(device_pair_name(segment_device(seg, own)), []).append(seg)
    return groups


def pair_by_device(
    before: Sequence[Segment],
    after: Sequence[Segment],
    before_name: str | None = None,
    after_name: str | None = None,
) -> list[SegmentPair]:
    """同じ名前の機器の中で、今の決まり(pair_segments)で組にする。

    before_name・after_name は、その側が 1 台のログのときの機器の名前(求まらなければ None)。
    並びは、変更前の機器の順、続けて変更後だけの機器。機器の中は今の順。
    """
    left = _group_by_device(before, before_name)
    right = _group_by_device(after, after_name)
    pairs: list[SegmentPair] = []
    for device in [*left, *(d for d in right if d not in left)]:
        pairs += pair_segments(tuple(left.get(device, ())), tuple(right.get(device, ())))
    return pairs


def pair_within_by_device(segments: Sequence[Segment], name: str | None = None) -> list[SegmentPair]:
    """1つのログの中の組(pair_within)を、機器ごとに作る。並びは機器の順、機器の中は今の順。

    出力の無いコマンドを集めた区間(同じ機器に人が 2 人いると 2 つある)は組にせず、1 回だけのコマンドと同じに残す。
    """
    pairs: list[SegmentPair] = []
    for group in _group_by_device(segments, name).values():
        found = pair_within([seg for seg in group if not seg.typed])
        found += [SegmentPair(command_key(seg.command), seg, None) for seg in group if seg.typed]
        pairs += sorted(found, key=lambda pair: pair.before.number)
    return pairs


def has_repeats_by_device(segments: Sequence[Segment], name: str | None = None) -> bool:
    """同じ機器の中に、同じコマンドの名前の区間が2つ以上あるか(has_repeats を機器ごとに見る。出力の無いコマンドを集めた区間は数えない)。"""
    return any(has_repeats([seg for seg in group if not seg.typed]) for group in _group_by_device(segments, name).values())
