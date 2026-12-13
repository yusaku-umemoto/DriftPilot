"""送信前の確認で承認した内容だけを送る(ADR-0018 決定6・ADR-0031 決定2)。

承認は「この内容を送ってよい」という承認である。送ろうとした内容が承認した内容と違えば、送らない。
比較画面(1件)と一括比較(組ごと)の両方で使う。analyze は PromptNotApproved を changed_after_approval として記録する。
"""

import hashlib
from collections.abc import Callable, Sequence
from typing import Any

from driftpilot.llm_analyzer.client import LLMClient, LLMError, ask_with_attachments, ask_with_deltas


class PromptNotApproved(LLMError):
    """プレビューで承認した内容と、送ろうとした内容が違う。送らない。"""


class ApprovedPromptClient:
    """client を包み、プレビューで承認した内容だけを送る。違えば送らずに PromptNotApproved。

    approved_attachments は、承認したときに見せた、ファイルのままの添付の SHA-256 の並び(ADR-0276 決定5。REQ-411)。
    None は添付を照合しない(今と同じ。添付のある送信は analyze が attachments_unconfirmed で止める)。
    並び(空も含む)があれば、送る添付の SHA-256 を中身から計算し直して、並びが 1 つでも違えば送らない
    (確認の後に添付を変えた・足した・外した)。
    """

    def __init__(self, client: LLMClient, approved: str, approved_attachments: tuple[str, ...] | None = None) -> None:
        self._client = client
        self._approved = approved
        self._approved_attachments = approved_attachments

    @property
    def approved_attachments(self) -> tuple[str, ...] | None:
        return self._approved_attachments

    @property
    def model_name(self) -> str:
        return self._client.model_name

    def _check(self, prompt: str, files: Sequence[Any]) -> None:
        if prompt != self._approved:
            raise PromptNotApproved()
        approved = self._approved_attachments
        if approved is None:
            if files:
                raise PromptNotApproved()  # 確認で見せていない添付は送らない
            return
        # 渡された物の中身から計算し直す(値に入っている SHA-256 を信じない)
        if tuple(hashlib.sha256(item.data).hexdigest() for item in files) != tuple(approved):
            raise PromptNotApproved()

    def ask(self, prompt: str) -> str:
        self._check(prompt, ())
        return self._client.ask(prompt)

    @property
    def streams_thinking(self) -> bool:
        """中の接続が考えの文字を渡せるときだけ真(ADR-0169 決定1)。"""
        return getattr(self._client, "streams_thinking", False) is True

    @property
    def accepts_files(self) -> bool:
        """中の接続が添付つきの口を持つときだけ真(ADR-0276 決定4)。"""
        return getattr(self._client, "accepts_files", False) is True

    def ask_with_files(self, prompt: str, files: Sequence[Any]) -> str:
        """添付つきでも同じに照合する(文と、添付の中身の SHA-256 の並び)。違えば送らない。"""
        self._check(prompt, files)
        return ask_with_attachments(self._client, prompt, files, None)

    def ask_stream(
        self,
        prompt: str,
        on_delta: Callable[[str], None],
        *,
        on_thinking: Callable[[str], None] | None = None,
        files: Sequence[Any] = (),
    ) -> str:
        """流すときも同じに照合する。違えば送らず、on_delta も on_thinking も呼ばない(ADR-0157 決定1・ADR-0169)。"""
        self._check(prompt, files)
        if files:
            return ask_with_attachments(self._client, prompt, files, on_delta, on_thinking)
        return ask_with_deltas(self._client, prompt, on_delta, on_thinking)
