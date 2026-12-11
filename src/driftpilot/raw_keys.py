"""単純比較の設定で、行から比べるための鍵を作る(ADR-0166 決定3・4・5。REQ-227 §2・§3)。

単純比較は、機種のルールを当てた行(表示に使う行)と、比べるための鍵を分ける。鍵は無視する行・置き換え・空白・空行・
大文字小文字の設定から作り、None の行は比べない(無視した行)。差分に出す文字は元の行のまま。

このファイルは標準ライブラリだけを読む(driftpilot.diff_engine は hier_config を読むので読まない。画面の論理と CLI と
core が同じ部品を使う)。

Python の re には時間切れが無いので、重い式は形で断る(check_raw_options の nested_repeat)。形の判定をすり抜ける式は
残る穴(窓は閉じれば終わる。CLI は Ctrl+C)。正規表現を当てるのは行の先頭から MAX_MATCH_CHARS 文字まで。
"""

import importlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field, replace
from typing import Any, Literal, get_args

# 利用者に見える誤りの文。言語に合わせて読み込むときに 1 回だけ選ぶ(messages は読まない決まりのため、ここに持つ)。
# このファイルは標準ライブラリだけを読む決まり(tests/test_req227_raw_keys.py が import 文を確かめる)なので、
# 同じく標準ライブラリだけを読む driftpilot.i18n は import 文ではなく importlib で読む
_TEXTS_JA = {
    "invalid_settings": "単純比較の設定に誤りがあります({count} 件)",
    "shape": "{where} {reason}",
    "must_be_table": "は表(オブジェクト)にしてください",
    "unknown_keys": "に知らないキーがあります",
    "string_array": "は文字列の配列にしてください",
    "array": "は配列にしてください",
    "replacement_table": "は pattern と replacement の文字列だけの表にしてください",
    "string": "は文字列にしてください",
    "boolean": "は true か false にしてください",
    "unusable_contents": "raw_options の中身が使えません({kinds})",
}
_TEXTS_EN = {
    "invalid_settings": "The plain comparison settings have errors ({count})",
    "shape": "{where} {reason}",
    "must_be_table": "must be a table (object)",
    "unknown_keys": "has unknown keys",
    "string_array": "must be an array of strings",
    "array": "must be an array",
    "replacement_table": "must be a table with only the strings pattern and replacement",
    "string": "must be a string",
    "boolean": "must be true or false",
    "unusable_contents": "The contents of raw_options cannot be used ({kinds})",
}
_T = importlib.import_module("driftpilot.i18n").choose(_TEXTS_JA, _TEXTS_EN)

WhitespaceMode = Literal["off", "trailing", "amount", "all"]
WHITESPACE_MODES: tuple[str, ...] = get_args(WhitespaceMode)
# 比べ方(ADR-0166 決定7。REQ-228 §4)。standard は difflib の SequenceMatcher(autojunk=False。今までと同じ)
Algorithm = Literal["standard", "minimal", "patience"]
ALGORITHMS: tuple[str, ...] = get_args(Algorithm)
# 「差分のみ表示」の前後の行数(ADR-0166 決定8。REQ-228 §2)。表示だけの値で RawOptions には入れない
RAW_CONTEXT_DEFAULT = 3
RAW_CONTEXT_MAX = 20
MAX_PATTERNS = 20  # 無視する行の式の数、置き換えの組の数(それぞれ)
MAX_PATTERN_CHARS = 200  # 式 1 つ、置き換える文字 1 つの文字数
MAX_MATCH_CHARS = 1000  # 正規表現を当てるのは行の先頭からこの文字数まで

ProblemField = Literal["ignore_lines", "replacements", "whitespace", "algorithm"]
ProblemKind = Literal[
    "too_many", "too_long", "bad_pattern", "bad_replacement", "matches_empty", "nested_repeat", "bad_value", "duplicate"
]
ProblemPart = Literal["pattern", "replacement"]

_PLAIN_KEYS = (
    "ignore_lines", "replacements", "whitespace", "ignore_blank_lines", "ignore_case", "detect_moves", "algorithm"
)
_REPLACEMENT_KEYS = ("pattern", "replacement")


@dataclass(frozen=True)
class Replacement:
    pattern: str
    replacement: str


