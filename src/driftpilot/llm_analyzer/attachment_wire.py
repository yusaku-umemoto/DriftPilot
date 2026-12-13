"""添付を、送り先ごとの本文の部品の形にする(ADR-0276 決定4。REQ-411)。依存は増やさない。

どの関数も、files(ファイルのままの添付。文字の添付は含まない)と送る文(prompt)から、user の content を作る。
添付のブロックを先に並べ、最後に送る文のテキストを置く。送り先の表(attachments.can_send)で送れない種類が来たら FilesNotAccepted
(呼ぶ側は plan_attachments で送れる物だけを渡す。ここは最後の守り)。
名前は Attachment.name(確認に出す名前。フォルダーの部分は持たない)。
"""

import base64
import json
from collections.abc import Sequence
from typing import Any

from driftpilot.llm_analyzer.attachments import (
    GROUP_IMAGE,
    GROUP_OFFICE,
    GROUP_PDF,
    Attachment,
)
from driftpilot.llm_analyzer.client import FilesNotAccepted


def _b64(item: Attachment) -> str:
    return base64.b64encode(item.data).decode("ascii")


def _data_url(item: Attachment) -> str:
    return f"data:{item.kind};base64,{_b64(item)}"


def anthropic_blocks(files: Sequence[Attachment]) -> list[dict[str, Any]]:
    """anthropic-messages の content に並べる image・document(base64)のブロック。Word・Excel は渡せない。"""
    blocks: list[dict[str, Any]] = []
    for item in files:
        source = {"type": "base64", "media_type": item.kind, "data": _b64(item)}
        if item.group == GROUP_IMAGE:
            blocks.append({"type": "image", "source": source})
        elif item.group == GROUP_PDF:
            blocks.append({"type": "document", "source": source})
        else:
            raise FilesNotAccepted()
    return blocks


def anthropic_content(files: Sequence[Attachment], prompt: str) -> list[dict[str, Any]]:
    """anthropic-messages の user の content。添付のブロック + 送る文のテキスト。"""
    return [*anthropic_blocks(files), {"type": "text", "text": prompt}]


def chat_content(files: Sequence[Attachment], prompt: str) -> list[dict[str, Any]]:
    """chat-completions の user の content。image_url(data URL)・file(PDF の file_data)+ テキスト。Word・Excel は渡せない。"""
    content: list[dict[str, Any]] = []
    for item in files:
        if item.group == GROUP_IMAGE:
            content.append({"type": "image_url", "image_url": {"url": _data_url(item)}})
        elif item.group == GROUP_PDF:
            content.append({"type": "file", "file": {"filename": item.name, "file_data": _data_url(item)}})
        else:
            raise FilesNotAccepted()
    content.append({"type": "text", "text": prompt})
    return content


def responses_input(files: Sequence[Attachment], prompt: str) -> list[dict[str, Any]]:
    """responses の input。input_image・input_file(base64)+ input_text を 1 つの user のメッセージにする。"""
    content: list[dict[str, Any]] = []
    for item in files:
        if item.group == GROUP_IMAGE:
            content.append({"type": "input_image", "image_url": _data_url(item)})
        elif item.group in (GROUP_PDF, GROUP_OFFICE):
            content.append({"type": "input_file", "filename": item.name, "file_data": _data_url(item)})
        else:
            raise FilesNotAccepted()
    content.append({"type": "input_text", "text": prompt})
    return [{"role": "user", "content": content}]


def claude_cli_line(prompt: str, files: Sequence[Attachment]) -> bytes:
    """Claude Code CLI に標準入力で渡す user のメッセージ 1 行(--input-format stream-json)。最後に改行を付けた UTF-8。
    非 ASCII は \\u エスケープにする(U+2028 などで、CLI が行を割らないように)。

    content は anthropic-messages と同じ image・document のブロック + テキスト。Word・Excel は渡せない。
    """
    message = {"type": "user", "message": {"role": "user", "content": anthropic_content(files, prompt)}}
    return (json.dumps(message, ensure_ascii=True) + "\n").encode("utf-8")
