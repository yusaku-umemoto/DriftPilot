"""config テキストを hier_config のツリーにする。IR 用に、情報を変える既定の動作を外す。

hier_config の Cisco IOS ドライバは、ツリー化の後に次の加工をする。
- 名前付き ACL の remark を消す
- 名前付き ACL の permit / deny に連番を振る
IR はこれらを `remark` と「連番が無いこと」(seq=None)として保持したいので、この2つは外す。

ツリーは入力のとおりに持ち、同じ親の下の同じ行(重複)は捨てずに両方残す。重複は diff_engine が警告で知らせる
(ADR-0030 決定2・決定5)。証明書の16進数の行(折り返した行が同じ値になる)も、この扱いに含まれる。
ただしルート直下(字下げの無い行)の重複は、ライブラリが規則を見ないため、今までどおり DuplicateChildError になる
(ADR-0030 決定3。例外の内側への差し替えはしない)。

hier_config はツリーにする前に、テキストを前処理する。木の中身は入力の文章と同じではない(ADR-0030 決定8)。
- 各行の空白を1つにまとめ、ドライバの per_line_sub で行を消す。Cisco IOS では `!`・`#` で始まる行
  (`!!!!!` を含む)、`end`、`version …`、` exit-address-family`、` exit-peer-policy`、` exit-peer-session`、
  ` no ip address…` など。加えて DriftPilot が、名前付き EIGRP の終わりの印 ` exit-af-topology`、
  ` exit-sf-topology`、` exit-af-interface`、` exit-sf-interface`、` exit-service-family` を消す規則を足す
  (ADR-0067 決定2。ライブラリの規則は残したまま足す)
- バナー(`banner … ^C` から終わりの区切りまで)を、改行を含む1つの子にまとめる。範囲はライブラリに任せず
  banner_spans で決め(区切りは前のバナーから引き継がず、本文の `!` の行では終わらない)、閉じていなければ
  BannerStructureError(ValueError の派生)にする
- 木を組んだ後に、ブロックの最後の子が `exit` なら消す(同じ `exit` が2つ並べば、後ろの1つだけが消える)
IOS-XR は、木にする前に閉じの語(`end-policy`・`end-set` など)の行を消し、XR と見立てた config だけ最上位の同じ見出しの
塊を 1 つにまとめる(config_parser/iosxr.py。ADR-0211。ルート直下の重複の扱いはその後の文字列に対して今のまま)。
A型では、この木を抽出の前に字下げの崩れを直してから使う(ADR-0121 決定2、indentation.py)。
Huawei VRP と見立てた config では、`banner ` で始まる行をバナーの始まりとして扱わない(build_tree の banners=False。
ADR-0231 の追記、REQ-343)。Huawei の `banner enable` は終わりの印を持たない 1 行のコマンドで、ライブラリのバナーの規則に
当てると最後までバナーのままになって止まるため。木にする前に行の頭へ印を 1 つ足してライブラリに気づかせず、
木を作った後に印を外して、もとの文字に戻す(IR・差分・送る文には印が出ない)。
文章を字下げで数えた値は、木の中身の数ではない。木について数えるときは build_tree() を通す。
"""

import ast
import re
from functools import lru_cache

from hier_config import HConfig, MatchRule, Platform, get_hconfig, get_hconfig_driver
from hier_config.exceptions import DuplicateChildError
from hier_config.models import ParentAllowsDuplicateChildRule, PerLineSubRule

from driftpilot import i18n

_DISABLED_CALLBACKS = frozenset({"_remove_ipv4_acl_remarks", "_add_acl_sequence_numbers"})

# 重複を許す親の深さの上限。ライブラリが規則と親の深さを完全一致で見るため(child.py の is_lineage_match)、
# 親を限定しない規則を深さ1からこの段数まで1つずつ並べる。コーパスの木は最も深いもので5段。
# これより深い親の下の重複は DuplicateChildError になり、構造化比較の失敗の文面(どのブロックの下か)に落ちる。
# 取りこぼしではなく設計上の落ち先である(REQ-26 §A-1)
_DUPLICATE_RULE_DEPTH = 16