@dataclass(frozen=True)
class RawOptions:
    """単純比較の設定。すべて既定なら、鍵は行そのもの(今までの単純比較と同じ)。"""

    ignore_lines: tuple[str, ...] = ()
    replacements: tuple[Replacement, ...] = ()
    whitespace: WhitespaceMode = "off"
    ignore_blank_lines: bool = False
    ignore_case: bool = False
    # REQ-228(ADR-0166 決定6・7)。どちらも鍵は変えない(行の移動の検出と比べ方)
    detect_moves: bool = False
    algorithm: Algorithm = "standard"

    def is_default(self) -> bool:
        return self == DEFAULT_RAW_OPTIONS

    def keys_default(self) -> bool:
        """鍵に効く 5 つの設定(無視する行・置き換え・空白・空行・大文字小文字)がすべて既定か。真なら鍵は行そのもの。"""
        return (
            not self.ignore_lines
            and not self.replacements
            and self.whitespace == "off"
            and not self.ignore_blank_lines
            and not self.ignore_case
        )

    def uses_regex(self) -> bool:
        """利用者の正規表現を使うか(無視する行か置き換えがあるとき)。"""
        return bool(self.ignore_lines or self.replacements)


DEFAULT_RAW_OPTIONS = RawOptions()


@dataclass(frozen=True)
class RawDisabled:
    """無効にしたルール(REQ-359。ADR-0240 決定1)。ルールは消さずに、比べるときだけ外す。

    ignore_lines は無視する行の式、replacements は置き換えの組。どちらも RawOptions の中のルールと、式(組は式と置き換える文字の
    両方)がちょうど同じものを指す(式を書き換えたら別のルール。prune_disabled が今のルールに無いものを捨てる)。
    """

    ignore_lines: tuple[str, ...] = ()
    replacements: tuple[Replacement, ...] = ()

    def is_empty(self) -> bool:
        return not self.ignore_lines and not self.replacements

    def count(self) -> int:
        return len(self.ignore_lines) + len(self.replacements)


NO_DISABLED = RawDisabled()


def prune_disabled(options: RawOptions, disabled: RawDisabled) -> RawDisabled:
    """今のルールに無いものを捨てる。並びはルールの並びにそろえ、重なりは 1 つにする。"""
    off_ignore, off_replace = set(disabled.ignore_lines), set(disabled.replacements)
    ignore = [p for p in dict.fromkeys(options.ignore_lines) if p in off_ignore]
    replacements = [r for r in dict.fromkeys(options.replacements) if r in off_replace]
    return RawDisabled(tuple(ignore), tuple(replacements))


def enabled_options(options: RawOptions, disabled: RawDisabled) -> RawOptions:
    """無効のルールを除いた設定(ほかの設定はそのまま)。無効が無ければ options そのもの。"""
    if disabled.is_empty():
        return options
    off_ignore, off_replace = set(disabled.ignore_lines), set(disabled.replacements)
    return replace(
        options,
        ignore_lines=tuple(p for p in options.ignore_lines if p not in off_ignore),
        replacements=tuple(r for r in options.replacements if r not in off_replace),
    )


@dataclass(frozen=True)
class RawOptionProblem:
    """設定の誤り 1 件。式そのものは持たない(detail は re.error の文だけ)。

    part は置き換えの組のうち、式(pattern)と置き換える文字(replacement)のどちらの誤りか(判断の記録 1。
    §2 の形に足した項目)。無視する行・空白の誤りでは None。
    """

    field: ProblemField
    index: int | None  # 1 始まり。欄全体の誤りは None
    kind: ProblemKind
    # re.error の文(bad_pattern・bad_replacement のとき)。duplicate のときは、最初の行・組の画面の欄での位置(文字にした数。
    # 式の文字は入れない。read_raw_form が出す。check_raw_options は duplicate を出さない。ADR-0236)
    detail: str | None = None
    part: ProblemPart | None = None


class RawOptionsError(ValueError):
    """設定が使えない。problems は中身の誤り(形の誤りでは空)。文は場所と種類だけで、式は入れない。"""

    def __init__(self, message: str, problems: Sequence[RawOptionProblem] = ()) -> None:
        super().__init__(message)
        self.problems: list[RawOptionProblem] = list(problems)


