"""送る文を、直せる部分と、直せない部分に区切る(REQ-266 / ADR-0193 決定4。REQ-431 / ADR-0284 決定3・4 で直せる種類を足した)。

比較の窓の送信前の確認は、送る文を「指示」「質問」「差分」「全文」「添付」の部分の並びとして見せる。指示・質問・差分・全文の部分は、
この1回の送信に限って直せる。文字の添付(伏せずに送る)と組の案のファイル名の欄は直せない。部分は元の並びのままで、つなぐと送る文と同じになる。

- PromptParts: 区切った部分の並び。compose は直せる部分(editables)をすべて置き換えてつなぐ(数が合わなければ ValueError)。
  checked_texts は、直した後に設定の秘密の語を確かめる部分(指示と質問。差分・全文は含めない。ADR-0284 決定3)
- InstructionEdit: 画面から core に渡す「直した部分」。確認に出した文(shown)・直せる部分すべての並び(parts)・画面の側で
  つないだ直した後の文(text)。core は組み立て直した文が shown と同じで、parts でつないだ文が text と同じときだけ送る

文の中身はどの誤りの文にも入れない。
"""

from collections.abc import Sequence
from dataclasses import dataclass

# 部分の種類。直せるのは instruction・question・diff・full
INSTRUCTION = "instruction"
QUESTION = "question"  # 利用者の質問の文だけ(質問の節の見出し・対象の行・終わりの行は含めない。REQ-431 / ADR-0284 決定4)
DIFF = "diff"
FULL = "full"
FILE_NAMES = "file_names"  # 組の案を聞く文のファイル名の欄(REQ-313)
ATTACHMENT = "attachment"  # 文字の添付の節 1 つ(伏せずに送る。ADR-0276 決定4・追記 2026-12-12。REQ-411・423。REQ-431 から添付ごと)
OTHER = "other"  # ほかのタブの比較を足した節(読むだけ。REQ-449 / ADR-0294 決定7)
EDITABLE_KINDS = (INSTRUCTION, QUESTION, DIFF, FULL)
READ_ONLY_KINDS = (FILE_NAMES, ATTACHMENT, OTHER)
# 位置で区切る範囲の種類(範囲の外は指示の部分になる)
SPAN_KINDS = (QUESTION, DIFF, FULL, ATTACHMENT, OTHER)
# 空と長さの確かめ(check_typed_text。ADR-0287)に通す直せる部分の種類。差分・全文は通さない(打ったまま送る。ADR-0284 決定3)
CHECKED_KINDS = (INSTRUCTION, QUESTION)
_KINDS = (*EDITABLE_KINDS, *READ_ONLY_KINDS)


@dataclass(frozen=True)
class PromptParts:
    """送る文を元の並びのまま区切った部分の並び。pieces は (種類, 文)。つなぐと送る文と同じになる。"""

    pieces: tuple[tuple[str, str], ...]

    def __post_init__(self) -> None:
        for piece in self.pieces:
            if not isinstance(piece, tuple) or len(piece) != 2 or piece[0] not in _KINDS or not isinstance(piece[1], str):
                raise ValueError("prompt parts have a wrong shape")

    @property
    def text(self) -> str:
        """部分をつないだ文(送る文と同じ)。"""
        return "".join(text for _kind, text in self.pieces)

    @property
    def instructions(self) -> tuple[str, ...]:
        """指示の部分の文の並び(元の並びのまま)。"""
        return tuple(text for kind, text in self.pieces if kind == INSTRUCTION)

    @property
    def editables(self) -> tuple[str, ...]:
        """直せる部分(指示・質問・差分・全文)の文の並び(元の並びのまま)。"""
        return tuple(text for kind, text in self.pieces if kind in EDITABLE_KINDS)

    def _check_edits(self, edits: Sequence[str]) -> None:
        if isinstance(edits, str) or len(edits) != len(self.editables):
            raise ValueError("editable part count does not match")
        if any(not isinstance(item, str) for item in edits):
            raise ValueError("editable part must be a string")

    def compose(self, edits: Sequence[str]) -> str:
        """直せる部分をすべて edits に置き換えてつないだ文。数が合わない・文字列でないときは ValueError。

        一括比較の組の案を聞く文は直せる部分が指示だけなので、今までと同じ結果になる。
        """
        self._check_edits(edits)
        replacements = iter(edits)
        return "".join(next(replacements) if kind in EDITABLE_KINDS else text for kind, text in self.pieces)

    def checked_texts(self, edits: Sequence[str]) -> tuple[str, ...]:
        """直した後の文(edits。直せる部分の並び)のうち、秘密の語を確かめる部分(指示と質問。元の順)。差分・全文は入れない。

        数が合わない・文字列でないときは ValueError(compose と同じ)。
        """
        self._check_edits(edits)
        kinds = [kind for kind, _text in self.pieces if kind in EDITABLE_KINDS]
        return tuple(text for kind, text in zip(kinds, edits, strict=True) if kind in CHECKED_KINDS)

    @classmethod
    def from_spans(cls, text: str, spans: Sequence[tuple[int, int, str]]) -> "PromptParts":
        """text を、範囲 spans((始まり, 終わり, 種類 QUESTION・DIFF・FULL・ATTACHMENT・OTHER)。位置の順で重ならない)で区切る。

        範囲の外は指示の部分(空なら作らない)。差分・全文・添付の範囲どうしの間に挟まる文が空白と改行だけ(差分と全文の間の区切りの空行)のときは、
        後ろの範囲の中に入れる(後ろの範囲を前へ広げる)。質問の範囲の前は広げない。文があるとき(利用者のひな形で差分の後ろに書いた指示)は
        指示の部分にする。どの範囲も無ければ全体が1つの指示の部分。
        """
        pieces: list[tuple[str, str]] = []
        position = 0
        for start, end, kind in spans:
            if kind not in SPAN_KINDS or not 0 <= start <= end <= len(text) or start < position:
                raise ValueError("prompt span is wrong")
            if start > position:
                gap = text[position:start]
                if pieces and pieces[-1][0] != INSTRUCTION and kind != QUESTION and not gap.strip():
                    start = position  # 範囲の間が空白と改行だけ(区切り)なら、後ろの範囲に入れる
                else:
                    pieces.append((INSTRUCTION, gap))  # 文があれば指示の部分(直せる)
            if end > start:
                pieces.append((kind, text[start:end]))
            position = max(position, end)
        if position < len(text):
            pieces.append((INSTRUCTION, text[position:]))
        return cls(tuple(pieces))


@dataclass(frozen=True)
class InstructionEdit:
    """直した部分(この1回の送信だけ)。shown は確認に出した文、parts は直せる部分(指示・質問・差分・全文)すべての並び、text は画面の側でつないだ直した後の文。"""

    shown: str
    parts: tuple[str, ...]
    text: str

    def __post_init__(self) -> None:
        if (
            not isinstance(self.shown, str)
            or not isinstance(self.text, str)
            or not isinstance(self.parts, tuple)
            or any(not isinstance(item, str) for item in self.parts)
        ):
            # 文に中身を入れない
            raise ValueError("instruction edit has a wrong shape")
