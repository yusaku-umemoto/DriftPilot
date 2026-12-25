"""AI の答えへの追加の質問の文(REQ-118 §2 / ADR-0081)。比較の画面(gui_web/compare_api.py)だけが使う。

- 送る文は、最初に送った全文(LlmAnalysis.payload。伏せた後の文)をそのまま先頭に置き、これまでのやり取りと今の質問を足した1つの文
  (プロバイダの会話の機能は使わない。ADR-0081 決定2)
- やり取りは (種類, 文) の並び。最初の答えから始まり、答えと質問が交互に並び、答えで終わる
- 質問の文は、送る前に今の Masker で1行ずつ確かめ、伏せる対象が見つかれば送らない(書き直しを求める。ADR-0081 決定4)。
  記号の番号がずれるので、置き換えて送ることはしない
- 見えない文字(ADR-0142)は、行に分ける前の質問の全文でも見て断る(改行として扱われる制御文字で行が分かれて消えるため)
- 追加の質問は MAX_TURNS 回まで。合わせた文が MAX_PROMPT_CHARS 文字を超えれば送らない。古いやり取りを黙って落とさない
- 断るときも例外も、質問とやり取りの中身を文に入れない(理由の種類だけ)
"""

import dataclasses
from collections.abc import Callable, Sequence
from typing import TYPE_CHECKING

from driftpilot import i18n

if TYPE_CHECKING:
    from driftpilot.diff_engine import CompareResult, RawCompareResult, ShowCompareResult
    from driftpilot.llm_analyzer.masking import Masker

from driftpilot.llm_analyzer.other_compare import OtherBlock, OtherCompares, build_others
from driftpilot.llm_analyzer.payload import (
    AfterText,
    WHOLE_NAME_OMITTED,
    DeviceCommand,
    LlmInputs,
    WholeSection,
    build_after_text,
    build_payload,
    pick_lines,
    whole_body,
)
from driftpilot.llm_analyzer.prompt import QUESTION_TARGET_NAMES, neutralize_separators
from driftpilot.llm_analyzer.question_shape import QuestionShape, narrow_for_question
from driftpilot.llm_analyzer.types import LlmAnalysis
from driftpilot.llm_constants import DEFAULT_MAX_FULL_TEXT_CHARS, DEFAULT_MAX_PROMPT_CHARS

# 追加の質問の回数・1つの質問の文字数・合わせた文の文字数の上限(どれも str の文字数)
MAX_TURNS = 20
MAX_QUESTION_CHARS = 4000
# 合わせた文の上限の既定の値(設定の max_prompt_chars で変わる。ADR-0259)。呼ぶ側が今の設定の値を渡す
MAX_PROMPT_CHARS = DEFAULT_MAX_PROMPT_CHARS
# やり取りの種類
ANSWER = "answer"
QUESTION = "question"
# 足した差分(REQ-434)。質問の直前に 1 つまで置く。文は印(見出しと終わりの行)も含む送った形
ADDED = "added"
# 断る理由の種類。空白だけ・長すぎる・伏せる形に当たる行・送らない行(秘密の語・形の一覧)・PEM の開始行
REFUSE_BLANK = "blank"
REFUSE_TOO_LONG = "too_long"
REFUSE_MASK = "mask"
REFUSE_UNSENT = "unsent"
REFUSE_PEM = "pem"

# 追加の質問の枠の文(REQ-259 / ADR-0190 決定3)。日本語の版(…_JA)と英語の版(…_EN)を持ち、言語で 1 つ選ぶ。
# 送る文の枠だけで、最初に送った全文・やり取り・質問の中身は言語で変えない
_HISTORY_HEADER_JA = "=== これまでのやり取り ==="
_HISTORY_HEADER_EN = "=== Conversation so far ==="
_QUESTION_HEADER_JA = "=== 追加の質問 ==="
_QUESTION_HEADER_EN = "=== Additional question ==="
_END_HEADER_JA = "=== ここまで ==="
_END_HEADER_EN = "=== End ==="
_CLOSING_JA = "上の差分とやり取りだけをもとに答えてください。分からないことは分からないと答えてください。"
_CLOSING_EN = "Answer based only on the differences and the conversation above. If you do not know something, say that you do not know."
# 変更後の全文も送るときの終わりの文(ADR-0158 決定6)。全文を送らないときは CLOSING のまま
_CLOSING_FULL_JA = "上の差分と全文とやり取りだけをもとに答えてください。分からないことは分からないと答えてください。"
_CLOSING_FULL_EN = (
    "Answer based only on the differences, the full text and the conversation above. If you do not know something, say that you do not know."
)
_LABEL_JA = {ANSWER: "回答", QUESTION: "質問"}
_LABEL_EN = {ANSWER: "Answer", QUESTION: "Question"}