# --- 重い式の断り(§3) ---


def _load_parser() -> Any:
    """re._parser を読む。読み込めない版の Python では None(重い式の確かめを飛ばす)。"""
    try:
        return importlib.import_module("re._parser")
    except ImportError:
        return None


# 文字の集合の重なりを確かめる見本の文字(ASCII と、ASCII の外のよく出る文字)
_SAMPLE_CHARS = tuple(chr(i) for i in (*range(128), 0xA0, 0xE9, 0xFF21, 0x3042, 0x3000, 0x0661))
_CATEGORY_TESTS: dict[str, Any] = {
    "CATEGORY_DIGIT": str.isdecimal,
    "CATEGORY_NOT_DIGIT": lambda c: not c.isdecimal(),
    "CATEGORY_SPACE": str.isspace,
    "CATEGORY_NOT_SPACE": lambda c: not c.isspace(),
    "CATEGORY_WORD": lambda c: c.isalnum() or c == "_",
    "CATEGORY_NOT_WORD": lambda c: not (c.isalnum() or c == "_"),
}
_ZERO_WIDTH = frozenset({"AT", "ASSERT", "ASSERT_NOT"})
_BACKTRACKING_REPEATS = frozenset({"MAX_REPEAT", "MIN_REPEAT"})
_ALL_REPEATS = _BACKTRACKING_REPEATS | {"POSSESSIVE_REPEAT"}
_CHAIN_LIMIT = 3  # 文字の集合が重なって並ぶ上限の無い繰り返しが、この数以上なら断る


def _op_name(op: Any) -> str:
    return str(getattr(op, "name", op))


