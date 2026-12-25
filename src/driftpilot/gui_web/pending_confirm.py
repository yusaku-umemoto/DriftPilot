"""比較の窓の「待っている送信前の確認」を持つ部品(REQ-415 / ADR-0280)。

compare_api.py の CompareApi から、値と処理を出したもの。利用者に見える動き・返す JSON の形・知らせの中身と順番・
番号の進み方・ロックの順番は変えない。

- PendingConfirm が持つ値は 13 個だけ。最初の解析の確認(番号・計画・入力・要求・解析・送り先・全体の上限)と、その組の値
  (確認を出したときの設定の値・最初の依頼の文・質問の持ち物・送る文を作った結果・確認を作ったときに持っていた結果・注記・送る文の部分・
  送る添付と送らない添付の分け方)、送る文の部分の受け取り口、追加の質問で全文を送る前の確認とその設定の値、
  その確認で見せた添付(渡すファイル・送らない添付・確認で見せた SHA-256 の並び。REQ-412 / ADR-0276 決定5)
- 添付(REQ-412): 確認と組で持つ「送る添付・送らない添付」の分け方(AttachmentPlan)と、追加の質問の確認で見せたファイルの SHA-256 の並びは
  この部品が持つ(承認の照合に使う。添付の一覧そのものは attachment_list.AttachmentList が持つ)。名前・SHA-256 は repr に出さない
- 窓・ロック・門は持たない。操作は、どれも窓のロックの中で呼ばれる前提で、この部品はロックを取らない
- 番号は作らない。確認の番号は窓が _next_serial() で取って渡す(番号は確認と知らせで 1 つを共有しているため。ADR-0280 決定1)
- 送ってよいかの判断(承認のときの確かめ・設定の読み直し・作り直し)はしない。待っていた確認を 1 回だけ渡し、渡したら消す(決定2)
- 送る文・質問の文・指示の文は、ログ・例外の文・repr に出さない
- compare_api・session・webview は読まない。文は messages から読む
"""

import dataclasses
from collections.abc import Callable, Sequence
from typing import Any

from driftpilot.gui_web.attachment_list import item_view, pages_texts, reason_text
from driftpilot.llm_analyzer import PromptParts
from driftpilot.llm_analyzer.attachments import Attachment, AttachmentPlan, Refusal
from driftpilot.llm_analyzer.prompt import LOOK_RULES
from driftpilot.llm_analyzer.other_compare import OtherBlock
from driftpilot.llm_analyzer.prompt_parts import ATTACHMENT, DIFF, EDITABLE_KINDS, FULL, INSTRUCTION, OTHER, QUESTION
from driftpilot.llm_analyzer.types import LlmAnalysis
from driftpilot.llm_settings import LlmSettings
from driftpilot.messages import (
    LIMITS_SCREEN_HINT,
    LLM_PREVIEW_ATTACH_BAND,
    LLM_PREVIEW_ATTACH_NOT_SENT,
    LLM_PREVIEW_ATTACH_SENT,
    LLM_PREVIEW_ATTACHMENT,
    LLM_PREVIEW_CARD_AFTER,
    LLM_PREVIEW_CARD_BEFORE,
    LLM_PREVIEW_COPY,
    LLM_PREVIEW_COPY_DONE,
    LLM_PREVIEW_DONT_SEND,
    LLM_PREVIEW_EDIT_AS_TEXT,
    LLM_PREVIEW_EDITED_MARK,
    LLM_PREVIEW_FULL,
    LLM_PREVIEW_INSTRUCTIONS_FOLD,
    LLM_PREVIEW_MASKED_MARK,
    LLM_PREVIEW_OTHER,
    LLM_PREVIEW_OTHERS_SAVED,
    LLM_PREVIEW_OTHERS_TITLE,
    LLM_PREVIEW_PAYLOAD,
    LLM_PREVIEW_QUESTION,
    LLM_PREVIEW_RESET,
    LLM_PREVIEW_SEND,
    LLM_PREVIEW_SEND_BAND,
    LLM_PREVIEW_SEND_BAND_TITLE,
    LLM_PREVIEW_SHOW_CONTEXT,
    LLM_PREVIEW_TITLE,
    LLM_PREVIEW_UNMASKED,
    LLM_PREVIEW_VIEW_AS_CARDS,
    llm_full_text_preview,
    llm_preview_attach_count,
    llm_preview_other_omitted,
    llm_preview_other_row,
    llm_preview_other_unsent,
    llm_preview_diff_title,
    llm_preview_summary_line,
)
from driftpilot.screen_model.model import PreviewView, SendBasis, preview_view, send_basis