_DUPLICATE_RULES = tuple(
    ParentAllowsDuplicateChildRule(match_rules=(MatchRule(),) * depth) for depth in range(1, _DUPLICATE_RULE_DEPTH + 1)
)

# 名前付き EIGRP の終わりの印。値を持たず、同じ親の下に何度も並ぶので、BGP の exit-address-family と同じく
# 前処理で消す(ADR-0067 決定2)
_EIGRP_EXIT_RULES = tuple(
    PerLineSubRule(search=rf"^\s*{marker}$", replace="")
    for marker in (
        "exit-af-topology",
        "exit-sf-topology",
        "exit-af-interface",
        "exit-sf-interface",
        "exit-service-family",
    )
)

_DUPLICATE_PREFIX = "Found a duplicate section: "

# バナーの始まりに見えない行の頭へ足す印(REQ-343)。ライブラリの空白の扱い(split・strip)や行を消す規則では
# 消えも変わりもしない。木を作った後に外すので、外へは出ない
_NO_BANNER_MARK = "\x00"


@lru_cache(maxsize=None)
def _line_rules() -> tuple[PerLineSubRule, ...]:
    """木にする前に各行へ当てる、行を消す規則(ライブラリの規則と、DriftPilot が足した規則)。"""
    rules = get_hconfig_driver(Platform.CISCO_IOS).rules
    return (*rules.per_line_sub, *_EIGRP_EXIT_RULES)


def is_dropped_line(line: str) -> bool:
    """この行が、木にする前の前処理で消える(木に残らない)か。バナーの外の行について答える。

    ライブラリと同じく、先頭の空白を残して残りの空白を1つにまとめてから、規則を順に当てる。
    字下げの無い `!`・`#` のコメントや `end`・`version …` がこれに当たる(AW+ のポートの範囲の分割が使う。REQ-289)。
    """
    indent = len(line) - len(line.lstrip())
    text = " " * indent + " ".join(line.split())
    for rule in _line_rules():
        text = re.sub(rule.search, rule.replace, text)
    return not text.rstrip()


class BannerStructureError(ValueError):
    """バナー(`banner …`)の終わりの区切りが見つからない(途中で切れたキャプチャなど)。文面に値は含めない。"""

    def __init__(self) -> None:
        super().__init__(_BANNER_UNCLOSED)


_BANNER_UNCLOSED = i18n.choose(
    "config のバナー(banner の行)が閉じていません。終わりの区切りが見つかりません"
    "(ファイルが途中で切れている可能性があります)",
    "a banner (banner line) in the config is not closed: its closing delimiter was not found"
    " (the file may have been cut off)",
)

# 区切りの無いバナー(Arista の `banner login` と `EOF` など)の終わりの行。ライブラリの規則と同じ
_BANNER_END_LINES = frozenset({"EOF", "%", "!"})
_BANNER_HEAD = re.compile(r"banner\s+\S+\s+(?P<rest>\S.*)")


def _is_banner_start(line: str) -> bool:
    """字下げの無い `banner …` の行か。NX-OS の空のバナー `banner motd ##` はふつうの行として扱う(ライブラリと同じ)。"""
    return line.startswith("banner ") and line != "banner motd ##"