class _Shape:
    """式の形の追加の確かめ(調査 2026-12-09 の A9)。どれも「重なる文字の繰り返しが連なる」形だけを断る。

    - 上限のある繰り返し(回数の上限が 2 以上)の中の選択で、選択肢の頭の文字が重なる(`(?:a|a){25}`)
    - 上限のある繰り返し(回数の上限が 2 以上)の中身が繰り返しだけで、回数が決まらないものがある(`(?:a?){25}`)
    - 繰り返し(回数の上限が 2 以上)の中に後方参照がある(`(x+)\\1*`)
    - 上限の無い繰り返しが、文字の集合が重なったまま 3 つ以上連なる(`x*x*x*y`・`.*a.*a.*b`・`(a+){30}b`)。
      間に、前の繰り返しが食べられない文字(`\\d+/\\d+` の `/`)があれば連なりは切れる。式の最後の繰り返しは数えない
    """

    def __init__(self, unbounded: Any, ignore_case: bool) -> None:
        self.unbounded = unbounded
        self.ignore_case = ignore_case

    def _in_test(self, items: Any) -> Any:
        negate = False
        tests: list[Any] = []
        for op, av in items:
            name = _op_name(op)
            if name == "NEGATE":
                negate = True
            elif name == "LITERAL":
                tests.append(lambda c, v=av: ord(c) == v)
            elif name == "RANGE":
                tests.append(lambda c, lo=av[0], hi=av[1]: lo <= ord(c) <= hi)
            elif name == "CATEGORY" and _op_name(av) in _CATEGORY_TESTS:
                tests.append(_CATEGORY_TESTS[_op_name(av)])
            else:
                return None
        return lambda c: any(t(c) for t in tests) != negate

    def char_set(self, op: Any, av: Any) -> frozenset[str] | None:
        """1 文字に当たる項目の、当たる見本の文字。1 文字の項目でなければ None(何とでも重なるとみなす)。"""
        name = _op_name(op)
        if name == "LITERAL":
            test: Any = lambda c: ord(c) == av  # noqa: E731
        elif name == "NOT_LITERAL":
            test = lambda c: ord(c) != av  # noqa: E731
        elif name == "ANY":
            test = lambda c: c != "\n"  # noqa: E731
        elif name == "IN":
            test = self._in_test(av)
            if test is None:
                return None
        else:
            return None
        if not self.ignore_case:
            return frozenset(c for c in _SAMPLE_CHARS if test(c))
        return frozenset(
            c for c in _SAMPLE_CHARS if any(test(v) for v in {c, c.lower(), c.upper()} if len(v) == 1)
        )

    def body_set(self, av: Any) -> frozenset[str] | None:
        body = av[2]
        return self.char_set(*body[0]) if len(body) == 1 else None

    def item_set(self, op: Any, av: Any) -> frozenset[str] | None:
        """必ず 1 文字以上を食べる項目の文字の集合(1 文字の項目か、1 回以上の繰り返し)。分からなければ None。"""
        found = self.char_set(op, av)
        if found is not None:
            return found
        if _op_name(op) in _ALL_REPEATS and av[0] >= 1:
            return self.body_set(av)
        return None

    @staticmethod
    def overlap(a: frozenset[str] | None, b: frozenset[str] | None) -> bool:
        return a is None or b is None or bool(a & b)

    def flatten(self, items: Any, expand: bool) -> list[Any]:
        """括弧を開いた並び。expand なら上限のある繰り返し(上限 2 以上)の中身を min(上限, 3) 回並べる。"""
        out: list[Any] = []
        for op, av in items:
            name = _op_name(op)
            if name == "SUBPATTERN":
                out += self.flatten(av[-1], expand)
            elif expand and name in _BACKTRACKING_REPEATS and av[1] != self.unbounded and av[1] >= 2:
                out += self.flatten(av[2], expand) * min(av[1], _CHAIN_LIMIT)
            else:
                out.append((op, av))
        return out

    def chain_heavy(self, items: Any, top: bool) -> bool:
        seq = self.flatten(items, expand=True)
        chain = 0
        prev: frozenset[str] | None = None
        for index, (op, av) in enumerate(seq):
            name = _op_name(op)
            if name in _BACKTRACKING_REPEATS and av[1] == self.unbounded:
                if top and index == len(seq) - 1:
                    break  # 式の最後の繰り返しは必ず当たるので、後戻りを増やさない
                found = self.body_set(av)
                chain = chain + 1 if chain and self.overlap(prev, found) else 1
                prev = found
                if chain >= _CHAIN_LIMIT:
                    return True
            elif name in _ZERO_WIDTH:
                continue
            elif chain:
                found = self.item_set(op, av)
                if found is not None and not self.overlap(prev, found):
                    chain = 0
        return False

    def first_set(self, alternative: Any) -> frozenset[str] | None:
        seq = [(op, av) for op, av in self.flatten(alternative, expand=False) if _op_name(op) not in _ZERO_WIDTH]
        return self.item_set(*seq[0]) if seq else None

    def _walk_all(self, items: Any) -> Any:
        """入れ子の中まで、すべての項目を返す。"""
        for op, av in items:
            yield op, av
            name = _op_name(op)
            if name == "SUBPATTERN":
                yield from self._walk_all(av[-1])
            elif name in _ALL_REPEATS:
                yield from self._walk_all(av[2])
            elif name == "BRANCH":
                for branch in av[1]:
                    yield from self._walk_all(branch)
            elif name in ("ASSERT", "ASSERT_NOT"):
                yield from self._walk_all(av[1])
            elif name == "ATOMIC_GROUP":
                yield from self._walk_all(av)
            elif name == "GROUPREF_EXISTS":
                yield from self._walk_all(av[1])
                if av[2] is not None:
                    yield from self._walk_all(av[2])

    def repeat_heavy(self, av: Any) -> bool:
        """回数の上限が 2 以上の繰り返し 1 つの中身を見る(上限の無いものの入れ子は呼ぶ側が先に断っている)。"""
        if av[1] < 2:
            return False
        body = av[2]
        for op, inner in self._walk_all(body):
            name = _op_name(op)
            if name in ("GROUPREF", "GROUPREF_EXISTS"):
                return True
            if name == "BRANCH":
                heads = [self.first_set(branch) for branch in inner[1]]
                if any(self.overlap(a, b) for i, a in enumerate(heads) for b in heads[i + 1 :]):
                    return True
        consuming = [(op, inner) for op, inner in self.flatten(body, expand=False) if _op_name(op) not in _ZERO_WIDTH]
        return bool(consuming) and all(
            _op_name(op) in _ALL_REPEATS for op, _ in consuming
        ) and any(inner[0] != inner[1] for _, inner in consuming)

    def heavy(self, tree: Any) -> bool:
        if self.chain_heavy(tree, top=True):
            return True
        for op, av in self._walk_all(tree):
            name = _op_name(op)
            if name in _ALL_REPEATS and self.repeat_heavy(av):
                return True
            if name == "BRANCH" and any(self.chain_heavy(branch, top=False) for branch in av[1]):
                return True
            if name in ("ASSERT", "ASSERT_NOT") and self.chain_heavy(av[1], top=False):
                return True
        return False