_PART_TITLES = {
    INSTRUCTION: LLM_PREVIEW_INSTRUCTIONS_FOLD,  # 指示の部分は全部、たたんだ 1 つの枠「AI への指示」に並べる(画面がまとめる)
    QUESTION: LLM_PREVIEW_QUESTION,
    FULL: LLM_PREVIEW_FULL,
    OTHER: LLM_PREVIEW_OTHER,
    ATTACHMENT: LLM_PREVIEW_ATTACHMENT,
}


def parts_view(parts: PromptParts, sent_diffs: int = 0) -> list[dict[str, Any]]:
    """確認の窓に渡す、送る文の部分(元の並び)。直せるのは指示・質問・差分・全文の部分(REQ-431 / ADR-0284 決定3)。

    title は欄の題(「（直せます）」などは付けない)。差分の題は「差分 N 件」(N は送る差分の数 sent_diffs)。
    文字の添付(1 つの添付が 1 つの部分)は読むだけ。
    """
    views = []
    for kind, text in parts.pieces:
        title = llm_preview_diff_title(sent_diffs) if kind == DIFF else _PART_TITLES[kind]
        views.append({"kind": kind, "title": title, "text": text, "editable": kind in EDITABLE_KINDS})
    return views


def attachments_view(
    sent: Sequence[Attachment], refused: Sequence[Refusal], text_parts: Sequence[tuple[int, int]] = ()
) -> dict[str, Any] | None:
    """確認の窓に出す添付(REQ-412 / ADR-0276 決定5。REQ-431 で枠の題と中身の位置を足した)。添付が 1 つも無ければ None。

    band は添付があるとき(文字の添付だけのときも)の目立つ帯の文。title は枠の題「添付ファイル N 件」(N は送る添付の数)、
    sent は送る添付(名前・大きさ・種類)、not_sent は送らない添付(名前と理由の文)。名前は textContent だけで描く(画面は HTML として解かない)。
    text_parts は (sent の位置, parts の番号) の並び。文字の添付の行に、その中身の部分の位置(part)を入れる。
    """
    if not sent and not refused:
        return None
    where = dict(text_parts)
    rows = []
    for index, item in enumerate(sent):
        row = item_view(item)
        if index in where:
            row["part"] = where[index]
        shown_pages = pages_texts(item)
        if shown_pages is not None:
            # 選んだページだけの PDF(REQ-438 §6.2): 「元の 821・822 ページを送ります（自動）」と、上限で落としたときの文
            row["pages"], row["pages_note"] = shown_pages
        rows.append(row)
    return {
        "band": LLM_PREVIEW_ATTACH_BAND,
        "title": llm_preview_attach_count(len(sent)),
        "sent_title": LLM_PREVIEW_ATTACH_SENT,
        "sent": rows,
        "not_sent_title": LLM_PREVIEW_ATTACH_NOT_SENT,
        "not_sent": [{"name": item.name, "reason": reason_text(item.reason)} for item in refused],
    }


def attachment_text_parts(
    parts: PromptParts | None, files: int, texts: int, picked: Sequence[int] = ()
) -> list[tuple[int, int]]:
    """送る添付((ファイルのまま渡す物 files 個, 文字の添付 texts 個)の順)の、行から中身の部分の番号への対応。

    ATTACHMENT の部分は、選んだページだけの PDF の 1 行の節(picked = files の中の位置の並び。REQ-438)→ 文字の添付、の順に並ぶ。
    数が合わないとき・部分が無いときは対応を作らない(中身の欄を出さない)。
    """
    if parts is None:
        return []
    indexes = [index for index, (kind, _text) in enumerate(parts.pieces) if kind == ATTACHMENT]
    if len(indexes) != len(picked) + texts:
        return []
    pairs = [(position, indexes[number]) for number, position in enumerate(picked)]
    pairs += [(files + position, index) for position, index in enumerate(indexes[len(picked) :])]
    return pairs