HISTORY_HEADER = i18n.choose(_HISTORY_HEADER_JA, _HISTORY_HEADER_EN)
QUESTION_HEADER = i18n.choose(_QUESTION_HEADER_JA, _QUESTION_HEADER_EN)
END_HEADER = i18n.choose(_END_HEADER_JA, _END_HEADER_EN)
CLOSING = i18n.choose(_CLOSING_JA, _CLOSING_EN)
CLOSING_FULL = i18n.choose(_CLOSING_FULL_JA, _CLOSING_FULL_EN)
_LABEL = i18n.choose(_LABEL_JA, _LABEL_EN)
# 全文を作り直せなかった理由(rebuild_after_text)。番号がずれる・入力が無い / 全文が上限を超える
REBUILD_MISMATCH = "mismatch"
REBUILD_TOO_LONG = "too_long"


def question_count(turns: Sequence[tuple[str, str]]) -> int:
    """やり取りの中の追加の質問の回数。"""
    return sum(1 for kind, _text in turns if kind == QUESTION)


def _check_turns(turns: Sequence[tuple[str, str]]) -> None:
    """答えから始まり、答えと質問が交互に並び、答えで終わるか。違えば ValueError(文に中身を入れない)。

    足した差分(ADDED。REQ-434)は、質問の直前に 1 つまで置ける。足した差分が無いやり取りの決まりは今のまま。
    """
    if not turns:
        raise ValueError("やり取りの形が違います")
    expect = ANSWER
    added_before = False
    for turn in turns:
        if not isinstance(turn, tuple) or len(turn) != 2 or not isinstance(turn[1], str):
            raise ValueError("やり取りの形が違います")
        if turn[0] == ADDED:
            if expect != QUESTION or added_before:
                raise ValueError("やり取りの形が違います")
            added_before = True
            continue
        if turn[0] != expect:
            raise ValueError("やり取りの形が違います")
        expect = QUESTION if expect == ANSWER else ANSWER
        added_before = False
    if expect != QUESTION or added_before:  # 答えで終わる(足した差分で終わらない)
        raise ValueError("やり取りの形が違います")


def build_follow_up(
    payload: str,
    turns: Sequence[tuple[str, str]],
    question: str,
    *,
    full_text: bool = False,
    closing: str | None = None,
    added: str | None = None,
    pages_note: str | None = None,
) -> str:
    """送る文。payload(最初に送った全文)をそのまま先頭に置き、やり取りと今の質問を足す。

    added は今回足す差分の節(added_section の文。REQ-434)。やり取りの後ろ、「追加の質問」の前に置く。省けば(None)今の文のまま。
    pages_note は、今回渡す選んだページだけの PDF の対応の 1 行(REQ-438 / ADR-0288 決定4。続けての質問は、その時の差分と質問でページを選び直すため)。
    足した差分の後ろ、「追加の質問」の前に置く。省けば(None)今の文のまま。

    full_text が真(変更後の全文も送る。ADR-0158 決定6)のときだけ、終わりの文を CLOSING_FULL にする。偽なら今の文のまま。
    closing を渡したときは、終わりの文をその文にする(「ログを見る」の窓の質問。差分ではなくログへの質問なので終わりの文が違う。
    REQ-382)。省けば(None)今の文のまま(比較の窓が送る文は 1 字も変わらない)。
    やり取りの形が違うとき、追加の質問がすでに MAX_TURNS 回あるときは ValueError(古いやり取りを落として続けない)。
    """
    _check_turns(turns)
    if question_count(turns) >= MAX_TURNS:
        raise ValueError(f"追加の質問は {MAX_TURNS} 回までです")
    if closing is None:
        closing = CLOSING_FULL if full_text else CLOSING
    history = [text if kind == ADDED else f"{_LABEL[kind]}: {text}" for kind, text in turns]
    lines = [
        HISTORY_HEADER,
        *history,
        *([added] if added is not None else []),
        *([pages_note] if pages_note is not None else []),
        QUESTION_HEADER,
        question,
        END_HEADER,
        closing,
    ]
    separator = "\n" if payload.endswith("\n") else "\n\n"
    return payload + separator + "\n".join(lines) + "\n"