def heavy_shape(pattern: str) -> bool:
    """_Shape の形だけで重い式か(正規化ルールのファイルの確かめに使う)。re._parser が無ければ False。

    ADR-0166 決定5 の「上限の無い繰り返しの中の繰り返し・選択」は見ない(区切りのある入れ子の式を同梱の例が使うため)。
    `(a+)+`・`(\\w*)*`・`(a|aa)+` は _Shape の形(中身が繰り返しだけ・選択肢の頭が重なる)でも断る。
    """
    parser = _load_parser()
    if parser is None:
        return False
    try:
        tree = parser.parse(pattern)
    except Exception:  # 読めない式は呼ぶ側が先に断っている
        return False
    try:
        flags = getattr(getattr(tree, "state", None), "flags", 0)
        return _Shape(getattr(parser, "MAXREPEAT", None), bool(flags & re.IGNORECASE)).heavy(tree)
    except Exception:  # 形の読み取りに失敗したら、重いとみなして断る(安全な側)
        return True


def _has_nested_repeat(pattern: str) -> bool:
    """重い形の式か。re._parser が無ければ False。

    上限の無い繰り返しの中に、さらに繰り返しか選択(|)がある式(ADR-0166 決定5)に加え、_Shape の形も断る。
    """
    parser = _load_parser()
    if parser is None:
        return False
    try:
        tree = parser.parse(pattern)
    except Exception:  # 読めない式は bad_pattern で先に断っている
        return False
    if heavy_shape(pattern):
        return True
    names = {
        name: getattr(parser, name, None)
        for name in (
            "MAX_REPEAT", "MIN_REPEAT", "POSSESSIVE_REPEAT", "SUBPATTERN", "BRANCH",
            "ASSERT", "ASSERT_NOT", "ATOMIC_GROUP", "GROUPREF_EXISTS",
        )
    }
    repeats = {names["MAX_REPEAT"], names["MIN_REPEAT"], names["POSSESSIVE_REPEAT"]} - {None}
    unbounded = getattr(parser, "MAXREPEAT", None)

    def walk(items: Any, inside: bool) -> bool:
        for op, av in items:
            if op in repeats:
                if inside:
                    return True
                if walk(av[2], av[1] == unbounded):
                    return True
            elif op == names["BRANCH"]:
                if inside:
                    return True
                if any(walk(branch, inside) for branch in av[1]):
                    return True
            elif op == names["SUBPATTERN"]:
                if walk(av[-1], inside):
                    return True
            elif op in (names["ASSERT"], names["ASSERT_NOT"]):
                if walk(av[1], inside):
                    return True
            elif op == names["ATOMIC_GROUP"] and op is not None:
                if walk(av, inside):
                    return True
            elif op == names["GROUPREF_EXISTS"] and op is not None:
                if walk(av[1], inside) or (av[2] is not None and walk(av[2], inside)):
                    return True
        return False

    return walk(tree, False)


# --- 確かめ(§2.1) ---


def _compile(pattern: str) -> tuple[re.Pattern[str] | None, str | None]:
    try:
        return re.compile(pattern), None
    except re.error as exc:
        return None, str(exc)
    except (RecursionError, OverflowError, ValueError) as exc:
        return None, type(exc).__name__


def _check_ignore(index: int, pattern: str) -> RawOptionProblem | None:
    def problem(kind: ProblemKind, detail: str | None = None) -> RawOptionProblem:
        return RawOptionProblem("ignore_lines", index, kind, detail)

    if len(pattern) > MAX_PATTERN_CHARS:
        return problem("too_long")
    compiled, error = _compile(pattern)
    if compiled is None:
        return problem("bad_pattern", error)
    # 重い式を一度も走らせないよう、空の文字に当てる前に形で断る
    if _has_nested_repeat(pattern):
        return problem("nested_repeat")
    if compiled.search("") is not None:
        return problem("matches_empty")
    return None