def preview_dict(
    number: int,
    shown: PreviewView,
    payload: str,
    full_text: str | None,
    parts: PromptParts | None = None,
    unmasked: str | None = None,
    attachments: dict[str, Any] | None = None,
    sent_diffs: int = 0,
) -> dict[str, Any]:
    """送信前の確認の状態。payload は確認に出す送る文の全部、full_text は全文を送るときの帯の文(送らないなら None)。

    parts は送る文を元の並びのまま区切った部分(REQ-266)。あれば、各部分を種類(instruction・question・diff・full・attachment)・
    見出し・文・直せるかで渡す。無ければ null で、画面は今の読むだけの1つの欄(payload)を出す。
    attachments は添付の帯と送る・送らない添付の一覧(attachments_view。添付が無ければ null)。
    sent_diffs は送る差分の数(差分の枠の題「差分 N 件」)。
    """
    sent_count = 0 if attachments is None else len(attachments["sent"])
    return {
        "id": number,
        "title": LLM_PREVIEW_TITLE,
        "full_text": full_text,
        # 秘密語を伏せずに送るときの帯(ADR-0270 決定2。伏せるなら null)
        "unmasked": unmasked,
        # 添付の帯(添付が 1 つでもあれば)と、送る添付・送らない添付(REQ-412。添付が無ければ null)
        "attachments": attachments,
        # 伏せる設定か(差分の枠の「マスキング後」の印を出すか。ADR-0284 決定2)
        "masked": unmasked is None,
        # マスキングなしで添付もあるときだけ、2 つの帯を 1 本にまとめた題と文(ADR-0284 決定5)。ほかは null で、画面は片方ずつの帯を出す
        "send_band": (
            {"title": LLM_PREVIEW_SEND_BAND_TITLE, "text": LLM_PREVIEW_SEND_BAND}
            if unmasked is not None and attachments is not None
            else None
        ),
        # 題の下の 1 行「AI に送信する内容：…・添付ファイル N 件」(ADR-0284 決定1)
        "summary_line": llm_preview_summary_line(shown.summary, sent_count),
        # 「送信するプロンプトを全てコピー」(ADR-0270 決定3)。画面は今の欄の文(直した部分を含む)をつなぎ、後ろに copy_tail を足してコピーする。
        # copy_tail は送る直前に足す答えの書き方の決まり(LOOK_RULES。ADR-0150)と、その前の空行
        "copy": LLM_PREVIEW_COPY,
        "copy_done": LLM_PREVIEW_COPY_DONE,
        "copy_tail": "\n\n" + LOOK_RULES,
        "summary": shown.summary,
        # 打ち切りの知らせの後ろに、上限を変えられる場所を添える(ADR-0167 決定6。preview_view は wx と共通なので変えない)
        "notes": [
            *shown.truncated,
            *([LIMITS_SCREEN_HINT] if shown.truncated else []),
            *([shown.unsent] if shown.unsent is not None else []),
        ],
        "payload_title": LLM_PREVIEW_PAYLOAD,
        "payload": payload,
        "parts": None if parts is None else parts_view(parts, sent_diffs),
        "reset": LLM_PREVIEW_RESET,
        # 画面が使う欄・操作の言葉(JavaScript には文を持たせない)
        "labels": {
            "question": LLM_PREVIEW_QUESTION,
            "instructions": LLM_PREVIEW_INSTRUCTIONS_FOLD,
            "edit_text": LLM_PREVIEW_EDIT_AS_TEXT,
            "view_cards": LLM_PREVIEW_VIEW_AS_CARDS,
            "edited": LLM_PREVIEW_EDITED_MARK,
            "masked": LLM_PREVIEW_MASKED_MARK,
            "show_context": LLM_PREVIEW_SHOW_CONTEXT,
            "before": LLM_PREVIEW_CARD_BEFORE,
            "after": LLM_PREVIEW_CARD_AFTER,
        },
        "unsent_shapes": shown.unsent_shapes,
        "send": LLM_PREVIEW_SEND,
        "dont_send": LLM_PREVIEW_DONT_SEND,
    }