def rebuild_after_text(
    *,
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    inputs: LlmInputs | None,
    first: LlmAnalysis,
    extra_words: Sequence[str],
    max_full_text_chars: int = DEFAULT_MAX_FULL_TEXT_CHARS,
    mask_secrets: bool = True,
    shape: QuestionShape | None = None,
) -> AfterText | str:
    """追加の質問で送る変更後の全文(ADR-0158 決定7)。mask_secrets は最初の送信で秘密語を伏せたか(ADR-0270 決定2)。作れなければ理由(REBUILD_MISMATCH・REBUILD_TOO_LONG)。

    shape は最初の送信が表示中の差分への質問(REQ-312)だったときの差分の絞り方(REQ-432)。あれば、最初の送信と同じ関数
    (narrow_for_question)で差分を絞り、同じ送る差分の種類(prefer)で作り直す。None(定型の質問の後など)は絞らず今までと同じ。

    max_full_text_chars は全文の上限(設定の送る文の上限 − 余白。省けば既定。ADR-0259)。

    記号の対応表は残さないので、新しい Masker で最初の送信と同じ入力・同じ順に build_payload をやり直し、続けて全文を判定する
    (順番が同じなので、同じ値は最初の送信と同じ <secret:N> になる)。語は最初に送ったときの語と今の設定の語を合わせる。
    やり直した差分の本文が最初に送った文(first.payload)に無ければ、番号がずれているので送らない(REBUILD_MISMATCH)。
    送った差分の件数か、送らなかった差分の行数が最初の送信と違うとき(語を足して差分の行が減ったなど)も REBUILD_MISMATCH。
    入力が無い・最初の上限の件数が無い・送る差分が無い・全文ができないときも REBUILD_MISMATCH。全文が上限を超えれば REBUILD_TOO_LONG。
    """
    from driftpilot.llm_analyzer.masking import make_masker, normalize_words
    if inputs is None or first.max_diffs is None or not isinstance(first.payload, str):
        return REBUILD_MISMATCH
    words = normalize_words([*(first.secret_words or ()), *extra_words])
    structured, raw, show = narrow_for_question(structured, raw, show, shape)
    payload = build_payload(
        structured=structured,
        raw=raw,
        show=show,
        before_lines=inputs.before_lines,
        after_lines=inputs.after_lines,
        before_source=inputs.before_source,
        after_source=inputs.after_source,
        show_command=inputs.show_command,
        platform=inputs.platform,
        masker=make_masker(words, mask_secrets),
        max_diffs=first.max_diffs,
        include_after_text=True,
        prefer=shape.prefer if shape is not None else None,
    )
    if payload is None or payload.after_text is None or payload.body not in first.payload:
        return REBUILD_MISMATCH
    # 差分の行が減っただけだと、残った本文は最初の文の一部として見つかる。送った件数と送らなかった差分の行数も同じかを見る
    first_unsent = first.unsent.lines if first.unsent is not None else 0
    if payload.sent_diffs != first.sent_diffs or payload.unsent.lines != first_unsent:
        return REBUILD_MISMATCH
    if len(payload.after_text.body) > max_full_text_chars:
        return REBUILD_TOO_LONG
    return payload.after_text


def same_sent_body(
    *,
    structured: CompareResult | None,
    raw: RawCompareResult | None,
    show: ShowCompareResult | None,
    inputs: LlmInputs | None,
    first: LlmAnalysis,
) -> bool:
    """比較の窓で比べ直した結果の差分が、一括比較で送った文(first.payload)と同じか(ADR-0170 決定3)。

    rebuild_after_text と同じく、新しい Masker で最初の送信と同じ入力・同じ順に build_payload をやり直す(全文は作らない)。
    ★ 語は一括比較で送ったときの語(first.secret_words)だけ。今の設定の語は足さない(足すと伏せ方が変わり、送った文と比べられない)。
    次の全部が合うときだけ真: やり直した差分の本文が送った文の中にある・送った差分の件数・全部の差分の件数・
    送らなかった差分の行数・送る差分の種類(構造化・単純・show)・打ち切ったか。
    入力が無い・最初の上限の件数が無い・送った文が無い・送る差分が無いときと、例外のときは偽。どの文字もログに出さない。
    """
    from driftpilot.llm_analyzer.masking import Masker, normalize_words
    if inputs is None or type(first.max_diffs) is not int or first.max_diffs < 1 or not isinstance(first.payload, str):
        return False
    try:
        payload = build_payload(
            structured=structured,
            raw=raw,
            show=show,
            before_lines=inputs.before_lines,
            after_lines=inputs.after_lines,
            before_source=inputs.before_source,
            after_source=inputs.after_source,
            show_command=inputs.show_command,
            platform=inputs.platform,
            masker=Masker(secret_words=normalize_words(first.secret_words or ())),
            max_diffs=first.max_diffs,
            include_after_text=False,
        )
        if payload is None or payload.body not in first.payload:
            return False
        first_unsent = first.unsent.lines if first.unsent is not None else 0
        return (
            payload.sent_diffs == first.sent_diffs
            and payload.diff_total == first.diff_total
            and payload.unsent.lines == first_unsent
            and payload.source == first.source
            and payload.truncated == first.truncated
        )
    except Exception:  # noqa: BLE001 - 確かめられなければ使わない(中身を例外の文やログに出さない)
        return False


