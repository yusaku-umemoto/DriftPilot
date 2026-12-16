"""大きな PDF の添付で、差分のコマンドで引いたページだけを送るための部品(ADR-0288 / REQ-438)。

pypdf を読むのはこの部品だけ(import は関数の中で行い、起動時には読まない)。AI は呼ばない。ネットワークにはつながない。

## 決まり

- 100 ページ(PDF_WHOLE_MAX_PAGES)以下の PDF は今のまま丸ごと送る。超えるときは、差分の行の「骨組み」を各ページの頭の「見出し」に当てて、
  当たったページだけの PDF を作って送る。選べる上限は 30 ページ(PDF_PICK_MAX_PAGES)
- 親子の行: 差分の本文は ` > ` で親と子を連ねる行がある。連ねた全体から、子だけまで順に候補にする(command_parts / skeletons)。
  ` -> ` を含む構造化の行(`[changed] … -> …`)は、コマンドではないので引かない
- 骨組み(skeleton): 行の差分の印・[追加] などの印・`unparsed:`・省略の注記を外した 1 行を空白で分け、値の語を外した、英字で始まる語の並び。
  外す語は、引用符の中・`<secret:N>`・数と記号だけの語(`10,20,30`・`0.64514`)・アドレス(IPv4・IPv6・接頭辞つき・MAC)・
  英字で始まらない語・英字と数字と `_ . / -` 以外の文字(日本語など)を含む語。先頭の `no` も外す。
  元の行が 2 語以上なら、行の最後の語(設定の値の位置)も外す
  (例: `bgp neighbor 0 as 0.64514` → `bgp neighbor as`、`lan 0 vrrp group 0 preempt off` → `lan vrrp group preempt`)
- 見出し: 各ページの頭の 4 行(空行を除く)から、章の番号(`15.4.2` など)を外した行が ASCII だけなら、英字で始まる語の並び(小文字)。
  全ページの 10% 以上かつ 5 ページ以上の頭に出る同じ見出しは、毎ページの上下の題として除く
- 目次・索引らしいページ: 頭の 4 行に「目次・索引・contents・index」だけの短い行がある、または空でない行が 8 行以上あり半分以上が
  点線か空白の後の整数で終わる。見出しでは引かず、文字探しでは後ろに回す
- 引き方(pick): 差分の行の順 → 質問の語の順。同じページは 1 度。上限を超えたら後ろを落とす
  (a) 見出し: 骨組みを長い方から 1 語まで前から縮めて、見出しと語の並びが同じページを探す。最初に当たった長さのページを全部取り、
      当たったページの次のページが見出しを持たなければ、次のページも取る
  (b) 文字: (a) で当たらない行は、骨組みの頭の 2 語(1 語なら 1 語)を各ページの文字で数え、目次・索引らしくない・数が多い・ページ番号が若い順に 3 ページ
  (c) 質問の語: 質問の中の英字の語が続く範囲を、what・does・the などの言い回しの語で区切り、残った 2 語以上の並び(数・アドレスなどは飛ばす)を、
      頭から外しながら (a)(b) と同じに引く(`What does the bgp neighbor as setting do?` → `bgp neighbor as setting` から)
- 読めない PDF(暗号化で開くのにパスワードが要る・壊れた)は inspect が None を返す。編集にだけパスワードが要る PDF(空のパスワードで開ける)は読める

## 秘密

元のファイルのバイト列・各ページの文字・名前は、例外の文にも repr にも入れない(この部品は文字を返すだけで、ログに出さない)。
"""

import io
import logging
import math
import re
import string
import threading
import unicodedata
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from dataclasses import dataclass, field

PDF_WHOLE_MAX_PAGES = 100
PDF_PICK_MAX_PAGES = 30

# 見出しを取る頭の行数と、目次・索引らしいかを見る行数・割合
HEAD_LINES = 4
_TOC_MIN_LINES = 8
# 毎ページの上下の題とみなす割合と下限のページ数
_COMMON_RATIO = 0.10
_COMMON_MIN_PAGES = 5
# 文字探し(b)で取るページ数
_TEXT_SEARCH_PAGES = 3
# 「送るページ」の欄に書ける長さの上限(これより長い文は読めない書き方。数が長すぎて整数にできない文もここで断る)
PAGES_SPEC_MAX_CHARS = 200


