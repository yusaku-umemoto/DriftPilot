"""structured 比較の安全網(ADR-0009 決定3)。

既知のコマンドの書式が変わると、設定が存在するのに「なし」と読んで差分ゼロになりうる。
ここでは、それを警告として報告する。

- 安全網2: ツリーに対象があるのに、IR のカテゴリが0件の状態(`check_empty_categories`)
- 安全網3: ツリー差分があるのに structured 差分が0件の食い違い(`check_tree_mismatch`)。
  structured 差分が1件以上でも、どの差分でも説明できないツリー差分の行があれば知らせる(2026-12-09 の直し)

hier_config の unified_diff は食い違いの検算にだけ使い、本文は結果に含めない(ADR-0009 決定2)。
"""

import re

from hier_config import HConfig

from driftpilot import i18n
from driftpilot.config_parser.ir import IR
from driftpilot.diff_engine.types import Diff, SafetyWarning, Side

# interfaces.switchport の判定は、interface ブロックがこの数以上あるときだけ行う(1個だけの機器でのノイズを避ける)
_MIN_INTERFACE_BLOCKS = 2
_VLAN_LINE = re.compile(r"vlan \d")

# 警告の文に入る「何を見たか」の名前。言語に合わせて読み込むときに 1 回だけ選ぶ(messages は読まない決まりのため、ここに持つ)
_TEXTS_JA = {
    "switchport": "switchport の行",
    "ip_address": "ip address の行",
    "vlan": "vlan のブロック",
    "ospf": "router ospf のブロック",
    "bgp": "router bgp のブロック",
    "ntp": "ntp server の行",
}
_TEXTS_EN = {
    "switchport": "switchport lines",
    "ip_address": "ip address lines",
    "vlan": "vlan blocks",
    "ospf": "router ospf blocks",
    "bgp": "router bgp blocks",
    "ntp": "ntp server lines",
}
_T = i18n.choose(_TEXTS_JA, _TEXTS_EN)


def _top_lines(tree: HConfig, *prefixes: str) -> list[str]:
    return [child.text for child in tree.children if child.text.startswith(prefixes)]


def _interface_child_lines(tree: HConfig, prefix: str) -> tuple[int, int]:
    """(interface ブロックの数, 子行のうち prefix で始まる行の数) を返す。"""
    blocks = [child for child in tree.children if child.text.startswith("interface ")]
    lines = sum(1 for block in blocks for child in block.children if child.text.startswith(prefix))
    return len(blocks), lines


def _warning(side: Side, category: str, tree_count: int, ir_count: int, subject: str) -> SafetyWarning:
    return SafetyWarning(
        kind="empty_category",
        side=side,
        category=category,
        detail={"tree_count": tree_count, "ir_count": ir_count, "subject": subject},
    )


def check_empty_categories(tree: HConfig, ir: IR, side: Side) -> list[SafetyWarning]:
    """ツリーに対象があるのに抽出結果が0件のカテゴリを警告にする。割合は見ない。"""
    warnings: list[SafetyWarning] = []
    interfaces = ir["interfaces"].values()

    blocks, switchport_lines = _interface_child_lines(tree, "switchport")
    readable = sum(
        1
        for itf in interfaces
        if (sw := itf["switchport"])["mode"] is not None
        or sw["access_vlan"] is not None
        or sw["native_vlan"] is not None
        or sw["trunk_allowed_vlan"]
    )
    if blocks >= _MIN_INTERFACE_BLOCKS and switchport_lines and readable == 0:
        warnings.append(_warning(side, "interfaces.switchport", switchport_lines, readable, _T["switchport"]))

    _, ip_lines = _interface_child_lines(tree, "ip address ")
    ip_read = sum(1 for itf in interfaces if itf["ip_address"] is not None)
    if ip_lines and ip_read == 0:
        warnings.append(_warning(side, "interfaces.ip_address", ip_lines, ip_read, _T["ip_address"]))

    vlan_lines = [line for line in _top_lines(tree, "vlan ") if _VLAN_LINE.match(line)]
    if vlan_lines and not ir["vlans"]:
        warnings.append(_warning(side, "vlans", len(vlan_lines), 0, _T["vlan"]))

    acl_lines = _top_lines(tree, "ip access-list ", "access-list ")
    if acl_lines and not ir["acls"]:
        warnings.append(_warning(side, "acls", len(acl_lines), 0, "ACL"))

    ospf_lines = _top_lines(tree, "router ospf ")
    if ospf_lines and not ir["ospf"]:
        warnings.append(_warning(side, "ospf", len(ospf_lines), 0, _T["ospf"]))

    bgp_lines = _top_lines(tree, "router bgp ")
    if bgp_lines and ir["bgp"] is None:
        warnings.append(_warning(side, "bgp", len(bgp_lines), 0, _T["bgp"]))

    ntp_lines = [node.text for node in tree.all_children() if node.text.startswith("ntp server ")]
    if ntp_lines and not ir["global"]["ntp_servers"]:
        warnings.append(_warning(side, "global.ntp_servers", len(ntp_lines), 0, _T["ntp"]))

    return warnings


