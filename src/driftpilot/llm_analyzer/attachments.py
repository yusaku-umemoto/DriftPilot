"""AI への質問に添える参考のファイル(添付)の値・種類の見分け・上限・送り先ごとの送れる種類の表(ADR-0276。REQ-411)。

## 窓の側(REQ-412)がつなぐこと

この部品は決まりと守りだけを持つ。比較の窓(gui_web/compare_api.py)へのつなぎ込みは REQ-412 でする。

(a) 自動送信を始める所で must_confirm(添付の並び) を見て、真なら自動送信をやめて送る前の確認に切り替える。
    つなぐまでの間も、承認の照合(approval.ApprovedPromptClient の approved_attachments)を通らない送信では、
    analyze が添付つきの要求を送らない(reason は attachments_unconfirmed)。
(b) 続けての質問で、follow_up_attachments(...).files を client.ask_with_attachments(client, prompt, files, ...) に渡す。
    needs_confirm が真(まだ確認で見せていないファイルのままの添付がある)なら、送る前に確認を出す。
(d) 送る直前に、今の添付の並びを screen_model.approve(plan, preview, attachments=今の並び) に渡す。承認の SHA-256 の並びは
    確認を作ったとき(with_attachments)の添付から作るので、確認の後に添付を足す・外す・中身を変えると、承認の照合が合わず
    changed_after_approval で送らない。今の並びを渡さないと、plan に入れた添付がそのまま送られる(確認の後の変化を見ない)。
(c) plan_attachments(...).refused と follow_up_attachments(...).refused(名前と理由の種類)を、送る前の確認と添付の一覧に出す。
    送る前の確認の材料は LlmRequest.on_attachments にも届く。

## 決まり

- 添付はファイルのまま渡す物(画像・PDF・Word・Excel)と、文字のファイル(text)の 2 つに分かれる。
  ファイルのままの添付は伏せずに渡す(ADR-0276 決定4)。バイト列・名前・SHA-256 は、保存する形(storage の to_plain)・ログ・
  例外の文・repr に入れない。文字のファイルも伏せずに送る文に入れる(analyze。ADR-0276 の追記 2026-12-12。
  見えない文字のある行と PEM の塊だけは、文の安全のため送らない)。
- 見分けは拡張子と先頭のバイトの両方が合うときだけ。片方だけ合うものは「添付できない種類」。
- 入れない理由は Refusal(名前と理由の種類だけ。中身は持たない)で返す。
"""

import hashlib
import io
import zipfile
from collections.abc import Collection, Sequence
from dataclasses import dataclass, field
from pathlib import Path

from driftpilot.llm_analyzer.cli_client import CLAUDE_CODE_CLI, CODEX_CLI
from driftpilot.llm_analyzer.custom_http import CUSTOM_HTTP_JSON
from driftpilot.llm_analyzer.wire import ANTHROPIC_MESSAGES, CHAT_COMPLETIONS, RESPONSES

# --- 種類 ---
KIND_PNG = "image/png"
KIND_JPEG = "image/jpeg"
KIND_GIF = "image/gif"
KIND_WEBP = "image/webp"
KIND_PDF = "application/pdf"
KIND_DOCX = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
KIND_XLSX = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
KIND_TEXT = "text"
KINDS = (KIND_PNG, KIND_JPEG, KIND_GIF, KIND_WEBP, KIND_PDF, KIND_DOCX, KIND_XLSX, KIND_TEXT)

# 送れる種類の表の列(ADR-0276 決定3)
GROUP_IMAGE = "image"
GROUP_PDF = "pdf"
GROUP_OFFICE = "office"
GROUP_TEXT = "text"
GROUPS = (GROUP_IMAGE, GROUP_PDF, GROUP_OFFICE, GROUP_TEXT)

_GROUP_OF_KIND = {
    KIND_PNG: GROUP_IMAGE,
    KIND_JPEG: GROUP_IMAGE,
    KIND_GIF: GROUP_IMAGE,
    KIND_WEBP: GROUP_IMAGE,
    KIND_PDF: GROUP_PDF,
    KIND_DOCX: GROUP_OFFICE,
    KIND_XLSX: GROUP_OFFICE,
    KIND_TEXT: GROUP_TEXT,
}

# --- 上限(ADR-0276 決定1)。1MB は 1024×1024 バイト(保存の結果を開くときの上限と同じ数え方) ---
MAX_ONE_BYTES = 20 * 1024 * 1024
MAX_TOTAL_BYTES = 25 * 1024 * 1024
MAX_COUNT = 10