@dataclass(frozen=True)
class PdfInfo:
    """読めた PDF の、ページ数と各ページの文字(丸ごと送る大きさ以下のときは持たない)。"""

    page_count: int
    texts: tuple[str, ...] | None = None

    def __repr__(self) -> str:
        return f"PdfInfo(page_count={self.page_count}, texts={self.texts is not None})"


@dataclass(frozen=True)
class Picked:
    """選んだページ(元の PDF の 1 始まりの番号の並び)。truncated は上限で後ろを落としたか。"""

    pages: tuple[int, ...]
    truncated: bool = False


class _Quiet(logging.Filter):
    """pypdf の警告を外に出さない(壊れ気味の PDF は読めても警告を出す)。"""

    def filter(self, record: logging.LogRecord) -> bool:  # noqa: A003
        return False


@contextmanager
def _quiet() -> Iterator[None]:
    logger = logging.getLogger("pypdf")
    gate = _Quiet()
    logger.addFilter(gate)
    try:
        yield
    finally:
        logger.removeFilter(gate)


def _open(data: bytes):  # noqa: ANN202 - pypdf の型は関数の中でだけ読む
    """pypdf で開く。開くのにパスワードが要る・壊れたときは例外(呼ぶ側が握る)。空のパスワードで開ける PDF は開く。"""
    from pypdf import PdfReader  # 起動時に読まない

    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        if int(reader.decrypt("")) == 0:  # NOT_DECRYPTED
            raise ValueError("pdf needs a password")  # 文に中身を入れない
    return reader


def inspect(data: bytes, *, with_texts: bool | None = None) -> PdfInfo | None:
    """PDF のページ数と、(100 ページを超えるときだけ)各ページの文字。開けない(パスワードが要る・壊れた)ときは None。

    各ページの文字は添付したときに 1 度だけ読む(送るたびに読み直さない)。1 ページの文字が読めないときは、そのページだけ空の文字にする。
    with_texts を渡すと、ページ数によらずその通りにする(テスト用)。
    """
    try:
        with _quiet():
            reader = _open(data)
            count = len(reader.pages)
            if count < 1:
                return None
            wanted = count > PDF_WHOLE_MAX_PAGES if with_texts is None else with_texts
            if not wanted:
                return PdfInfo(count)
            texts = []
            for page in reader.pages:
                try:
                    texts.append(page.extract_text() or "")
                except Exception:  # noqa: BLE001 - 読めないページは文字なしとして扱う
                    texts.append("")
            return PdfInfo(count, tuple(texts))
    except Exception:  # noqa: BLE001 - 開けない PDF(パスワード・壊れ・暗号の部品が無い)は None。文に中身を入れない
        return None


def subset(data: bytes, pages: Sequence[int]) -> bytes:
    """元のページ番号(1 始まり)の並びどおりのページだけの PDF のバイト列(メモリの中だけ。元のファイルは変えない)。

    同じ入力なら毎回同じバイト列になる(承認の照合に使う SHA-256 が確認のときと送るときでそろう)。
    """
    from pypdf import PdfWriter  # 起動時に読まない

    with _quiet():
        reader = _open(data)
        writer = PdfWriter()
        for number in pages:
            writer.add_page(reader.pages[number - 1])
        out = io.BytesIO()
        writer.write(out)
    return out.getvalue()


# --- 骨組み ---

_QUOTED = re.compile(r"\"[^\"]*\"|'[^']*'")
_SECRET = re.compile(r"<secret:\d+>")
_WORD = re.compile(r"[A-Za-z][A-Za-z0-9_./-]*")
_HEX = frozenset(string.hexdigits)
_DIFF_MARK = re.compile(r"^[\s+\-<>!]+")
_OP_TAG = re.compile(r"^\[[A-Za-z_ ]+\]\s*")
_UNPARSED = re.compile(r"^unparsed:\s*", re.IGNORECASE)
_DROPPED_NOTE = re.compile(r"\s{2}[(（][^)）]*[)）]\s*$")
_CHAPTER = re.compile(r"^\d+(?:\.\d+)*\.?")