def others_view(block: OtherBlock) -> dict[str, Any]:
    """確認の窓に出す、足すタブの一覧と添え書き(REQ-449 §5)。名前は送る形。"""
    return {
        "title": LLM_PREVIEW_OTHERS_TITLE,
        "rows": [llm_preview_other_row(row.name, row.diffs, row.full) for row in block.rows],
        "note": LLM_PREVIEW_OTHERS_SAVED,
    }


def _add_others(preview: dict[str, Any], held: tuple[int, OtherBlock] | None, number: int) -> None:
    """確認の番号と組の足すタブがあれば、一覧と、省いた差分・送れない行の注記を足す(ADR-0294 の 2026-12-25 の追記)。

    注記は自分のタブの注記の後ろに、タブの名前を付けて出す。省いた差分があれば、上限を変えられる場所も 1 回だけ添える。
    """
    if held is None or held[0] != number:
        return
    rows = held[1].rows
    preview["others"] = others_view(held[1])
    notes = list(preview["notes"])
    notes += [llm_preview_other_omitted(row.name, row.omitted) for row in rows if row.omitted]
    if any(row.omitted for row in rows) and LIMITS_SCREEN_HINT not in notes:
        notes.append(LIMITS_SCREEN_HINT)
    notes += [
        llm_preview_other_unsent(row.name, row.unsent, row.context, row.full_unsent)
        for row in rows
        if row.unsent or row.context or row.full_unsent
    ]
    preview["notes"] = notes


class PartsSink:
    """送らない1回目の要求の on_prompt_parts(REQ-266)。組み立てた送る文の部分を受け取って持つだけ(ワーカーのスレッドから呼ばれる)。"""

    def __init__(self) -> None:
        self.parts: PromptParts | None = None
        # 同じ要求の on_attachments が受け取った、送る添付・送らない添付の分け方(選んだページだけの PDF を含む。REQ-438)
        self.attachments: AttachmentPlan | None = None
        # 同じ要求の on_others が受け取った、ほかのタブの比較の節と集計(REQ-449)
        self.others: OtherBlock | None = None

    def on_others(self, block: OtherBlock) -> None:
        self.others = block

    def __call__(self, parts: PromptParts) -> None:
        self.parts = parts

    def on_attachments(self, plan: AttachmentPlan) -> None:
        self.attachments = plan

    def __repr__(self) -> str:
        return f"PartsSink(parts={self.parts is not None}, attachments={self.attachments is not None})"


@dataclasses.dataclass(frozen=True, repr=False)
class AnalysisConfirm:
    """渡した最初の解析の確認(take_analysis が返す)。組の値は、確認の番号と組で持っていたものだけ(違う番号の値は None)。

    result は送る文を作った結果、base は確認を作ったときに持っていた結果(渡されずに持たせた確認では None)。
    settings_basis は確認を出したときの設定の値(REQ-371。設定が無ければ None)。parts は送る文の部分(REQ-266)。
    notes・workdir は確認と組の注記と作業フォルダの設定の接続先(ADR-0035 の追記。渡されずに持たせた確認では notes が None)。
    """

    number: int
    plan: Any
    inp: Any
    request: Any
    llm: Any
    destination: tuple[str, str]
    total: int
    settings_basis: SendBasis | None
    first_request: str | None
    ask: Any
    result: Any
    base: Any
    parts: PromptParts | None
    notes: list[str] | None
    workdir: tuple[str, str] | None
    # 確認で見せた、送る添付・送らない添付の分け方(REQ-412。添付が無い・渡されなかった確認では None)
    attachments: AttachmentPlan | None = None
    # 確認で見せた、足すほかのタブの節と集計(REQ-449。足さない確認では None)
    others: OtherBlock | None = None

    def __repr__(self) -> str:
        return f"AnalysisConfirm(number={self.number})"