# --- 入れない・送らない理由の種類 ---
UNSUPPORTED_KIND = "unsupported_kind"  # 添付できない種類
UNREADABLE = "unreadable"  # 読めない
TOO_LARGE = "too_large"  # 1 つの上限を超える
TOTAL_TOO_LARGE = "total_too_large"  # 合計の上限を超える
TOO_MANY = "too_many"  # 数の上限を超える
NOT_FOR_DESTINATION = "not_for_destination"  # この送り先には送れない
NEXT_NEW_QUESTION = "next_new_question"  # 次の新しい質問から送る(続けての質問で、最初の文に入っていない文字の添付)
REASONS = (
    UNSUPPORTED_KIND,
    UNREADABLE,
    TOO_LARGE,
    TOTAL_TOO_LARGE,
    TOO_MANY,
    NOT_FOR_DESTINATION,
    NEXT_NEW_QUESTION,
)


def digest(data: bytes) -> str:
    """中身の SHA-256(16 進)。承認の照合に使う。"""
    return hashlib.sha256(data).hexdigest()


def kind_group(kind: str) -> str:
    """種類を image・pdf・office・text の 4 つにまとめる。表の列の名前(GROUPS)もそのまま通す。知らない種類は ValueError。"""
    if kind in GROUPS:
        return kind
    try:
        return _GROUP_OF_KIND[kind]
    except KeyError:
        raise ValueError("unknown attachment kind") from None  # 文に中身を入れない


@dataclass(frozen=True, repr=False)
class Attachment:
    """添付 1 つ。name はフォルダーを除いたファイル名だけ。text は文字のファイルの、読めた文(伏せる前)。

    repr には種類と大きさだけを出す(名前・中身・SHA-256 は出さない)。
    """

    name: str
    kind: str
    data: bytes
    sha256: str
    text: str | None = field(default=None)

    def __post_init__(self) -> None:
        if not isinstance(self.name, str) or not self.name or "/" in self.name or "\\" in self.name:
            raise ValueError("attachment name must be a file name without a folder")  # 文に中身を入れない
        if self.kind not in KINDS:
            raise ValueError("unknown attachment kind")
        if not isinstance(self.data, bytes):
            raise ValueError("attachment data must be bytes")
        if self.sha256 != digest(self.data):
            raise ValueError("attachment sha256 does not match the data")
        if (self.kind == KIND_TEXT) != isinstance(self.text, str):
            raise ValueError("only a text attachment has text")

    @property
    def group(self) -> str:
        return _GROUP_OF_KIND[self.kind]

    @property
    def size(self) -> int:
        return len(self.data)

    def __repr__(self) -> str:
        return f"Attachment(kind={self.kind!r}, size={len(self.data)})"


@dataclass(frozen=True)
class Refusal:
    """入れない・送らない添付 1 つ。名前と理由の種類(REASONS)だけを持つ。中身は持たない。"""

    name: str
    reason: str

    def __post_init__(self) -> None:
        if self.reason not in REASONS:
            raise ValueError("unknown refusal reason")


def make_attachment(name: str, kind: str, data: bytes, text: str | None = None) -> Attachment:
    """SHA-256 を計算して Attachment を作る。"""
    return Attachment(name=name, kind=kind, data=data, sha256=digest(data), text=text)


# --- 見分け(拡張子と先頭のバイトの両方) ---

_EXTENSION_KIND = {
    ".png": KIND_PNG,
    ".jpg": KIND_JPEG,
    ".jpeg": KIND_JPEG,
    ".gif": KIND_GIF,
    ".webp": KIND_WEBP,
    ".pdf": KIND_PDF,
    ".docx": KIND_DOCX,
    ".xlsx": KIND_XLSX,
}


def _file_name(name: str) -> str:
    """パスの区切りより後ろ(フォルダーを除いたファイル名)。"""
    return name.replace("\\", "/").rsplit("/", 1)[-1]


def _zip_folders(data: bytes) -> frozenset[str]:
    """zip の項目の名前の最初のフォルダー名(word・xl など)。zip でなければ空。中身は取り出さない。"""
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as archive:
            return frozenset(item.split("/", 1)[0] for item in archive.namelist() if "/" in item)
    except Exception:  # noqa: BLE001 - 壊れた zip は「その形ではない」
        return frozenset()


def _magic_kind(data: bytes) -> str | None:
    """先頭のバイトから分かる種類。docx・xlsx は zip の中の word/・xl/ で決める。ほかの zip は "zip"、どれでもなければ None。"""
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return KIND_PNG
    if data.startswith(b"\xff\xd8\xff"):
        return KIND_JPEG
    if data.startswith((b"GIF87a", b"GIF89a")):
        return KIND_GIF
    if len(data) >= 12 and data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return KIND_WEBP
    if data.startswith(b"%PDF-"):
        return KIND_PDF
    if data.startswith(b"PK\x03\x04"):
        folders = _zip_folders(data)
        if "word" in folders and "xl" not in folders:
            return KIND_DOCX
        if "xl" in folders and "word" not in folders:
            return KIND_XLSX
        return "zip"
    return None