def _is_mac(word: str) -> bool:
    """MAC アドレスの 2 つの形(aa:bb:cc:dd:ee:ff・aa-bb-cc-dd-ee-ff・aabb.ccdd.eeff)か。"""
    for separator, count, size in ((":", 6, 2), ("-", 6, 2), (".", 3, 4)):
        groups = word.split(separator)
        if len(groups) == count and all(len(group) == size and set(group) <= _HEX for group in groups):
            return True
    return False


def _is_address(word: str) -> bool:
    """アドレス(IPv4・IPv6・接頭辞つき・MAC の 3 つの形)か。"""
    import ipaddress

    try:
        ipaddress.ip_interface(word)
        return True
    except ValueError:
        pass
    return _is_mac(word)


def command_parts(line: str) -> list[str]:
    """差分の 1 行から、コマンドの行の並び(親の行 → 子の行)を取り出す。

    行頭の差分の印・[追加] などの印・unparsed:・除いた行数の注記を外し、親子の区切り(` > `)で分ける
    (例: `[added] unparsed: bgp neighbor 0 > as 0.64514` → [`bgp neighbor 0`, `as 0.64514`])。
    「[操作] カテゴリ 対象 / 項目: 変更前 -> 変更後」の形の行は、コマンドの行ではないので空の並び。
    """
    text = _DIFF_MARK.sub("", line.strip())
    text = _OP_TAG.sub("", text)
    text = _UNPARSED.sub("", text)
    text = _DROPPED_NOTE.sub("", text)
    if " -> " in text:
        return []
    return [part.strip() for part in text.split(" > ") if part.strip()]


def _keep(word: str) -> bool:
    """値でない語(コマンドの語)か。英字で始まり、英字・数字と _ . / - だけでできていて、アドレスでなく、秘密の記号でない。"""
    return bool(_WORD.fullmatch(word)) and not _is_address(word)


def _skeleton_of(text: str) -> tuple[str, ...]:
    text = _SECRET.sub('""', text)
    text = _QUOTED.sub('""', text)
    words = text.split()
    kept = [word.lower() if _keep(word) else None for word in words]
    if len(words) >= 2:
        kept[-1] = None  # 行の最後の語(設定の値の位置)
    result = [word for word in kept if word is not None]
    if result and result[0] == "no":
        result = result[1:]
    return tuple(result)


def skeletons(line: str) -> list[tuple[str, ...]]:
    """差分の 1 行の骨組みの候補(長い方から)。決まりはこのファイルの先頭に書いた。値だけの行は空の並び。

    親の行があるときは、親から子までをつないだ骨組みが先、次に親を 1 つずつ外した骨組み
    (Si-R の `bgp neighbor 0` の下の `as 0.64514` は、つないだ `bgp neighbor as` で引く。Cisco の `router bgp` の下の
    `neighbor … remote-as …` は、つないだ骨組みが当たらなければ子だけの `neighbor remote-as` で引く)。
    """
    parts = command_parts(line)
    found: list[tuple[str, ...]] = []
    for start in range(len(parts)):
        words = _skeleton_of(" ".join(parts[start:]))
        if words and words not in found:
            found.append(words)
    return found


def skeleton(line: str) -> tuple[str, ...]:
    """差分の 1 行の骨組み(小文字の語の並び。親の行があればつないだもの)。値だけの行は空の並び。"""
    found = skeletons(line)
    return found[0] if found else ()


# --- 見出し ---


def _line_heading(line: str) -> tuple[str, ...] | None:
    """1 行の見出し(章の番号を外した、英字で始まる語の並び。小文字)。ASCII だけでない・語が無ければ None。"""
    text = _CHAPTER.sub("", line.strip()).strip()
    if not text or not text.isascii():
        return None
    words = tuple(word.lower() for word in text.split() if _WORD.fullmatch(word))
    return words or None


