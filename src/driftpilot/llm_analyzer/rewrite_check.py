"""ルールで直した行が、直す前の行で伏せた秘密を見える形にするかの判定(ADR-0281 決定2 と追記。REQ-417・REQ-419)。

1 つの判定(rewrite_reveals_secret)を、AI に送る行(payload._judge_rewritten。REQ-417)と、構造化比較の前の本文に当てる
機種のルール(secret_line_guard → core.compare。REQ-419)の両方から使う。伏せる 2 ファイル(masking.py・mask_patterns.py)は変えない。
"""

import re
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from driftpilot.llm_analyzer.masking import LineJudgement, Masker

_SECRET_MARK = re.compile(r"<secret:\d+>")


def masked_values(original: str, masked: str) -> list[str] | None:
    """伏せた後の文(masked)の `<secret:N>` の所に当たる、元の行(original)の値の並び。空の値は除く。

    masked の `<secret:N>` を取り出す組 `(.+?)` に、ほかの字はそのまま(re.escape)、空白の並びは `\\s+` にした式を、
    元の行の全体(前後の空白を除く)に fullmatch させる。当たらなければ None(伏せ方が文の形を変え、値を確かめられない)。
    語の一部だけを伏せる形(`key=<値>`・引用符の中・URL の中)でも、伏せた値そのものを取り出す(ADR-0281 決定2。REQ-417)。
    """
    parts: list[str] = []
    for index, piece in enumerate(_SECRET_MARK.split(masked.strip())):
        if index:
            parts.append("(.+?)")
        parts += [r"\s+" if chunk.isspace() else re.escape(chunk) for chunk in re.split(r"(\s+)", piece) if chunk]
    found = re.fullmatch("".join(parts), original.strip(), re.DOTALL)
    if found is None:
        return None
    return [value for value in found.groups() if value]


def rewrite_reveals_secret(original: str, first: LineJudgement, line: str, judged: LineJudgement) -> bool:
    """直す前の行(original。その判定 first)をルールで直した行(line。その判定 judged)が、伏せた秘密を見える形にするか。

    - 直す前が「そのまま送る」(plain・pass): 見えるとしない
    - 直す前が「送らない」: 直した後が「送らない」でなければ見える
    - 直す前が「伏せて送る」: 伏せた値(masked_values)を取り出せなければ見える。取り出せたら、直した後が
      「そのまま送る」なら見える。「伏せて送る」なら、伏せた値が直した後の送る文に文字として 1 つでも残れば見える。
      「送らない」なら、伏せた値が直した後の行そのものに残れば見える(AI には送らなくても、構造化比較の読み方が値を読むため)
    """
    if first.decision in ("plain", "pass"):
        return False
    if first.decision == "unsent":
        return judged.decision != "unsent"
    hidden = None if first.text is None else masked_values(original, first.text)
    if hidden is None:
        return True
    if judged.decision == "unsent" or judged.text is None:
        return any(value in line for value in hidden)
    if judged.decision != "mask":
        return True
    return any(value in judged.text for value in hidden)


Guard = Callable[[int, str, str], bool]


def secret_line_guard(text: str) -> Guard:
    """構造化比較の前の本文(text)に当てる、同梱でないルールの直しを許すかの判定(REQ-419)。

    返す関数は (行番号 1 始まり, 直す前の行, 直した後の行) を受け、直してよければ真。直す前の行を、text の字下げから求めた
    祖先(ancestors_by_indent)と一緒に同梱の秘密語の Masker で判定し、rewrite_reveals_secret が真なら偽を返す(その行に当てない)。
    利用者の秘密語は使わない(比較の結果を設定の秘密語で変えない)。判定器と祖先は、最初に呼ばれたときに 1 回だけ作る。
    """
    return _SecretLineGuard(text)


class _SecretLineGuard:
    def __init__(self, text: str) -> None:
        self._text = text
        self._masker: Masker | None = None
        self._ancestors: Sequence[tuple[str, ...]] = ()

    def __call__(self, line_no: int, before: str, after: str) -> bool:
        from driftpilot.llm_analyzer.masking import Masker, ancestors_by_indent
        if self._masker is None:  # ルールが当たらなければ作らない(REQ-419 §2.7)
            self._masker = Masker()
            self._ancestors = ancestors_by_indent(self._text.splitlines(), self._masker)
        found = self._ancestors
        ancestors = found[line_no - 1] if 0 < line_no <= len(found) else ()
        first = self._masker.judge_alone(before, ancestors)
        if first.decision in ("plain", "pass"):
            return True
        return not rewrite_reveals_secret(before, first, after, self._masker.judge_alone(after, ancestors))