def same_sent_whole_body(
    *,
    sections: Sequence[WholeSection],
    unchanged: Sequence[str | DeviceCommand | None],
    first: LlmAnalysis,
) -> tuple[int, ...] | None:
    """比較の窓で比べ直したまとめての比較の全体の本文が、一括比較で送った全体の文(first.payload)と同じか(REQ-241 §5)。

    same_sent_body の考えを全部の組をまとめた本文に広げたもの。同じなら本文に入れた組の sections の位置(whole_body の sent)、
    違えば None。first が全体の解析(source が whole)でなければ None(1 組の答えは全体に付けない)。
    新しい Masker で、一括比較で送ったときと同じ入力・同じ順に whole_body をやり直す(同じ値は同じ <secret:N>)。
    ★ 語は一括比較で送ったときの語(first.secret_words)だけ。今の設定の語は足さない(足すと伏せ方が変わり、送った文と比べられない)。
    次の全部が合うときだけ位置を返す: やり直した本文が空でない・送った文の中にある・送った差分の件数・全部の差分の件数・
    送らなかった差分の行数・打ち切ったか。最初の上限の件数が無い・送った文が無いときと、例外のときは None。どの文字もログに出さない。
    """
    from driftpilot.llm_analyzer.masking import Masker, normalize_words
    if first.source != "whole" or type(first.max_diffs) is not int or first.max_diffs < 1:
        return None
    if not isinstance(first.payload, str):
        return None
    try:
        masker = Masker(secret_words=normalize_words(first.secret_words or ()))
        whole = whole_body(sections, masker, first.max_diffs, unchanged=unchanged)
        if not whole.sent or not whole.body or whole.body not in first.payload:
            return None
        first_unsent = first.unsent.lines if first.unsent is not None else 0
        same = (
            whole.sent_diffs == first.sent_diffs
            and whole.diff_total == first.diff_total
            and whole.unsent.lines == first_unsent
            and whole.truncated == first.truncated
        )
        return whole.sent if same else None
    except Exception:  # noqa: BLE001 - 確かめられなければ使わない(中身を例外の文やログに出さない)
        return None


def rebuild_whole_after_text(
    *,
    sections: Sequence[WholeSection],
    unchanged: Sequence[str | DeviceCommand | None],
    selected: int,
    first: LlmAnalysis,
    extra_words: Sequence[str],
    max_full_text_chars: int = DEFAULT_MAX_FULL_TEXT_CHARS,
    mask_secrets: bool = True,
) -> AfterText | str:
    """全部の組をまとめて送った答えへの追加の質問で送る、選んでいる組の変更後の全文(ADR-0152 決定10・ADR-0158 決定7)。

    selected は sections の中の選んでいる組の位置。記号の対応表は残さないので、新しい Masker で最初の送信(analyze_whole)と
    同じ入力・同じ順に whole_body をやり直し、続けて同じ Masker で選んでいる組の変更後の全文を判定する(同じ値は同じ <secret:N>)。
    やり直した本文が最初の送信の文に無い・送った件数か送らなかった差分の行数が違う・選んでいる組が本文に入っていないときは
    REBUILD_MISMATCH(番号がずれるので送らない)。全文が上限を超えれば REBUILD_TOO_LONG。
    """
    from driftpilot.llm_analyzer.masking import make_masker, normalize_words
    if first.max_diffs is None or not isinstance(first.payload, str) or not 0 <= selected < len(sections):
        return REBUILD_MISMATCH
    words = normalize_words([*(first.secret_words or ()), *extra_words])
    masker = make_masker(words, mask_secrets)  # 最初の送信と同じ伏せ方(ADR-0270 決定2)
    whole = whole_body(sections, masker, first.max_diffs, unchanged=unchanged)
    if not whole.sent or selected not in whole.sent or whole.body not in first.payload:
        return REBUILD_MISMATCH
    first_unsent = first.unsent.lines if first.unsent is not None else 0
    if whole.sent_diffs != first.sent_diffs or whole.unsent.lines != first_unsent:
        return REBUILD_MISMATCH
    section = sections[selected]
    after_text = build_after_text(
        before_lines=section.before_lines,
        after_lines=section.after_lines,
        before_source=section.before_source,
        after_source=section.after_source,
        show_command=(
            section.show_command
            if section.show is None or section.show.method != "structured"
            else None
        ),
        masker=masker,
    )
    if len(after_text.body) > max_full_text_chars:
        return REBUILD_TOO_LONG
    return after_text