# 見分けに使う先頭のバイトの数(attachment_candidate に渡す先頭。PNG 8・WebP 12 が最長)
HEAD_BYTES = 16


def attachment_candidate(name: str, head: bytes) -> bool:
    """拡張子か先頭のバイトが、ファイルのままの添付の形(画像・PDF・Word・Excel の拡張子、画像・PDF・zip の先頭)を指すか(REQ-412)。

    ドロップで、大きな config を添付の上限で断らないよう、読む前に振り分けるために使う(中身は読まない)。
    どちらか片方でも指せば真。添付にできるか(両方が同じ種類を指すか)は classify が決める(この関数は決まりを変えない)。
    """
    if Path(_file_name(name)).suffix.lower() in _EXTENSION_KIND:
        return True
    return isinstance(head, bytes) and (
        head.startswith((b"\x89PNG\r\n\x1a\n", b"\xff\xd8\xff", b"GIF87a", b"GIF89a", b"%PDF-", b"PK\x03\x04"))
        or (len(head) >= 12 and head[:4] == b"RIFF" and head[8:12] == b"WEBP")
    )


def classify(name: str, data: bytes) -> Attachment | Refusal:
    """名前(フォルダーは除く)と中身から添付を作る。入れられなければ Refusal(理由は unsupported_kind)。

    画像・PDF・Word・Excel は、拡張子と先頭のバイトの両方が同じ種類を指すときだけ。
    文字のファイルは、どの形の先頭のバイトにも当たらず、今の入力の読み方(normalize_input)で読めたものだけ。
    """
    short = _file_name(name)
    if not short or not isinstance(data, bytes):
        return Refusal(short or "?", UNSUPPORTED_KIND)
    by_extension = _EXTENSION_KIND.get(Path(short).suffix.lower())
    by_magic = _magic_kind(data)
    if by_extension is not None:
        if by_magic == by_extension:
            return make_attachment(short, by_extension, data)
        return Refusal(short, UNSUPPORTED_KIND)  # 拡張子だけ合う
    if by_magic is not None:
        return Refusal(short, UNSUPPORTED_KIND)  # 中身だけ合う(拡張子が違う・zip)
    text = _read_text(data)
    if text is None:
        return Refusal(short, UNSUPPORTED_KIND)
    return make_attachment(short, KIND_TEXT, data, text)


def _read_text(data: bytes) -> str | None:
    """今の入力の読み方(read_file と同じ normalize_input)で読めた文。読めなければ None。"""
    from driftpilot.segmentation.input_forms import normalize_input  # import の輪を作らないよう、使うときに読む

    try:
        return normalize_input(data).text
    except Exception:  # noqa: BLE001 - 読めない(文字コード・形)は添付できない種類
        return None


# --- 上限と入口 ---


def admit(current: Sequence[Attachment], name: str, data: bytes) -> Attachment | Refusal:
    """今の添付(current)に、このファイルを足せるか。足せれば Attachment、足せなければ Refusal(名前と理由の種類だけ)。

    数・1 つの大きさ・合計の大きさの順に見て、その後で種類を見分ける。
    """
    short = _file_name(name)
    if len(current) >= MAX_COUNT:
        return Refusal(short or "?", TOO_MANY)
    if len(data) > MAX_ONE_BYTES:
        return Refusal(short or "?", TOO_LARGE)
    if sum(item.size for item in current) + len(data) > MAX_TOTAL_BYTES:
        return Refusal(short or "?", TOTAL_TOO_LARGE)
    return classify(name, data)


def read_attachment(path: str | Path, current: Sequence[Attachment] = ()) -> Attachment | Refusal:
    """ファイルを読んで admit にかける。大きさを先に見て、上限を超えるファイルは読まない。読めなければ unreadable。"""
    target = Path(path)
    short = target.name or "?"
    try:
        if not target.is_file():
            return Refusal(short, UNREADABLE)
        size = target.stat().st_size
        if len(current) >= MAX_COUNT:
            return Refusal(short, TOO_MANY)
        if size > MAX_ONE_BYTES:
            return Refusal(short, TOO_LARGE)
        if sum(item.size for item in current) + size > MAX_TOTAL_BYTES:
            return Refusal(short, TOTAL_TOO_LARGE)
        data = target.read_bytes()
    except OSError:
        return Refusal(short, UNREADABLE)
    return admit(current, short, data)