def check_tree_mismatch(
    before_tree: HConfig,
    after_tree: HConfig,
    diffs: list[Diff],
    *,
    tree_diff: list[str] | None = None,
    changed: list[tuple[str, str, tuple[str, ...], tuple[str, ...], str]] | None = None,
) -> list[SafetyWarning]:
    """ツリー差分と structured 差分の食い違いを1件返す。

    unified_diff は変更前から変更後への向きで呼び、行数だけを detail に入れる(本文・値は入れない)。
    structured 差分が0件なら、ツリー差分の行数だけを持つ1件。1件以上あるときも、ツリー差分の変わった行のうち
    structured 差分の値・項目名で説明できない行があれば、その行数(unexplained_lines)を足して1件返す
    (IR に入らない行の変更が、ほかの差分に紛れて消えないように)。突き合わせは語の一致で行う粗い形で、
    説明できるかに迷う行は説明できる側に倒す(偽の警告を増やさない)。

    tree_diff(同じ2本の木の unified_diff の一覧)と changed(その変わった行。changed_tree_lines の結果)は、
    同じ比較の中で作ったものを渡すと作り直さない(compare_configs が使う)。省けばここで作る。
    """
    if tree_diff is None:
        tree_diff = tree_unified_diff(before_tree, after_tree)
    tree_lines = len(tree_diff)
    if tree_lines == 0:
        return []
    if not diffs:
        detail: dict[str, int] = {"tree_diff_lines": tree_lines}
    else:
        unexplained = _unexplained_lines(tree_diff, diffs, isinstance(before_tree, HConfig), changed)
        if unexplained == 0:
            return []
        detail = {"tree_diff_lines": tree_lines, "unexplained_lines": unexplained}
    return [SafetyWarning(kind="tree_diff_mismatch", side=None, category=None, detail=detail)]


_TOKEN_SPLIT = re.compile(r"[\s,\"']+")
_MAX_NGRAM = 16
# 1語の値がこの長さ以上なら、行の語の中に含まれるだけでも説明できるとみなす(`#config-version=…:user=…` など)
_MIN_SUBSTRING = 6
_RANGE = re.compile(r"(\d{1,9})-(\d{1,9})")


def _tokens(text: str) -> list[str]:
    return [token for token in _TOKEN_SPLIT.split(text.lower()) if token]


class _DiffWords:
    """structured 差分から集めた語。single は1語の値、multi は複数語の値、names は対象の名前、block はブロックごとの追加・削除の有無。"""

    def __init__(self, diffs: list[Diff]) -> None:
        self.single: set[str] = set()
        self.multi: set[str] = set()
        self.names: set[str] = set()
        self.block = False
        for diff in diffs:
            self._add(diff.get("before"))
            self._add(diff.get("after"))
            name = diff.get("name")
            if name is not None:
                self._add(name)
                self.names.update(_tokens(str(name).split(" > ")[0]))
            path = diff.get("path") or ()
            if path:
                last = str(path[-1])
                self._add(last)
                self._add(last.replace("_", " "))
                self._add(last.replace("_", "-"))
            else:
                self.block = True
        self.long = [word for word in self.single if len(word) >= _MIN_SUBSTRING]
        # 長い値の集合と、長さの種類(昇順)。行の語の部分文字列のうち、この長さのものだけを集合で引く
        # (long は並びのまま残す。1つずつ探すときは、集合より並びをたどるほうが速い)
        self.long_set = frozenset(self.long)
        self.long_lengths = tuple(sorted({len(word) for word in self.long}))
        self.numbers = {int(word) for word in self.single if word.isdigit() and len(word) <= 9}

    def _in_range(self, word: str) -> bool:
        """`13-20` のような番号の範囲の語に、差分の番号(ポート・VLAN など)が入るか。"""
        found = _RANGE.fullmatch(word)
        if not found:
            return False
        low, high = int(found.group(1)), int(found.group(2))
        return any(low <= number <= high for number in self.numbers)

    def _contains_long(self, word: str) -> bool:
        """長い値のどれかが word の中に含まれるか(`any(long in word for long in self.long)` と同じ真偽)。

        長い値を1つずつ word の中で探すと、変わった行 × 長い値の数になる。代わりに word の部分文字列のうち、
        長い値にある長さのものだけを集合で引く(手間は word の長さ × 長さの種類で、差分の数によらない)。
        引く部分文字列の数(多くて word の長さ × 長さの種類)が長い値の数より少なくならない長い語(鍵の文字列など)は、
        今までどおり長い値を1つずつ探す(そのほうが速い)。どちらで調べても真偽は同じ。
        """
        size = len(word)
        if size * len(self.long_lengths) >= len(self.long):
            return any(long in word for long in self.long)
        for length in self.long_lengths:
            if length > size:
                break
            for start in range(size - length + 1):
                if word[start : start + length] in self.long_set:
                    return True
        return False

    def _add(self, value: object) -> None:
        if value is None or isinstance(value, bool):
            return
        if isinstance(value, dict):
            for item in value.values():
                self._add(item)
            return
        if isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                self._add(item)
            return
        for line in str(value).splitlines():
            for segment in line.split(" > "):
                words = _tokens(segment)
                if len(words) == 1:
                    self.single.add(words[0])
                    self.single.update(part for part in words[0].split("/") if part)
                elif words:
                    self.multi.add(" ".join(words))

    def explains(self, text: str, ancestors: tuple[str, ...]) -> bool:
        """行が structured 差分のどれかで説明できるか。親の行に差分の対象の名前があれば、その中の行は説明できるとみなす。"""
        words = _tokens(text)
        if not words or any(word in self.single for word in words):
            return True
        if self.long and any(self._contains_long(word) for word in words):
            return True
        if self.numbers and any(self._in_range(word) for word in words):
            return True
        if self.names and any(word in self.names for ancestor in ancestors for word in _tokens(ancestor)):
            return True
        for start in range(len(words)):
            for end in range(start + 2, min(len(words), start + _MAX_NGRAM) + 1):
                if " ".join(words[start:end]) in self.multi:
                    return True
        return False