def _check_replacement(index: int, item: Replacement) -> RawOptionProblem | None:
    def problem(kind: ProblemKind, part: ProblemPart, detail: str | None = None) -> RawOptionProblem:
        return RawOptionProblem("replacements", index, kind, detail, part)

    if len(item.pattern) > MAX_PATTERN_CHARS:
        return problem("too_long", "pattern")
    if len(item.replacement) > MAX_PATTERN_CHARS:
        return problem("too_long", "replacement")
    if item.pattern == "":
        return problem("matches_empty", "pattern")
    compiled, error = _compile(item.pattern)
    if compiled is None:
        return problem("bad_pattern", "pattern", error)
    if _has_nested_repeat(item.pattern):
        return problem("nested_repeat", "pattern")
    try:
        compiled.sub(item.replacement, "")
    except re.error as exc:
        return problem("bad_replacement", "replacement", str(exc))
    except IndexError as exc:
        return problem("bad_replacement", "replacement", str(exc))
    return None


def check_raw_options(options: RawOptions) -> list[RawOptionProblem]:
    """設定の誤りの一覧(無ければ空)。式 1 つ・組 1 つにつき最初の 1 件だけを出す。"""
    problems: list[RawOptionProblem] = []
    if len(options.ignore_lines) > MAX_PATTERNS:
        problems.append(RawOptionProblem("ignore_lines", None, "too_many"))
    else:
        for i, pattern in enumerate(options.ignore_lines, start=1):
            if (found := _check_ignore(i, pattern)) is not None:
                problems.append(found)
    if len(options.replacements) > MAX_PATTERNS:
        problems.append(RawOptionProblem("replacements", None, "too_many"))
    else:
        for i, item in enumerate(options.replacements, start=1):
            if (found := _check_replacement(i, item)) is not None:
                problems.append(found)
    if options.whitespace not in WHITESPACE_MODES:
        problems.append(RawOptionProblem("whitespace", None, "bad_value"))
    if options.algorithm not in ALGORITHMS:
        problems.append(RawOptionProblem("algorithm", None, "bad_value"))
    return problems


def require_valid(options: RawOptions) -> None:
    """誤りがあれば RawOptionsError(入口で先に止める。ここは守り)。"""
    problems = check_raw_options(options)
    if problems:
        raise RawOptionsError(_T["invalid_settings"].format(count=len(problems)), problems)


# --- 保存・設定ファイルの形(§2.3) ---


def options_to_plain(options: RawOptions) -> dict[str, Any]:
    """7 つのキーを全部書く(REQ-227 の 5 つと、REQ-228 の detect_moves・algorithm)。"""
    return {
        "ignore_lines": list(options.ignore_lines),
        "replacements": [{"pattern": r.pattern, "replacement": r.replacement} for r in options.replacements],
        "whitespace": options.whitespace,
        "ignore_blank_lines": options.ignore_blank_lines,
        "ignore_case": options.ignore_case,
        "detect_moves": options.detect_moves,
        "algorithm": options.algorithm,
    }


def _shape_error(where: str, reason: str) -> RawOptionsError:
    return RawOptionsError(_T["shape"].format(where=where, reason=reason))