def _head_lines(text: str) -> list[str]:
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    return lines[:HEAD_LINES]


_TOC_WORDS = frozenset({"contents", "index", "目次", "索引"})
_LEADER = re.compile(r"(?:\.{2,}|\s)\s*\d+\s*$")


def _toc_like(text: str) -> bool:
    """目次・索引らしいページか(頭の 4 行に題の行がある、または点線か空白の後のページ番号で終わる行が半分以上)。"""
    for line in _head_lines(text):
        words = [word.strip(".:：・-—").casefold() for word in line.split()]
        if len(words) <= 3 and any(word in _TOC_WORDS for word in words):
            return True
        if len(line) <= 20 and ("目次" in line or "索引" in line):
            return True
    lines = [line for line in text.splitlines() if line.strip()]
    if len(lines) < _TOC_MIN_LINES:
        return False
    numbered = sum(1 for line in lines if _LEADER.search(line))
    return numbered * 2 >= len(lines)


@dataclass(frozen=True)
class _Index:
    """各ページの文字から作る引き用の値。"""

    page_count: int
    headings: tuple[frozenset[tuple[str, ...]], ...]  # 各ページの見出し(毎ページの題を除く。目次らしいページは空)
    has_heading: tuple[bool, ...]  # 見出しを持つか(毎ページの題を除いた後。目次らしいページも真になりうる)
    toc: tuple[bool, ...]
    normalized: tuple[str, ...]  # 空白をまとめ、小文字にそろえた文字
    # 文字探しの結果(骨組みの頭の 2 語 → ページ)。同じ語を何度も探さない。比べない・repr に出さない
    text_found: dict = field(default_factory=dict, compare=False, repr=False)


def _build_index(texts: Sequence[str]) -> _Index:
    raw = [frozenset(h for h in (_line_heading(line) for line in _head_lines(text)) if h is not None) for text in texts]
    counts: dict[tuple[str, ...], int] = {}
    for found in raw:
        for heading in found:
            counts[heading] = counts.get(heading, 0) + 1
    limit = max(_COMMON_MIN_PAGES, math.ceil(len(texts) * _COMMON_RATIO))
    common = {heading for heading, count in counts.items() if count >= limit}
    toc = tuple(_toc_like(text) for text in texts)
    kept = tuple(frozenset(found - common) for found in raw)
    headings = tuple(frozenset() if is_toc else found for found, is_toc in zip(kept, toc, strict=True))
    return _Index(
        len(texts),
        headings,
        tuple(bool(found) for found in kept),
        toc,
        tuple(" ".join(text.split()).lower() for text in texts),
    )


def build_index(texts: Sequence[str]) -> _Index:
    """各ページの文字から引き用の値を作る(100 ページを超える PDF を添付したときに 1 度だけ作り、選ぶたびには作り直さない)。"""
    return _build_index(texts)


def headings_of(texts: Sequence[str]) -> list[frozenset[tuple[str, ...]]]:
    """各ページの見出し(テスト・調べ用)。毎ページの上下の題と、目次・索引らしいページの見出しは除く。"""
    return list(_build_index(texts).headings)


# --- 引き方 ---


def _by_heading(index: _Index, words: tuple[str, ...]) -> list[int]:
    """見出しで引く。骨組みを長い方から 1 語まで前から縮めて、最初に当たった長さのページ(元の番号の昇順)。"""
    for size in range(len(words), 0, -1):
        key = words[:size]
        found = [number for number, headings in enumerate(index.headings, start=1) if key in headings]
        if not found:
            continue
        taken: list[int] = []
        for number in found:
            taken.append(number)
            following = number + 1
            if following <= index.page_count and not index.has_heading[following - 1]:
                taken.append(following)  # 説明が 2 ページにまたがる場合
        return taken
    return []


