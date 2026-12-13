"""AI の面の添付の一覧を持つ部品(REQ-412 / ADR-0276 決定1・2・4・5。値と処理は ADR-0265・0280 と同じ分け方で窓から出したもの)。

比較の窓(compare_api.CompareApi)が 1 つ持つ。AI の窓(ai_pane_api)は同じ比較の窓の一覧を見るので、どちらで外しても両方から消える。

- 持つ値は 3 つだけ: 今の添付の並び(REQ-411 の Attachment と、外すときに使う連番の id)・最初の文に入った文字の添付の SHA-256 の集まり・
  確認で見せたファイルのままの添付の SHA-256 の集まり(後ろの 2 つは「会話の値」。続けての質問で渡す物を選ぶのに使う)
- メモリだけに持つ。設定・ui-state.json・保存・報告書には書かない。窓のクリア(新しい部品に替える)・窓を閉じると消える
- 窓・ロック・門は持たない。操作は、どれも窓のロックの中で呼ばれる前提で、この部品はロックを取らない
- 送ってよいかの判断はしない(送り先ごとに送れるかは REQ-411 の can_send で見るだけ)。確認で見せた並びは、待っている確認の部品
  (pending_confirm.PendingConfirm)が持つ
- 名前・中身・SHA-256 は repr・例外の文・ログに出さない(repr は件数だけ)
- 画面に渡す形(view)の文は messages から作る。JavaScript には文を持たせない
"""

import itertools
from collections.abc import Collection, Iterable, Sequence
from typing import Any

from driftpilot.llm_analyzer.attachments import (
    KIND_DOCX,
    KIND_GIF,
    KIND_JPEG,
    KIND_PDF,
    KIND_PNG,
    KIND_TEXT,
    KIND_WEBP,
    KIND_XLSX,
    MAX_COUNT,
    MAX_TOTAL_BYTES,
    NEXT_NEW_QUESTION,
    NOT_FOR_DESTINATION,
    TOO_MANY,
    TOTAL_TOO_LARGE,
    Attachment,
    Refusal,
    can_send,
)
from driftpilot.messages import (
    ATTACH_BUTTON,
    ATTACH_IN_PROMPT,
    ATTACH_KIND_LABELS,
    ATTACH_LIST_TITLE,
    ATTACH_REASONS,
    attach_remove_label,
    attach_size,
)

# 種類の名前の鍵(messages.ATTACH_KIND_LABELS)
_KIND_LABEL_KEY = {
    KIND_PNG: "image",
    KIND_JPEG: "image",
    KIND_GIF: "image",
    KIND_WEBP: "image",
    KIND_PDF: "pdf",
    KIND_DOCX: "word",
    KIND_XLSX: "excel",
    KIND_TEXT: "text",
}

# 外すときに使う連番。窓をまたいで進め続ける(クリアの後に古い画面から外す呼び出しが来ても、別の添付を外さないため)
_ids = itertools.count(1)


def kind_label(kind: str) -> str:
    """種類(MIME か "text")の名前。一覧と確認に出す。"""
    return ATTACH_KIND_LABELS[_KIND_LABEL_KEY[kind]]


def reason_text(reason: str) -> str:
    """入れなかった・送らない理由(attachments.REASONS)の文。"""
    return ATTACH_REASONS[reason]


def item_view(item: Attachment) -> dict[str, Any]:
    """確認の窓に出す添付 1 件(名前・大きさ・種類)。"""
    return {"name": item.name, "size": attach_size(item.size), "kind": kind_label(item.kind)}