def banner_spans(lines: list[str]) -> tuple[list[tuple[int, int]], bool]:
    """バナーの範囲((最初の行, 最後の行) の 0 始まりの番号。最後の行を含む)と、終わりの無いバナーが最後にあったか。

    区切りは、最初の行の 3 語目が `^C` で始まれば `^C`(2 文字の表記)、そうでなければその 1 文字目(本物の ETX も)。
    最初の行の区切りの後ろに同じ区切りがあれば 1 行で閉じ、そうでなければ区切りを含む次の行で閉じる
    (IOS と同じく、区切りが最初に出た所で終わる)。本文の `!` だけの行や `#` で始まる行は本文のまま。
    区切りを含む行より前に次の `banner …` の行(区切りの付いた頭か、`!` の行の後のもの)が来るか、区切りがどこにも無いときは、
    区切りが落ちたキャプチャとみなし、
    最初の `!` だけの行で閉じる(今までのライブラリの規則と同じ)。それも無ければ終わりの無いバナー。
    3 語目が無いバナー(区切りの無い形)は、`EOF`・`%`・`!` の行か `^` で始まる行で閉じる(ライブラリと同じ)。
    区切りは前のバナーから引き継がない。終わりが無ければ、最後の行までを範囲にして True を返す。
    """
    spans: list[tuple[int, int]] = []
    index = 0
    count = len(lines)
    while index < count:
        line = lines[index]
        if not _is_banner_start(line):
            index += 1
            continue
        start = index
        head = _BANNER_HEAD.match(line)
        end: int | None = None
        if head is not None:
            rest = head["rest"]
            delimiter = "^C" if rest.startswith("^C") else rest[0]
            if delimiter in rest[len(delimiter) :]:
                end = start
            else:
                bang: int | None = None
                for probe in range(start + 1, count):
                    text = lines[probe]
                    # 区切りの付いた次のバナーの頭か、`!` の行の後の `banner …` の行なら、区切りが落ちたキャプチャ。
                    # `!` より前の、区切りの無い `banner …` の行は本文(NX-OS の本文の `banner message.` など)
                    if _is_banner_start(text) and (bang is not None or _BANNER_HEAD.match(text) is not None):
                        break
                    if delimiter in text:
                        end = probe
                        break
                    if bang is None and text == "!":
                        bang = probe
                if end is None:
                    end = bang
        else:
            for probe in range(start + 1, count):
                text = lines[probe]
                if text.startswith("^") or text in _BANNER_END_LINES:
                    end = probe
                    break
        if end is None:
            spans.append((start, count - 1))
            return spans, True
        spans.append((start, end))
        index = end + 1
    return spans, False


def banner_line_kinds(lines: list[str]) -> list[int]:
    """各行がバナーの中か。0 は外、1 はバナーの最初の行(`banner …`)、2 はバナーの続き(終わりの行を含む)。

    木にするときと同じ範囲(banner_spans)で数える。終わりが無ければ最後の行までバナー。
    """
    kinds = [0] * len(lines)
    for start, end in banner_spans(lines)[0]:
        kinds[start] = 1
        for index in range(start + 1, end + 1):
            kinds[index] = 2
    return kinds


# バナーの代わりに木へ入れる行の頭(ライブラリの空白の扱いや行を消す規則では消えも変わりもしない)
_BANNER_SLOT = "\x00banner-slot-"


def _banner_text(lines: list[str], start: int, end: int) -> str:
    """バナーの範囲を、木の 1 つの子の文字にする。区切りの無いバナーの終わりの `!` の行は、ライブラリと同じく入れない。"""
    body = lines[start : end + 1]
    if end > start and body[-1] == "!" and _BANNER_HEAD.match(lines[start]) is None:
        body = body[:-1]
    return "\n".join(body)


def _slot_banners(text: str) -> tuple[str, dict[str, str]]:
    """バナーの範囲を自前で決めて、1 行の印に置き換える。(置き換えた文字列, 印 → バナーの文字) を返す。

    ライブラリのバナーの判定(区切りを次のバナーへ引き継ぐ・`!` で終わる・閉じていないと止まる)に任せないため
    (B13・B14・B15)。終わりの無いバナーは BannerStructureError。
    """
    lines = text.splitlines()
    spans, unclosed = banner_spans(lines)
    if unclosed:
        raise BannerStructureError()
    if not spans:
        return text, {}
    slots: dict[str, str] = {}
    out: list[str] = []
    position = 0
    for number, (start, end) in enumerate(spans):
        out.extend(lines[position:start])
        slot = f"{_BANNER_SLOT}{number}"
        slots[slot] = _banner_text(lines, start, end)
        out.append(slot)
        position = end + 1
    out.extend(lines[position:])
    return "\n".join(out), slots