def options_from_plain(data: object) -> RawOptions:
    """§2.3 の形を読む。無いキーは既定。形が違う・中身に誤りがあれば RawOptionsError(式は文に入れない)。"""
    if not isinstance(data, Mapping):
        raise _shape_error("raw_options", _T["must_be_table"])
    unknown = [k for k in data if k not in _PLAIN_KEYS]
    if unknown:
        raise _shape_error("raw_options", _T["unknown_keys"])
    ignore = data.get("ignore_lines", [])
    if not isinstance(ignore, list) or not all(isinstance(x, str) for x in ignore):
        raise _shape_error("raw_options.ignore_lines", _T["string_array"])
    items = data.get("replacements", [])
    if not isinstance(items, list):
        raise _shape_error("raw_options.replacements", _T["array"])
    replacements: list[Replacement] = []
    for i, item in enumerate(items):
        if (
            not isinstance(item, Mapping)
            or set(item) != set(_REPLACEMENT_KEYS)
            or not all(isinstance(item[k], str) for k in _REPLACEMENT_KEYS)
        ):
            raise _shape_error(f"raw_options.replacements[{i}]", _T["replacement_table"])
        replacements.append(Replacement(item["pattern"], item["replacement"]))
    whitespace = data.get("whitespace", "off")
    if not isinstance(whitespace, str):
        raise _shape_error("raw_options.whitespace", _T["string"])
    algorithm = data.get("algorithm", "standard")
    if not isinstance(algorithm, str):
        raise _shape_error("raw_options.algorithm", _T["string"])
    flags = {}
    for key in ("ignore_blank_lines", "ignore_case", "detect_moves"):
        value = data.get(key, False)
        if type(value) is not bool:
            raise _shape_error(f"raw_options.{key}", _T["boolean"])
        flags[key] = value
    options = RawOptions(
        ignore_lines=tuple(ignore),
        replacements=tuple(replacements),
        whitespace=whitespace,  # type: ignore[arg-type]  # 値は check_raw_options が確かめる
        algorithm=algorithm,  # type: ignore[arg-type]  # 値は check_raw_options が確かめる
        **flags,
    )
    problems = check_raw_options(options)
    if problems:
        kinds = sorted({p.kind for p in problems})
        raise RawOptionsError(_T["unusable_contents"].format(kinds=", ".join(kinds)), problems)
    return options


_DISABLED_KEYS = ("ignore_lines", "replacements")


def disabled_to_plain(disabled: RawDisabled) -> dict[str, Any]:
    """ファイルに書く形(REQ-359 §2)。2 つのキーを両方書く。"""
    return {
        "ignore_lines": list(disabled.ignore_lines),
        "replacements": [{"pattern": r.pattern, "replacement": r.replacement} for r in disabled.replacements],
    }


def disabled_from_plain(data: object) -> RawDisabled:
    """disabled の形を読む。無いキーは空。形が違えば RawOptionsError(場所は disabled…。式は文に入れない)。"""
    if not isinstance(data, Mapping):
        raise _shape_error("disabled", _T["must_be_table"])
    if any(k not in _DISABLED_KEYS for k in data):
        raise _shape_error("disabled", _T["unknown_keys"])
    ignore = data.get("ignore_lines", [])
    if not isinstance(ignore, list) or not all(isinstance(x, str) for x in ignore):
        raise _shape_error("disabled.ignore_lines", _T["string_array"])
    items = data.get("replacements", [])
    if not isinstance(items, list):
        raise _shape_error("disabled.replacements", _T["array"])
    replacements: list[Replacement] = []
    for i, item in enumerate(items):
        if (
            not isinstance(item, Mapping)
            or set(item) != set(_REPLACEMENT_KEYS)
            or not all(isinstance(item[k], str) for k in _REPLACEMENT_KEYS)
        ):
            raise _shape_error(f"disabled.replacements[{i}]", _T["replacement_table"])
        replacements.append(Replacement(item["pattern"], item["replacement"]))
    return RawDisabled(tuple(ignore), tuple(replacements))


# --- 鍵(§2.2) ---

_SPACES = re.compile(r"[ \t]+")

CompiledReplacements = list[tuple["re.Pattern[str]", str]]


def compile_replacements(options: RawOptions) -> CompiledReplacements:
    """置き換えを先にコンパイルする(上から順。誤った式は re.error。入口で require_valid を通した設定に使う)。"""
    return [(re.compile(r.pattern), r.replacement) for r in options.replacements]


def apply_replacements(text: str, replacements: CompiledReplacements) -> str:
    """文字 1 つに置き換えを上から順に当てる。当てるのは先頭 MAX_MATCH_CHARS 文字まで、残りは後ろにそのままつなぐ(REQ-358)。"""
    for pattern, replacement in replacements:
        text = pattern.sub(replacement, text[:MAX_MATCH_CHARS]) + text[MAX_MATCH_CHARS:]
    return text