def _by_text(index: _Index, words: tuple[str, ...]) -> list[int]:
    """文字で探す。骨組みの頭の 2 語(1 語なら 1 語)を各ページの文字で数え、目次らしくない→数が多い→ページ番号が若い順に 3 ページ。"""
    key = " ".join(words[:2])
    if not key:
        return []
    known = index.text_found.get(key)
    if known is not None:
        return list(known)
    pattern = re.compile(r"(?<![A-Za-z0-9_./-])" + re.escape(key) + r"(?![A-Za-z0-9_-])")
    ranked = []
    for number, text in enumerate(index.normalized, start=1):
        if key not in text:  # 速い前振るい(正規表現は、語が入っているページだけ)
            continue
        count = len(pattern.findall(text))
        if count:
            ranked.append((index.toc[number - 1], -count, number))
    ranked.sort()
    found = [number for _toc, _count, number in ranked[:_TEXT_SEARCH_PAGES]]
    index.text_found[key] = tuple(found)
    return found


# 質問の文の、コマンドの語ではない英語の語(これで区切って、残りの並びを引く)
_QUESTION_STOP_WORDS = frozenset(
    "a an the is are was were be been being do does did done can could should would will shall may might must "
    "what which who whom whose when where why how this that these those of about than then and or but so such there here "
    "please tell me show explain describe mean means i you we they he she my your our their"
    " there's what's how's".split()
)


def _question_skeletons(question: str) -> list[list[tuple[str, ...]]]:
    """質問の中の、コマンドらしい英字の語が 2 語以上続く並びの候補(骨組みと同じ外し方。ただし最後の語は外さない)。

    英字の語が続く範囲を、a・the・what・does のような質問の言い回しの語で区切り、残った 2 語以上の並びを 1 つの問いにする。
    1 つの問いは、並びの頭から外していった候補(長い方から。2 語以上)。
    (例: `What does the bgp neighbor as setting do?` → [`bgp neighbor as setting`, `neighbor as setting`, `as setting`])
    """
    found: list[list[tuple[str, ...]]] = []
    for segment in re.split(r"[^\x20-\x7e]+|[?!;,]", question):
        words: list[str] = []
        runs: list[list[str]] = [words]
        for word in segment.split():
            word = word.strip("()[]{}.:;\"'")
            if _SECRET.fullmatch(word):
                continue
            if _keep(word):
                lowered = word.lower()
                if lowered in _QUESTION_STOP_WORDS and lowered != "no":
                    words = []
                    runs.append(words)
                else:
                    words.append(lowered)  # 値の語(数・アドレスなど)は飛ばすだけ(並びは切らない)
        for run in runs:
            if run and run[0] == "no":
                run = run[1:]
            if len(run) >= 2:
                found.append([tuple(run[start:]) for start in range(len(run) - 1)])
    return found


def pick(
    texts: Sequence[str],
    diff_lines: Sequence[str],
    question: str | None = None,
    *,
    index: _Index | None = None,
) -> Picked:
    """差分の行の順 → 質問の語の順に、送るページを選ぶ。1 ページも当たらなければ pages が空。

    texts は各ページの文字(inspect が返したもの)。上限(PDF_PICK_MAX_PAGES)を超えたら後ろを落とし、truncated を立てる
    (上限を超えたと分かった時点で探すのをやめる)。index は build_index で作った物(渡さなければここで作る)。
    """
    if index is None:
        index = _build_index(texts)
    queries: list[list[tuple[str, ...]]] = []
    for line in diff_lines:
        candidates = skeletons(line)
        if candidates and candidates not in queries:
            queries.append(candidates)
    for candidates in _question_skeletons(question or ""):
        if candidates not in queries:
            queries.append(candidates)
    order: list[int] = []
    seen: set[int] = set()
    for candidates in queries:
        found: list[int] = []
        for words in candidates:
            found = _by_heading(index, words)
            if found:
                break
        if not found:
            found = _by_text(index, candidates[0])
        for number in found:
            if number not in seen:
                seen.add(number)
                order.append(number)
        if len(order) > PDF_PICK_MAX_PAGES:
            break  # 31 ページ集まったら、あとは落とすだけなので探さない
    truncated = len(order) > PDF_PICK_MAX_PAGES
    return Picked(tuple(order[:PDF_PICK_MAX_PAGES]), truncated)


# --- 添付 1 件が持つ作り置き ---