# --- 会話に足す差分(REQ-434 / ADR-0285 決定6・7) ---

# 足した差分の節の見出し(日本語・英語。全文の節と同じ書き方の印。終わりの行は END_HEADER と同じ)
_ADDED_HEADER_JA = "=== 足した差分（{title}）==="
_ADDED_HEADER_EN = "=== Added differences ({title}) ==="
ADDED_HEADER = i18n.choose(_ADDED_HEADER_JA, _ADDED_HEADER_EN)
_ROW_BEFORE = i18n.choose("変更前 {no} 行目", "before line {no}")
_ROW_AFTER = i18n.choose("変更後 {no} 行目", "after line {no}")
_ROW_JOINER = i18n.choose("・", ", ")
_TITLE_JOINER = i18n.choose("・", ", ")

# 作り直した結果の理由(番号がずれた・作れない)は REBUILD_MISMATCH を使う。差分が送れる行を 1 つも持たないとき
REBUILD_NOTHING = "nothing"


@dataclasses.dataclass(frozen=True)
class AddedInput:
    """足す差分 1 件の入力(作り直しのたびに同じものを渡す。表示しない)。

    kind は質問の対象の種類(structured・show・raw・whole。ADR-0218 決定4)、category は構造化のカテゴリ、row は 1 行だけのとき
    の (変更前の行番号, 変更後の行番号)。1 組の差分は structured・raw・show・inputs と shape(送る差分の絞り方)、
    全コマンド比較結果(whole)は sections と unchanged。
    """

    kind: str
    category: str | None = dataclasses.field(default=None, repr=False)
    row: tuple[int | None, int | None] | None = dataclasses.field(default=None, repr=False)
    shape: QuestionShape | None = dataclasses.field(default=None, repr=False)
    structured: CompareResult | None = dataclasses.field(default=None, repr=False)
    raw: RawCompareResult | None = dataclasses.field(default=None, repr=False)
    show: ShowCompareResult | None = dataclasses.field(default=None, repr=False)
    inputs: LlmInputs | None = dataclasses.field(default=None, repr=False)
    sections: Sequence[WholeSection] = dataclasses.field(default=(), repr=False)
    unchanged: Sequence[str | DeviceCommand | None] = dataclasses.field(default=(), repr=False)


@dataclasses.dataclass(frozen=True)
class AddedDiff:
    """作った足した差分。title は題、body は送った形の差分の行、section は送る文に入れる節(印つき)、sent_diffs は送った件数。"""

    title: str
    body: str
    section: str
    sent_diffs: int
    # 100 ページを超える PDF のページを手元で選ぶための、同じ範囲の単純比較の差分の行(送る文には入れない。REQ-438)。比べない・repr に出さない
    pick_lines: tuple[str, ...] = dataclasses.field(default=(), compare=False, repr=False)


def added_section(title: str, body: str) -> str:
    """足した差分の節(見出し・差分の行・終わりの行)。差分の行のうち印や見出しに似た行は、全文の節と同じ決まりで頭に「> 」を付ける。"""
    return "\n".join([ADDED_HEADER.format(title=title), neutralize_separators(body), END_HEADER])


def added_title(kind: str, category: str | None, row: tuple[int | None, int | None] | None, masker: Masker) -> str:
    """足した差分の題(ADR-0218 決定4 の質問の対象の名前と同じ作り方)。カテゴリの名前は判定(masker.judge)を通し、送れなければ省略の文にする。

    コマンド名は入れない。1 行だけのときは「・変更前 N 行目・変更後 M 行目」を付ける。
    """
    if kind == "structured" and category is not None:
        judged = masker.judge(category, ())
        name = QUESTION_TARGET_NAMES["structured_category"].format(name=judged.text if judged.text is not None else WHOLE_NAME_OMITTED)
    else:
        name = QUESTION_TARGET_NAMES[kind]
    if row is None:
        return name
    parts = []
    if row[0] is not None:
        parts.append(_ROW_BEFORE.format(no=row[0]))
    if row[1] is not None:
        parts.append(_ROW_AFTER.format(no=row[1]))
    return name + _TITLE_JOINER + _ROW_JOINER.join(parts) if parts else name