class AttachmentList:
    """今の添付の並びと、会話の値 2 つ。"""

    def __init__(self) -> None:
        self._entries: list[tuple[int, Attachment]] = []
        # 最初の文に入った文字の添付の SHA-256 と、確認で見せたファイルのままの添付の SHA-256(会話の値)
        self._first_texts: frozenset[str] = frozenset()
        self._shown: frozenset[str] = frozenset()

    # --- 並び ---

    def add(self, candidates: Iterable[Attachment]) -> tuple[list[Attachment], list[Refusal]]:
        """候補を順に足す。足した物と、断った物(数・合計の上限を今の並びに対して見直す。名前と理由の種類だけ)を返す。

        1 つの大きさの上限と種類は、候補を作る(read_attachment)ときに見ている。
        """
        added: list[Attachment] = []
        refused: list[Refusal] = []
        for item in candidates:
            if len(self._entries) >= MAX_COUNT:
                refused.append(Refusal(item.name, TOO_MANY))
            elif sum(entry.size for _id, entry in self._entries) + item.size > MAX_TOTAL_BYTES:
                refused.append(Refusal(item.name, TOTAL_TOO_LARGE))
            else:
                self._entries.append((next(_ids), item))
                added.append(item)
        return added, refused

    def remove(self, item_id: int) -> bool:
        """連番で 1 件外す。無ければ何もせず False。"""
        for index, (entry_id, _item) in enumerate(self._entries):
            if entry_id == item_id:
                del self._entries[index]
                return True
        return False

    def clear(self) -> None:
        """並びと会話の値を全部消す。"""
        self._entries = []
        self.end_conversation()

    def items(self) -> tuple[Attachment, ...]:
        """今の並び(足した順)。"""
        return tuple(item for _id, item in self._entries)

    def __len__(self) -> int:
        return len(self._entries)

    # --- 会話の値 ---

    @property
    def first_texts(self) -> frozenset[str]:
        return self._first_texts

    @property
    def shown(self) -> frozenset[str]:
        return self._shown

    def start_conversation(self, first_texts: Collection[str], files: Collection[str]) -> None:
        """最初の答えが届いたとき。最初の文に入った文字の添付と、確認で見せたファイルの SHA-256 を持つ(前の値は置き換える)。"""
        self._first_texts = frozenset(first_texts)
        self._shown = frozenset(files)

    def add_shown(self, files: Collection[str]) -> None:
        """続けての質問の確認で見せたファイルの SHA-256 を足す(同じやり取りの間は見せ直さない)。"""
        self._shown = self._shown | frozenset(files)

    def end_conversation(self) -> None:
        """やり取りを消すとき。会話の値だけを消す(並びは残す)。"""
        self._first_texts = frozenset()
        self._shown = frozenset()

    # --- 画面に渡す形 ---

    def view(self, target: str | None, conversation: bool, *, can_change: bool = True) -> dict[str, Any]:
        """AI の面の添付の一覧。target は今の AI プロファイルの送り先の形(読めなければ None=文字だけ送れる扱い)。

        conversation は最初の答えが届いて会話が続いているか。各件の状態の文は次のどれか(無ければ null。色だけで分けない):
        送れない種類は「この送り先には送れません」、会話の間は、最初の文に入った文字の添付が「この会話の間は送る文に入っています」、
        入っていない文字の添付が「次の新しい質問から送ります」。
        """
        items = []
        for entry_id, item in self._entries:
            state: str | None = None
            if item.kind == KIND_TEXT:
                if conversation:
                    state = ATTACH_IN_PROMPT if item.sha256 in self._first_texts else ATTACH_REASONS[NEXT_NEW_QUESTION]
            elif not can_send(target, item.kind):
                state = ATTACH_REASONS[NOT_FOR_DESTINATION]
            items.append(
                {
                    "id": entry_id,
                    **item_view(item),
                    "state": state,
                    "remove_label": attach_remove_label(item.name),
                }
            )
        return {"title": ATTACH_LIST_TITLE, "button": ATTACH_BUTTON, "can_change": can_change, "items": items}

    # --- 比べる・出す ---

    def _state(self) -> tuple[Sequence[Attachment], frozenset[str], frozenset[str]]:
        return self.items(), self._first_texts, self._shown

    def __eq__(self, other: object) -> bool:
        """並びと会話の値で比べる(連番は比べない。新しい窓と同じかの確かめ用。REQ-388)。"""
        if not isinstance(other, AttachmentList):
            return NotImplemented
        return self._state() == other._state()

    __hash__ = None  # type: ignore[assignment]

    def __repr__(self) -> str:
        """件数だけを出す(名前・中身・SHA-256 は出さない)。"""
        return f"AttachmentList(count={len(self._entries)})"