_PICKS_KEPT = 8
_SUBSETS_KEPT = 4


class PageCache:
    """100 ページを超える PDF の添付 1 件が持つ作り置き(REQ-438)。件と同じだけ生きる(外す・クリア・窓を閉じると、件と一緒に消える)。

    - 引き用の値(index): 添付したときに 1 度だけ作る(画面を描き直すたびには作らない)
    - 選んだ結果(pick): (差分の行, 質問) ごと。同じ材料なら選び直さない
    - 選んだページだけの PDF(subset): ページの並びごと。確認・承認・送る・続けての質問で同じ物を作り直さない
    ワーカーのスレッドと画面のスレッドの両方から使うので、ロックで守る。比べない・複製しない・repr に出さない。
    """

    def __init__(self) -> None:
        self._lock = threading.RLock()
        self._index: _Index | None = None
        self._picks: dict[tuple[tuple[str, ...], str | None], Picked] = {}
        self._subsets: dict[tuple[int, ...], bytes] = {}

    def __repr__(self) -> str:
        return "PageCache()"

    def __copy__(self) -> "PageCache":
        return self  # dataclasses.replace(欄だけ変えた件)で同じ作り置きを使う

    def __deepcopy__(self, memo: dict) -> "PageCache":
        return PageCache()  # ロックは複製できない。複製した件は作り置きなしから始める

    def index(self, texts: Sequence[str]) -> _Index:
        with self._lock:
            if self._index is None:
                self._index = _build_index(texts)
            return self._index

    def pick(self, texts: Sequence[str], diff_lines: Sequence[str], question: str | None) -> Picked:
        key = (tuple(diff_lines), question)
        with self._lock:
            known = self._picks.get(key)
            if known is None:
                known = pick(texts, diff_lines, question, index=self.index(texts))
                if len(self._picks) >= _PICKS_KEPT:
                    self._picks.pop(next(iter(self._picks)), None)
                self._picks[key] = known
            return known

    def subset(self, data: bytes, pages: Sequence[int]) -> bytes:
        key = tuple(pages)
        with self._lock:
            known = self._subsets.get(key)
            if known is None:
                known = subset(data, key)
                if len(self._subsets) >= _SUBSETS_KEPT:
                    self._subsets.pop(next(iter(self._subsets)), None)
                self._subsets[key] = known
            return known


# --- 「送るページ」の欄 ---

_DASHES = "‐‑‒–—―−~〜～"
_TERM = re.compile(r"(\d+)(?:-(\d+))?")


def parse_pages(text: str, page_count: int) -> Picked | None:
    """「送るページ」の欄の読み方(例 `800-830, 405`)。読めなければ None(範囲の外・逆・数でない・空の項)。

    全角をそろえ(NFKC)、区切りは `,` と `、`、範囲は `-`・`〜`・`~`。書いた順に並べ、重なりは 1 度にして、30 を超えたら先頭の 30(truncated)。
    """
    if len(text) > PAGES_SPEC_MAX_CHARS:
        return None  # 長すぎる文は読めない書き方(桁の多い数で整数にできない文もここで断る)
    normalized = unicodedata.normalize("NFKC", text).replace("、", ",")
    for dash in _DASHES:
        normalized = normalized.replace(dash, "-")
    pages: list[int] = []
    seen: set[int] = set()
    normalized = re.sub(r"\s*([-,])\s*", r"\1", normalized.strip())  # 区切りの前後の空白だけを外す(数の間の空白は誤り)
    for term in normalized.split(","):
        match = _TERM.fullmatch(term)
        if match is None:
            return None
        try:
            first = int(match.group(1))
            last = int(match.group(2)) if match.group(2) is not None else first
        except ValueError:
            return None  # 整数にできない長さの数
        if first < 1 or last < first or last > page_count:
            return None
        for number in range(first, last + 1):
            if number not in seen:
                seen.add(number)
                pages.append(number)
    truncated = len(pages) > PDF_PICK_MAX_PAGES
    return Picked(tuple(pages[:PDF_PICK_MAX_PAGES]), truncated)