@dataclasses.dataclass(frozen=True, repr=False)
class FollowUpConfirm:
    """渡した追加の質問の全文の確認(take_follow_up が返す。ADR-0158 決定6)。settings_basis は番号が合うときだけ。"""

    number: int
    prompt: str
    question: str
    client: Any
    last: Any
    pair: int
    epoch: int
    words: tuple[str, ...]
    settings_basis: SendBasis | None
    # 確認で見せた添付(REQ-412): 渡すファイル・送らない添付・見せたファイルの SHA-256 の並び・全文を送る確認か(偽なら添付だけが理由)
    files: tuple[Attachment, ...] = ()
    refused: tuple[Refusal, ...] = ()
    shown: tuple[str, ...] = ()
    full_text: bool = True
    target: str | None = None  # 渡すファイルを選んだときの送り先の形(承認のときに同じ送り先で選び直す)
    # 会話に足す差分の持ち物(REQ-434。足さない続けての質問は None。中身は compare_api の _AddedPending で、ここでは見ない)
    added: Any = None

    def __repr__(self) -> str:
        return f"FollowUpConfirm(number={self.number})"


class PendingConfirm:
    """待っている 2 つの送信前の確認(最初の解析・追加の質問の全文)と、送る文の部分の受け取り口。"""

    def __init__(self) -> None:
        # 待っている最初の解析の確認: (番号, 計画, 比較した入力, 要求, 1回目の LLM の結果, 送り先のプロファイル, 全体の上限)。
        # 全体の上限はまとめての比較の承認した2回目に使う(1組の比較では使わない)
        self._preview: tuple[int, Any, Any, Any, Any, tuple[str, str], int] | None = None
        # 確認を出したときの設定の値(REQ-371)。確認の番号と組で持つ。承認の直前に窓が今の設定と比べる
        self._preview_basis: tuple[int, SendBasis] | None = None
        # 確認と組で持つ最初の依頼の文(ADR-0179 決定1)と質問の持ち物(REQ-312)。承認した2回目に運ぶ
        self._preview_first_request: str | None = None
        self._preview_ask: Any = None
        # 送る文を作った結果(REQ-264 §2)と、確認を作ったときに持っていた結果(ADR-0218 決定3 の追記 2026-12-09)
        self._preview_result: Any = None
        self._preview_base: Any = None
        # 確認と組で持つ注記 (確認の番号, 注記の行, 作業フォルダの設定の接続先)(ADR-0035 の追記 2026-12-09)
        self._preview_notes: tuple[int, list[str], tuple[str, str] | None] | None = None
        # 確認と組で持つ、足すほかのタブの節と集計 (確認の番号, 節)(REQ-449。足さなければ持たない)
        self._preview_others: tuple[int, OtherBlock] | None = None
        self._follow_up_others: tuple[int, OtherBlock] | None = None
        # 確認と組で持つ送る文の部分 (確認の番号, 部分)(REQ-266)
        self._preview_parts: tuple[int, PromptParts] | None = None
        # 確認と組で持つ、送る添付・送らない添付の分け方 (確認の番号, 分け方)(REQ-412。添付が無ければ持たない)
        self._preview_attachments: tuple[int, AttachmentPlan] | None = None
        # 1回目の要求に付けた送る文の部分の受け取り口(確認とは別に作る・忘れる)
        self._parts_sink: PartsSink | None = None
        # 待っている追加の質問の全文の確認 (番号, 送る文, 質問, client, 結果, 組の番号, やり取りの番号, 秘密の語)(ADR-0158 決定6)と、
        # 確認を出したときの設定の値 (番号, 値)(REQ-371)
        self._follow_up_preview: tuple[int, str, str, Any, Any, int, int, tuple[str, ...]] | None = None
        self._follow_up_basis: tuple[int, SendBasis] | None = None
        # 追加の質問の確認で見せた添付 (番号, 渡すファイル, 送らない添付, 見せたファイルの SHA-256 の並び, 全文を送る確認か, 送り先の形)
        self._follow_up_attachments: (
            tuple[int, tuple[Attachment, ...], tuple[Refusal, ...], tuple[str, ...], bool, str | None] | None
        ) = None
        # 追加の質問の確認と組で持つ、会話に足す差分の持ち物(REQ-434。確認の番号と組。足さないときは持たない)
        self._follow_up_added: tuple[int, Any] | None = None

    # --- 最初の解析の確認 ---

    def hold_analysis(
        self,
        number: int,
        plan: Any,
        inp: Any,
        request: Any,
        llm: LlmAnalysis,
        destination: tuple[str, str],
        total: int,
        *,
        settings: LlmSettings | None,
        first_request: str | None,
        ask: Any,
        result: Any,
        base: Any = None,
        notes: list[str] | None = None,
        workdir: tuple[str, str] | None = None,
        attachments: AttachmentPlan | None = None,
        others: OtherBlock | None = None,
    ) -> None:
        """最初の解析の確認を 1 つ持つ(前の確認と組の値は全部置き換える)。

        設定が無ければ設定の値を持たない(持っていない確認は、承認しても窓が送らない)。受け取り口が受け取った部分をつないだ文が
        確認に出す送る文(llm.payload)と同じときだけ部分を持つ(受け取り口はここで忘れる)。
        base・notes は渡されたときだけ持つ(比較の後に作った確認は渡さない。ADR-0280 決定3)。
        attachments は確認で見せる送る添付・送らない添付の分け方(REQ-412。窓が plan_attachments で作って渡す。添付が無ければ None か空)。
        """
        self._preview = (number, plan, inp, request, llm, destination, total)
        self._preview_basis = None if settings is None else (number, send_basis(settings))
        self._preview_first_request = first_request
        self._preview_ask = ask
        self._preview_result = result
        self._preview_base = base
        sink, self._parts_sink = self._parts_sink, None
        parts = sink.parts if sink is not None else None
        self._preview_parts = (number, parts) if parts is not None and parts.text == llm.payload else None
        self._preview_notes = None if notes is None else (number, notes, workdir)
        shown = attachments is not None and bool(attachments.files or attachments.texts or attachments.refused)
        self._preview_attachments = (number, attachments) if shown and attachments is not None else None
        self._preview_others = None if others is None else (number, others)

    def take_analysis(self) -> AnalysisConfirm | None:
        """待っている最初の解析の確認を 1 回だけ渡す。渡したら(無くても)組の値を全部消す。"""
        pending = self._preview
        basis, parts, notes = self._preview_basis, self._preview_parts, self._preview_notes
        attached = self._preview_attachments
        others = self._preview_others
        first_request, ask = self._preview_first_request, self._preview_ask
        result, base = self._preview_result, self._preview_base
        self.clear_analysis()
        if pending is None:
            return None
        number, plan, inp, request, llm, destination, total = pending
        kept_notes = notes if notes is not None and notes[0] == number else None
        return AnalysisConfirm(
            number=number,
            plan=plan,
            inp=inp,
            request=request,
            llm=llm,
            destination=destination,
            total=total,
            settings_basis=basis[1] if basis is not None and basis[0] == number else None,
            first_request=first_request,
            ask=ask,
            result=result,
            base=base,
            parts=parts[1] if parts is not None and parts[0] == number else None,
            notes=kept_notes[1] if kept_notes is not None else None,
            workdir=kept_notes[2] if kept_notes is not None else None,
            attachments=attached[1] if attached is not None and attached[0] == number else None,
            others=others[1] if others is not None and others[0] == number else None,
        )

    def clear_analysis(self) -> None:
        """最初の解析の確認の値を全部消す(受け取り口と追加の質問の確認は残す)。"""
        self._preview = None
        self._preview_basis = None
        self._preview_first_request = None
        self._preview_ask = None
        self._preview_result = None
        self._preview_base = None
        self._preview_notes = None
        self._preview_parts = None
        self._preview_attachments = None
        self._preview_others = None

    @property
    def analysis_waiting(self) -> bool:
        return self._preview is not None

    # --- 送る文の部分の受け取り口 ---

    def new_sink(self) -> PartsSink:
        """1回目の要求に付ける受け取り口を作って持つ(前の受け取り口は忘れる)。"""
        self._parts_sink = PartsSink()
        return self._parts_sink

    def forget_sink(self) -> None:
        self._parts_sink = None

    # --- 追加の質問の全文の確認 ---

    def hold_follow_up(
        self,
        number: int,
        prompt: str,
        question: str,
        client: Any,
        last: Any,
        pair: int,
        epoch: int,
        words: tuple[str, ...],
        *,
        settings: LlmSettings | None,
        files: Sequence[Attachment] = (),
        refused: Sequence[Refusal] = (),
        full_text: bool = True,
        target: str | None = None,
        added: Any = None,
        others: OtherBlock | None = None,
    ) -> None:
        """追加の質問で送る前の確認を 1 つ持つ(前の確認は置き換える)。設定が無ければ設定の値を持たない。

        added は会話に足す差分の持ち物(REQ-434。足さないときは None)。承認した 2 回目に運ぶ。

        files・refused は確認で見せる、渡すファイルと送らない添付(REQ-412)。見せたファイルの SHA-256 の並びと、選んだときの送り先の形
        (target)も一緒に持つ(承認のときに、今の添付から同じ送り先で選び直した並びと比べる)。
        full_text が偽なら、確認の理由は添付だけ(全文の帯を出さない)。
        """
        self._follow_up_preview = (number, prompt, question, client, last, pair, epoch, words)
        self._follow_up_basis = None if settings is None else (number, send_basis(settings))
        items = tuple(files)
        self._follow_up_attachments = (
            number,
            items,
            tuple(refused),
            tuple(item.sha256 for item in items),
            full_text,
            target,
        )
        self._follow_up_added = None if added is None else (number, added)
        self._follow_up_others = None if others is None else (number, others)

    def take_follow_up(self) -> FollowUpConfirm | None:
        """待っている追加の質問の全文の確認を 1 回だけ渡す。渡したら(無くても)消す。"""
        pending, basis, attached = self._follow_up_preview, self._follow_up_basis, self._follow_up_attachments
        added = self._follow_up_added
        self.clear_follow_up()
        if pending is None:
            return None
        number, prompt, question, client, last, pair, epoch, words = pending
        kept = attached if attached is not None and attached[0] == number else None
        return FollowUpConfirm(
            number=number,
            prompt=prompt,
            question=question,
            client=client,
            last=last,
            pair=pair,
            epoch=epoch,
            words=words,
            settings_basis=basis[1] if basis is not None and basis[0] == number else None,
            files=kept[1] if kept is not None else (),
            refused=kept[2] if kept is not None else (),
            shown=kept[3] if kept is not None else (),
            full_text=kept[4] if kept is not None else True,
            target=kept[5] if kept is not None else None,
            added=added[1] if added is not None and added[0] == number else None,
        )

    def clear_follow_up(self) -> None:
        """追加の質問の確認(質問の文を持つ)を消す。"""
        self._follow_up_preview = None
        self._follow_up_basis = None
        self._follow_up_attachments = None
        self._follow_up_added = None
        self._follow_up_others = None

    @property
    def follow_up_waiting(self) -> bool:
        return self._follow_up_preview is not None

    # --- 番号・画面に渡す形 ---

    @property
    def waiting(self) -> bool:
        """どちらかの確認を待っている。"""
        return self._preview is not None or self._follow_up_preview is not None

    def number(self) -> int | None:
        """待っている確認の番号(画面の view.preview.id と同じ)。追加の質問の全文の確認を先に見る。無ければ None。"""
        if self._follow_up_preview is not None:
            return self._follow_up_preview[0]
        if self._preview is not None:
            return self._preview[0]
        return None

    def view(
        self,
        *,
        confirms_here: bool,
        first_answer: Callable[[], LlmAnalysis | None],
        first_masked: bool,
    ) -> dict[str, Any] | None:
        """画面に渡す確認の形(確認を出す窓でなければ None)。追加の質問の全文の確認を先に出す。

        first_answer は最初の答え(追加の質問の確認の要約と注記に使う。無ければその確認は出さない)。
        first_masked は最初の送信で秘密語を伏せたか(追加の質問の確認は同じ伏せ方。ADR-0270 決定2)。
        """
        if confirms_here and self._follow_up_preview is not None:
            # 追加の質問で、まだ確かめていない全文を送る前の確認(ADR-0158 決定6)。要約と注記は最初の送信のもの、全文は送る文
            number, prompt, *_rest = self._follow_up_preview
            first = first_answer()
            if first is None:
                return None
            unmasked = None if first_masked else LLM_PREVIEW_UNMASKED  # 最初の送信と同じ伏せ方(ADR-0270 決定2)
            held_files = self._follow_up_attachments
            files, refused, full = (
                (held_files[1], held_files[2], held_files[4])
                if held_files is not None and held_files[0] == number
                else ((), (), True)
            )
            # 全文の帯は、全文が理由の確認だけに出す(添付だけが理由の確認には出さない。REQ-412)
            band = llm_full_text_preview(len(prompt)) if full else None
            preview = preview_dict(
                number, preview_view(first), prompt, band, unmasked=unmasked, attachments=attachments_view(files, refused)
            )
            _add_others(preview, self._follow_up_others, number)
            return preview
        if confirms_here and self._preview is not None:
            # まとめて比べたときも、全部の組をまとめた送る文の全文を見せる1件の確認(ADR-0152 決定3)
            number, plan, _inp, _request, llm, _destination, _total = self._preview
            shown = preview_view(llm)
            # 全文も送るときは、先頭に目立つ帯を出す(ADR-0158 決定6)。文字数は送る文の全体
            band = llm_full_text_preview(len(shown.payload)) if plan.first.include_after_text else None
            unmasked = None if plan.first.mask_secrets else LLM_PREVIEW_UNMASKED
            # 指示を直せる形(REQ-266 §2)。部分を持っている確認(最初の解析)だけ。追加の質問の全文の確認は読むだけのまま
            held = self._preview_parts
            parts = held[1] if held is not None and held[0] == number else None
            held_attach = self._preview_attachments
            split = held_attach[1] if held_attach is not None and held_attach[0] == number else None
            # 添付は、文字の添付も送る添付に並べる(送る文に入る。名前・大きさ・種類。REQ-412)
            attachments = (
                None
                if split is None
                else attachments_view(
                    (*split.files, *split.texts),
                    split.refused,
                    attachment_text_parts(
                        parts,
                        len(split.files),
                        len(split.texts),
                        [position for position, item in enumerate(split.files) if item.pick is not None],
                    ),
                )
            )
            preview = preview_dict(number, shown, shown.payload, band, parts, unmasked, attachments, llm.sent_diffs)
            _add_others(preview, self._preview_others, number)
            notes = self._preview_notes
            if notes is not None and notes[0] == number and notes[1]:
                # 作業フォルダの設定の接続先の 1 行などを、注記の先頭に出す(ADR-0035 の追記)
                preview["notes"] = [*notes[1], *preview["notes"]]
            return preview
        return None

    # --- テストから見る読み口(窓は使わない) ---

    @property
    def analysis(self) -> tuple[int, Any, Any, Any, Any, tuple[str, str], int] | None:
        return self._preview

    @property
    def result(self) -> Any:
        return self._preview_result

    @property
    def ask(self) -> Any:
        return self._preview_ask

    @property
    def parts(self) -> tuple[int, PromptParts] | None:
        return self._preview_parts

    @property
    def sink(self) -> PartsSink | None:
        return self._parts_sink

    @property
    def follow_up(self) -> tuple[int, str, str, Any, Any, int, int, tuple[str, ...]] | None:
        return self._follow_up_preview

    # --- 比べる・出す ---

    def _state(self) -> tuple[Any, ...]:
        return (
            self._preview,
            self._preview_basis,
            self._preview_first_request,
            self._preview_ask,
            self._preview_result,
            self._preview_base,
            self._preview_notes,
            self._preview_parts,
            self._preview_attachments,
            self._follow_up_preview,
            self._follow_up_basis,
            self._follow_up_attachments,
            self._follow_up_added,
        )

    def __eq__(self, other: object) -> bool:
        """13 個の値で比べる(受け取り口は同じ物かで比べる。新しい窓と同じかの確かめ用。REQ-388)。"""
        if not isinstance(other, PendingConfirm):
            return NotImplemented
        return self._parts_sink is other._parts_sink and self._state() == other._state()

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        """番号と「値があるか」だけを出す(送る文・質問の文・指示の文は出さない)。"""
        follow_up = self._follow_up_preview
        return (
            f"PendingConfirm(analysis={self._preview[0] if self._preview is not None else None}, "
            f"follow_up={follow_up[0] if follow_up is not None else None}, "
            f"parts={self._preview_parts is not None}, sink={self._parts_sink is not None})"
        )