def _fill_banners(tree: HConfig, slots: dict[str, str]) -> None:
    """印の子をバナーの文字に戻す。ルート直下に同じ文字の子ができれば、ライブラリと同じ DuplicateChildError。"""
    if not slots:
        return
    seen = {child.text for child in tree.children if child.text not in slots}
    for child in tuple(tree.children):
        banner = slots.get(child.text)
        if banner is None:
            continue
        if banner.strip() in seen:
            message = f"{_DUPLICATE_PREFIX}{(banner.strip(),)}"
            raise DuplicateChildError(message)
        seen.add(banner.strip())
        child.text = banner


def _mark_lines(text: str) -> str:
    """バナーの始まりに見える行の頭へ印を足す。もとの本文の印の文字で始まる行は、字下げの後ろへ足して逃がす。"""
    marked: list[str] = []
    for line in text.splitlines():
        if line.startswith("banner "):
            line = _NO_BANNER_MARK + line
        else:
            body = line.lstrip()
            if body.startswith(_NO_BANNER_MARK):
                indent = line[: len(line) - len(body)]
                line = indent + _NO_BANNER_MARK + body
        marked.append(line)
    return "\n".join(marked)


def _unmark_tree(tree: HConfig) -> None:
    """印で始まる節から、印を 1 つだけ外してもとの文字に戻す。"""
    for child in tuple(tree.all_children()):
        if child.text.startswith(_NO_BANNER_MARK):
            child.text = child.text[len(_NO_BANNER_MARK) :]


def _unmarked_duplicate_error(exc: DuplicateChildError) -> DuplicateChildError:
    """印付きの文字が入った重複の例外文から印を外し、同じ形の新しい例外にする。"""
    path = duplicate_path(exc)
    if path is not None:
        message = _DUPLICATE_PREFIX + str(tuple(part.removeprefix(_NO_BANNER_MARK) for part in path))
    else:
        message = str(exc).replace(_NO_BANNER_MARK, "").replace("\\x00", "")
    return DuplicateChildError(message)


def build_tree(text: str, *, banners: bool = True) -> HConfig:
    """Cisco IOS / IOS-XE の config テキストをツリーにする。ルート直下の重複は DuplicateChildError。

    banners=False のときは、`banner ` で始まる行をバナーの始まりとして扱わず、ふつうの行として入れる(Huawei。REQ-343)。
    """
    driver = get_hconfig_driver(Platform.CISCO_IOS)
    rules = driver.rules
    # rules は frozen なので、リストを置き換えずに中身を直す(ドライバーはこの呼び出し専用の新しいインスタンス)
    rules.post_load_callbacks[:] = [
        callback
        for callback in rules.post_load_callbacks
        if getattr(callback, "__name__", "") not in _DISABLED_CALLBACKS
    ]
    rules.parent_allows_duplicate_child.extend(_DUPLICATE_RULES)
    rules.per_line_sub.extend(_EIGRP_EXIT_RULES)
    if banners:
        # バナーの範囲は自前で決め、ライブラリには 1 行の印として渡して、木を作った後に戻す(B13・B14・B15)
        slotted, slots = _slot_banners(text)
        tree = get_hconfig(driver, slotted)
        _fill_banners(tree, slots)
        return tree
    try:
        tree = get_hconfig(driver, _mark_lines(text))
    except DuplicateChildError as exc:
        error = _unmarked_duplicate_error(exc)
        raise error from None
    _unmark_tree(tree)
    return tree


def duplicate_path(exc: Exception) -> tuple[str, ...] | None:
    """DuplicateChildError の例外文から、ルートから重複した行までのパスを取り出す。取れなければ None。

    ライブラリは 'Found a duplicate section: (親…, 行)' の形で例外文を作る。例外文の形に頼るのはここだけ。
    """
    message = str(exc)
    if not message.startswith(_DUPLICATE_PREFIX):
        return None
    try:
        path = ast.literal_eval(message[len(_DUPLICATE_PREFIX) :])
    except (ValueError, SyntaxError):
        return None
    if not isinstance(path, tuple) or not path or not all(isinstance(p, str) for p in path):
        return None
    return path