def build_added(masker: Masker, added: AddedInput, max_diffs: int, *, with_pick: bool = False) -> AddedDiff | None:
    """足す差分を、masker の続きで作る(同じ値は今までの送信と同じ <secret:N>)。送れる差分が無ければ None。

    1 組は最初の送信と同じ関数(narrow_for_question → build_payload)、全コマンド比較結果は whole_body。上限は最初の送信の件数。
    題は差分の本文を作った後に判定する(作り直しも同じ順)。
    with_pick が真なら、ページを手元で選ぶ材料(同じ範囲の単純比較の差分の行。payload.pick_lines)も作る(足す差分を実際に送る側だけ)。
    """
    picks: tuple[str, ...] = ()
    if added.kind == "whole":
        whole = whole_body(added.sections, masker, max_diffs, unchanged=added.unchanged)
        if not whole.sent or not whole.body:
            return None
        body, sent_diffs = whole.body, whole.sent_diffs
        if with_pick:
            picks = tuple(
                line
                for number in whole.sent
                for line in pick_lines(
                    structured=added.sections[number].structured,
                    raw=added.sections[number].raw,
                    show=added.sections[number].show,
                    before_lines=added.sections[number].before_lines,
                    after_lines=added.sections[number].after_lines,
                    masker=masker,
                    max_diffs=max_diffs,
                    before_source=added.sections[number].before_source,
                    after_source=added.sections[number].after_source,
                    show_command=added.sections[number].show_command,
                )
            )
    else:
        inputs = added.inputs
        if inputs is None:
            return None
        structured, raw, show = narrow_for_question(added.structured, added.raw, added.show, added.shape)
        payload = build_payload(
            structured=structured,
            raw=raw,
            show=show,
            before_lines=inputs.before_lines,
            after_lines=inputs.after_lines,
            before_source=inputs.before_source,
            after_source=inputs.after_source,
            show_command=inputs.show_command,
            platform=inputs.platform,
            masker=masker,
            max_diffs=max_diffs,
            include_after_text=False,
            prefer=added.shape.prefer if added.shape is not None else None,
        )
        if payload is None or payload.sent_diffs == 0:
            return None
        body, sent_diffs = payload.body, payload.sent_diffs
        if with_pick:
            picks = pick_lines(
                structured=structured,
                raw=raw,
                show=show,
                before_lines=inputs.before_lines,
                after_lines=inputs.after_lines,
                masker=masker,
                max_diffs=max_diffs,
                before_source=inputs.before_source,
                after_source=inputs.after_source,
                show_command=inputs.show_command,
                prefer=added.shape.prefer if added.shape is not None else None,
            )
    title = added_title(added.kind, added.category, added.row, masker)
    return AddedDiff(title, body, added_section(title, body), sent_diffs, picks)


@dataclasses.dataclass(frozen=True)
class SingleFirst:
    """最初の送信が 1 組の差分(定型の質問・表示中の差分への質問)だったときの、作り直しの入力。shape は表示中の差分への質問の絞り方。"""

    structured: CompareResult | None
    raw: RawCompareResult | None
    show: ShowCompareResult | None
    inputs: LlmInputs | None
    shape: QuestionShape | None = None


@dataclasses.dataclass(frozen=True)
class WholeFirst:
    """最初の送信が全部の組をまとめた差分だったときの、作り直しの入力。"""

    sections: Sequence[WholeSection]
    unchanged: Sequence[str | DeviceCommand | None] = ()


@dataclasses.dataclass(frozen=True)
class Continuation:
    """最初の送信の後に Masker を続けて使った 1 つ(全文・足した差分・別の比較)。作った順に並べて持つ。

    kind は "full"(変更後の全文)か "added" か "others"(別の比較。REQ-449)、value は作ったときの値(AfterText か節の文)、
    make は同じ masker で同じ値を作り直す関数。
    """

    kind: str
    value: object = dataclasses.field(repr=False)
    make: Callable[[Masker], object] = dataclasses.field(repr=False)