# --- 送り先ごとの送れる種類(ADR-0276 決定3。表はここだけに書く) ---
# 鍵は送り先の形(wire・cli_client の定数 6 つ)。値は送れる列。知らない形と None(外の実装)は文字だけ送れる扱い
_SENDABLE: dict[str, frozenset[str]] = {
    ANTHROPIC_MESSAGES: frozenset({GROUP_IMAGE, GROUP_PDF, GROUP_TEXT}),
    CHAT_COMPLETIONS: frozenset({GROUP_IMAGE, GROUP_PDF, GROUP_TEXT}),
    RESPONSES: frozenset({GROUP_IMAGE, GROUP_PDF, GROUP_OFFICE, GROUP_TEXT}),
    CLAUDE_CODE_CLI: frozenset({GROUP_IMAGE, GROUP_PDF, GROUP_TEXT}),
    CODEX_CLI: frozenset({GROUP_IMAGE, GROUP_TEXT}),
    CUSTOM_HTTP_JSON: frozenset({GROUP_TEXT}),
}
_TEXT_ONLY = frozenset({GROUP_TEXT})


def can_send(api_format: str | None, kind: str) -> bool:
    """この送り先の形に、この種類の添付を送れるか。kind は種類(MIME か "text")か、表の列の名前。"""
    return kind_group(kind) in _SENDABLE.get(api_format or "", _TEXT_ONLY)


# --- 送り方の選び方 ---


@dataclass(frozen=True)
class AttachmentPlan:
    """送り先に合わせて分けた添付。

    files はファイルのまま接続の口に渡す物、texts は送る文に入れる文字の添付、refused は送らない添付(名前と理由の種類)。
    送る前の確認に出す材料。
    """

    files: tuple[Attachment, ...] = ()
    texts: tuple[Attachment, ...] = ()
    refused: tuple[Refusal, ...] = ()


def plan_attachments(
    attachments: Sequence[Attachment], target: str | None, *, accepts_files: bool
) -> AttachmentPlan:
    """添付を files・texts・refused に分ける(並びは元のまま)。

    文字の添付は常に texts。ほかは、接続が添付の口を持ち(accepts_files)、送り先の表で送れる物だけ files、それ以外は
    not_for_destination で refused に入れる。
    """
    files: list[Attachment] = []
    texts: list[Attachment] = []
    refused: list[Refusal] = []
    for item in attachments:
        if item.kind == KIND_TEXT:
            texts.append(item)
        elif accepts_files and can_send(target, item.kind):
            files.append(item)
        else:
            refused.append(Refusal(item.name, NOT_FOR_DESTINATION))
    return AttachmentPlan(tuple(files), tuple(texts), tuple(refused))


def must_confirm(attachments: Sequence[Attachment]) -> bool:
    """添付が 1 つでもあれば真(自動送信でも送る前の確認を出す。ADR-0276 決定5)。"""
    return len(attachments) > 0


@dataclass(frozen=True)
class FollowUpAttachments:
    """続けての質問で渡す添付。needs_confirm は、まだ確認で見せていないファイルのままの添付があるか。"""

    files: tuple[Attachment, ...] = ()
    refused: tuple[Refusal, ...] = ()
    needs_confirm: bool = False


def follow_up_attachments(
    attachments: Sequence[Attachment],
    target: str | None,
    *,
    accepts_files: bool,
    first_texts: Collection[str],
    confirmed: Collection[str],
) -> FollowUpAttachments:
    """続けての質問で渡す添付を選ぶ(ADR-0276 決定4。会話の間は同じ添付を毎回渡し、外したら次から渡さない)。

    - ファイルのままの添付: 送れる物を毎回 files に入れる。送れない物は not_for_destination
    - 文字の添付: 最初の文に入れた物(first_texts = その SHA-256)は何もしない(送る文に入ったまま)。
      入っていない物は送る文に入れず、next_new_question で返す(続けての質問の文を作る道に文字の添付を差し込まない)
    - needs_confirm: 渡すファイルの SHA-256 が confirmed(確認で見せた添付の SHA-256)に無いものがあれば真
    """
    files: list[Attachment] = []
    refused: list[Refusal] = []
    for item in attachments:
        if item.kind == KIND_TEXT:
            if item.sha256 not in first_texts:
                refused.append(Refusal(item.name, NEXT_NEW_QUESTION))
        elif accepts_files and can_send(target, item.kind):
            files.append(item)
        else:
            refused.append(Refusal(item.name, NOT_FOR_DESTINATION))
    needs = any(item.sha256 not in confirmed for item in files)
    return FollowUpAttachments(tuple(files), tuple(refused), needs)


def digests(files: Sequence[Attachment]) -> tuple[str, ...]:
    """送る添付の SHA-256 の並び(承認の照合に入れる)。"""
    return tuple(item.sha256 for item in files)