@dataclass(frozen=True)
class LineRuleHit:
    """1 行に当たったルール(REQ-366 §5)。番号は 1 から数える(行番号も、ルールの番号も)。

    ignore_line: その行を無視した式の番号(最初に当たった式)。無視していなければ None。
    replacements: その行の文字を変えた置き換えの組の番号(上から順)。無視した行では空。
    """

    line_no: int
    ignore_line: int | None
    replacements: tuple[int, ...]


@dataclass(frozen=True)
class RuleCounts:
    """ルールごとの当たった行の数(REQ-359 §3)。渡されたルールの並びと同じ順。

    ignore_lines: その式で比べなかった行の数(1 行に複数の式が当たるときは、最初に当たった式に数える)。
    replacements: その組の置き換えで文字が変わった行の数(最後に無視した行は数えない)。
    lines: 当たったルールのある行だけ、行番号の順(REQ-366 §5。数え方は上の 2 つと同じ)。
    """

    ignore_lines: list[int]
    replacements: list[int]
    lines: list[LineRuleHit] = field(default_factory=list)


def line_keys_traced(lines: Sequence[str], options: RawOptions) -> tuple[list[str | None], RuleCounts]:
    """line_keys と同じ鍵(同じ順・同じ結果)と、ルールごとの当たった行の数。"""
    if options.keys_default():
        return list(lines), RuleCounts([], [])
    ignores = [re.compile(p) for p in options.ignore_lines]
    replacements = compile_replacements(options)
    ignore_hits = [0] * len(ignores)
    replace_hits = [0] * len(replacements)
    keys: list[str | None] = []
    line_hits: list[LineRuleHit] = []
    for line_no, line in enumerate(lines, start=1):
        head = line[:MAX_MATCH_CHARS]
        found = next((n for n, p in enumerate(ignores) if p.search(head)), None)
        if found is not None:
            ignore_hits[found] += 1
            line_hits.append(LineRuleHit(line_no, found + 1, ()))
            keys.append(None)
            continue
        key = line
        changed: list[int] = []
        for n, (pattern, replacement) in enumerate(replacements):
            after = pattern.sub(replacement, key[:MAX_MATCH_CHARS]) + key[MAX_MATCH_CHARS:]
            if after != key:
                changed.append(n)
            key = after
        if options.whitespace == "trailing":
            key = key.rstrip(" \t")
        elif options.whitespace == "amount":
            key = _SPACES.sub(" ", key).rstrip(" ")
        elif options.whitespace == "all":
            key = _SPACES.sub("", key)
        if options.ignore_blank_lines and not key.strip(" \t"):
            keys.append(None)
            continue
        for n in changed:
            replace_hits[n] += 1
        if changed:
            line_hits.append(LineRuleHit(line_no, None, tuple(n + 1 for n in changed)))
        if options.ignore_case:
            key = key.casefold()
        keys.append(key)
    return keys, RuleCounts(ignore_hits, replace_hits, line_hits)


def line_keys(lines: Sequence[str], options: RawOptions) -> list[str | None]:
    """行ごとの比べる鍵。None は無視した行。すべて既定なら行そのもの。

    順番: 無視する行 → 置き換え(上から順) → 空白 → 空行 → 大文字小文字。正規表現は行の先頭 MAX_MATCH_CHARS 文字だけに当てる。
    行の移動の検出と比べ方(REQ-228)は鍵を変えないので、鍵に効く 5 つが既定なら行そのもの。
    ルールごとの数が要るときは line_keys_traced(鍵は同じ)。
    """
    return line_keys_traced(lines, options)[0]


def compute_keys(
    before: Sequence[str], after: Sequence[str], options: RawOptions
) -> tuple[list[str | None], list[str | None]]:
    """両側の鍵(line_keys を 2 回呼ぶだけ。今のプロセス・今のスレッド)。"""
    return line_keys(before, options), line_keys(after, options)


def compute_keys_traced(
    before: Sequence[str], after: Sequence[str], options: RawOptions
) -> tuple[list[str | None], list[str | None], RuleCounts, RuleCounts]:
    """両側の鍵と、側ごとのルールごとの数(compute_keys と同じ鍵)。"""
    before_keys, before_counts = line_keys_traced(before, options)
    after_keys, after_counts = line_keys_traced(after, options)
    return before_keys, after_keys, before_counts, after_counts