def replay_masker(
    *,
    first: LlmAnalysis,
    extra_words: Sequence[str],
    mask_secrets: bool = True,
    single: SingleFirst | None = None,
    whole: WholeFirst | None = None,
    first_full_text: bool = False,
    continuations: Sequence[Continuation] = (),
    first_others: OtherCompares | None = None,
) -> Masker | None:
    """最初の送信を同じ入力・同じ順に作り直した Masker の続きで、足したものを全部作り直した後の Masker(ADR-0285 決定7)。

    最初の送信の本文が first.payload に無い・送った件数か送らなかった行数が違う・作り直した全文や足した差分が覚えている値と 1 字でも違う
    ときは None(番号がずれるので送らない)。語は最初に送った語と今の設定の語。どの文字もログに出さない。
    first_others は最初の送信で足した別の比較(REQ-449)。最初の送信と同じ順(自分の差分と全文の後ろ、質問の対象の名前の前)に作り直す。
    """
    from driftpilot.llm_analyzer.masking import make_masker, normalize_words
    if first.max_diffs is None or not isinstance(first.payload, str) or (single is None) == (whole is None):
        return None
    try:
        words = normalize_words([*(first.secret_words or ()), *extra_words])
        masker = make_masker(words, mask_secrets)
        first_unsent = first.unsent.lines if first.unsent is not None else 0
        if single is not None:
            inputs = single.inputs
            if inputs is None:
                return None
            structured, raw, show = narrow_for_question(single.structured, single.raw, single.show, single.shape)
            payload = build_payload(
                structured=structured,
                raw=raw,
                show=show,
                before_lines=inputs.before_lines,
                after_lines=inputs.after_lines,
                before_source=inputs.before_source,
                after_source=inputs.after_source,
                show_command=inputs.show_command,
                platform=inputs.platform,
                masker=masker,
                max_diffs=first.max_diffs,
                include_after_text=first_full_text,  # 最初の送信で全文を送ったなら、全文も同じ順に使う
                prefer=single.shape.prefer if single.shape is not None else None,
            )
            if payload is None or payload.body not in first.payload:
                return None
            if payload.sent_diffs != first.sent_diffs or payload.unsent.lines != first_unsent:
                return None
            if first_others is not None and build_others(masker, first_others).text not in first.payload:
                return None
            category = single.shape.category if single.shape is not None else None
            if category is not None:
                masker.judge(category, ())  # 最初の送信は、差分の後に質問の対象の名前(カテゴリ)を判定する
        else:
            assert whole is not None
            body = whole_body(whole.sections, masker, first.max_diffs, unchanged=whole.unchanged)
            if not body.sent or body.body not in first.payload:
                return None
            if body.sent_diffs != first.sent_diffs or body.unsent.lines != first_unsent:
                return None
            if first_others is not None and build_others(masker, first_others).text not in first.payload:
                return None
        for continuation in continuations:
            if continuation.make(masker) != continuation.value:
                return None
    except Exception:  # noqa: BLE001 - 作り直せないときは送らない(中身を例外の文やログに出さない)
        return None
    return masker


def rebuild_added_diff(
    *,
    first: LlmAnalysis,
    extra_words: Sequence[str],
    added: AddedInput,
    mask_secrets: bool = True,
    single: SingleFirst | None = None,
    whole: WholeFirst | None = None,
    first_full_text: bool = False,
    continuations: Sequence[Continuation] = (),
    first_others: OtherCompares | None = None,
) -> AddedDiff | str:
    """会話に足す差分を作る(ADR-0285 決定6・7)。最初の送信と、その後に足した全文・差分を同じ順に作り直した Masker の続きで判定する
    (同じ値は最初の送信と同じ <secret:N>)。作り直しが合わなければ REBUILD_MISMATCH、送れる差分が無ければ REBUILD_NOTHING。

    mask_secrets が偽(最初の送信で伏せなかった会話)のときは、足した差分も伏せない(ADR-0270 決定2)。
    """
    built = rebuild_additions(
        first=first,
        extra_words=extra_words,
        added=added,
        others=None,
        mask_secrets=mask_secrets,
        single=single,
        whole=whole,
        first_full_text=first_full_text,
        continuations=continuations,
        first_others=first_others,
    )
    if isinstance(built, str):
        return built
    assert built[0] is not None
    return built[0]