def _parse_tree_diff(tree_diff: list[str], indented: bool) -> list[tuple[str, str, tuple[str, ...], tuple[str, ...], str]]:
    """変わった行だけを (符号, 行の鍵, 祖先の行の鍵の並び, 祖先の行の本文の並び, 行の本文) にする。

    A型(hier_config)は字下げの後ろに `- `/`+ ` が付き、符号の無い行は親の文脈。B型(FlatTree)は `符号 親 > 子` の形。
    """
    changed: list[tuple[str, str, tuple[str, ...], tuple[str, ...], str]] = []
    stack: list[tuple[int, str, str]] = []
    for number, raw in enumerate(tree_diff):
        if not indented:
            sign, _, body = raw.partition(" ")
            segments = body.split(" > ")
            keys = tuple(f"{sign} {' > '.join(segments[:i])}" for i in range(1, len(segments)))
            changed.append((sign, f"{sign} {body}", keys, tuple(segments[:-1]), segments[-1]))
            continue
        stripped = raw.lstrip(" ")
        indent = len(raw) - len(stripped)
        while stack and stack[-1][0] >= indent:
            stack.pop()
        sign = stripped[0] if stripped[:2] in ("- ", "+ ") else ""
        text = stripped[2:] if sign else stripped
        key = f"{sign or '='}#{number}"
        if sign:
            changed.append((sign, key, tuple(k for _, k, _ in stack), tuple(t for _, _, t in stack), text))
        stack.append((indent, key, text))
    return changed


def tree_unified_diff(before_tree: HConfig, after_tree: HConfig) -> list[str]:
    """変更前から変更後への木の差分(unified_diff)の一覧。安全網3と changed_tree_lines が使う。"""
    return list(before_tree.unified_diff(after_tree))


def changed_tree_lines(
    before_tree: HConfig, after_tree: HConfig, *, tree_diff: list[str] | None = None
) -> list[tuple[str, str, tuple[str, ...], tuple[str, ...], str]]:
    """木の差分の変わった行(_parse_tree_diff の形)。伏せる値だけが変わった行を探すのに使う(ADR-0269)。

    tree_diff は同じ2本の木の tree_unified_diff の結果。渡すと作り直さない。省けばここで作る。
    """
    if tree_diff is None:
        tree_diff = tree_unified_diff(before_tree, after_tree)
    return _parse_tree_diff(tree_diff, isinstance(before_tree, HConfig))


def _unexplained_lines(
    tree_diff: list[str],
    diffs: list[Diff],
    indented: bool,
    changed: list[tuple[str, str, tuple[str, ...], tuple[str, ...], str]] | None = None,
) -> int:
    """ツリー差分の変わった行のうち、structured 差分の値・項目名・対象の名前のどれとも語が合わない行の数。

    丸ごと足した・消したブロック(見出しと中の行)は、structured 差分にブロックごとの追加・削除があれば説明できるとみなす。
    changed は tree_diff の変わった行(_parse_tree_diff の結果)。渡すと作り直さない。
    """
    words = _DiffWords(diffs)
    if changed is None:
        changed = _parse_tree_diff(tree_diff, indented)
    keys = {key for _, key, _, _, _ in changed}
    parents = {ancestor for _, _, ancestors, _, _ in changed for ancestor in ancestors}
    explained = []
    for sign, key, ancestors, texts, text in changed:
        in_block = key in parents or any(a in keys and a.startswith(sign) for a in ancestors)
        explained.append((words.block and in_block) or words.explains(text, texts))
    # 同じ親の下で同じ語で始まる行の消えたものと足したもの(値の変更)は、どちらかが説明できれば両方説明できるとみなす
    groups: dict[tuple[tuple[str, ...], str], list[int]] = {}
    for index, (_, _, _, texts, text) in enumerate(changed):
        head = _tokens(text)[:1]
        if head:
            groups.setdefault((texts, head[0]), []).append(index)
    for members in groups.values():
        signs = {changed[i][0] for i in members}
        if len(signs) == 2 and any(explained[i] for i in members):
            for i in members:
                explained[i] = True
    return explained.count(False)