def rebuild_additions(
    *,
    first: LlmAnalysis,
    extra_words: Sequence[str],
    added: AddedInput | None,
    others: OtherCompares | None,
    mask_secrets: bool = True,
    single: SingleFirst | None = None,
    whole: WholeFirst | None = None,
    first_full_text: bool = False,
    continuations: Sequence[Continuation] = (),
    first_others: OtherCompares | None = None,
) -> tuple[AddedDiff | None, OtherBlock | None] | str:
    """続けての質問で会話に足す物(表示中の差分 added と、別の比較 others。REQ-449 §6)を、同じ順に作り直した Masker の続きで作る。

    順は表示中の差分 → 別の比較。失敗の返し方は rebuild_added_diff と同じ。
    """
    masker = replay_masker(
        first=first,
        extra_words=extra_words,
        mask_secrets=mask_secrets,
        single=single,
        whole=whole,
        first_full_text=first_full_text,
        continuations=continuations,
        first_others=first_others,
    )
    if masker is None or first.max_diffs is None:
        return REBUILD_MISMATCH
    try:
        diff = None if added is None else build_added(masker, added, first.max_diffs, with_pick=True)
        if added is not None and diff is None:
            return REBUILD_NOTHING
        block = None if others is None else build_others(masker, others)
    except Exception:  # noqa: BLE001
        return REBUILD_MISMATCH
    return diff, block


def prompt_too_long(text: str, max_chars: int = DEFAULT_MAX_PROMPT_CHARS) -> bool:
    """合わせた文が上限(設定の max_prompt_chars。省けば既定。ADR-0259)を超えるか(超えれば送らない)。"""
    return len(text) > max_chars


def check_typed_text(text: str, *, max_chars: int = MAX_QUESTION_CHARS) -> str | None:
    """利用者が書いた文(質問・続けての質問・直した指示・毎回付ける前提・一括比較の直したプロンプト)を確かめる。

    ADR-0287 決定1b: 空と長さの上限だけを見る。秘密語・秘密の行の形・PEM の開始行・割れた秘密の行・見えない文字では断らない
    (マスキングする・しないを問わない。利用者が自分で書いた文は、そのまま送る)。送ってよければ None、断るなら REFUSE_BLANK か REFUSE_TOO_LONG。
    """
    if not text.strip():
        return REFUSE_BLANK
    if len(text) > max_chars:
        return REFUSE_TOO_LONG
    return None


def check_question(question: str, secret_words: Sequence[str], *, max_chars: int = MAX_QUESTION_CHARS) -> str | None:
    """質問の文を確かめる。送ってよければ None、断るなら理由の種類(REFUSE_*。質問の中身は返さない)。

    ADR-0287 以後、利用者が書いた文の確かめは check_typed_text(空と長さだけ)。この関数を使うのは、ルールの AI・組の名前の案・
    音声入力の直しの 3 つだけ(決定1b の範囲の外)。

    1行ずつ、比較のときと同じ秘密の語の Masker で、祖先の行なしと、比較と同じく字下げから求めた祖先の行付き
    (ancestors_by_indent)の両方で判定し、どちらかで伏せる行(mask)か送らない行(unsent)になれば、最初に当たった行の種類で断る。
    PEM の開始行(`-----BEGIN `)は行の判定ではそのまま送る側になるため、別に断る(比較では PEM のかたまりを送らない。ADR-0019)。
    割れた秘密の行のかたまり(ADR-0137 決定2)に当たる行があれば、送らない行として断る。
    見えない文字(ADR-0142)は、行に分ける前の全文で見て、送らない行として断る(垂直タブや NEL などで行が分かれて消えるため)。
    max_chars は長さの上限(既定は追加の質問の MAX_QUESTION_CHARS。送信前の確認で直した指示は、送る文全体の上限で見る。REQ-266)。
    """
    from driftpilot.llm_analyzer.masking import Masker, PEM_BEGIN, ancestors_by_indent, has_unseen_char, wrapped_secret_groups
    if not question.strip():
        return REFUSE_BLANK
    if len(question) > max_chars:
        return REFUSE_TOO_LONG
    if has_unseen_char(question):
        return REFUSE_UNSENT
    masker = Masker(secret_words=secret_words)
    lines = question.splitlines()
    if any(PEM_BEGIN in line for line in lines):
        return REFUSE_PEM
    # 上の行で場所が決まる形(parameter-map type の下の token など)も当てるため、祖先の行を付けた判定もする。
    # 場所の条件が付いた pass に当たって緩くならないよう、祖先の行なしの判定と両方を見る
    for line, ancestors in zip(lines, ancestors_by_indent(lines, masker), strict=True):
        decisions = [masker.judge(line, ()).decision]
        if ancestors:
            decisions.append(masker.judge(line, ancestors).decision)
        if "mask" in decisions:
            return REFUSE_MASK
        if "unsent" in decisions:
            return REFUSE_UNSENT
    if wrapped_secret_groups(lines, masker.secret_words, masker.is_pass):
        return REFUSE_UNSENT
    return None
