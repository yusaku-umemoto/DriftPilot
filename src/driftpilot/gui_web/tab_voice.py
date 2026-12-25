"""1 つの音声入力(VoiceHub)を比較の画面のタブで分け合うための、タブごとの薄い口(REQ-447 §5-4)。

CompareApi には VoiceHub の代わりに TabVoice を渡す(呼ぶメソッドは同じ形)。

- 録音を始めたタブを持ち主として覚え、文字と LLM の直しは持ち主だけに届ける
- 取り消しは持ち主のタブからだけ効く(隠れたタブの比較が始まっても、今のタブの録音は止まらない)
- 状態(voice.changed)と音量(voice.level)は、窓ごとに 1 回だけ送る(broadcast)
- タブを 1 つ閉じても音声入力の子は止めない。止めるのは窓を閉じたとき(TabVoices.close)
"""

import threading
from collections.abc import Callable
from typing import Any

from driftpilot.gui_web.voice import (
    CHANGED_EVENT,
    LEVEL_EVENT,
    PANE_COMPARE,
    RECORDING,
    TRANSCRIBING,
    VoiceHub,
)
from driftpilot.llm_settings import VoiceSettings

_BROADCAST_EVENTS = (CHANGED_EVENT, LEVEL_EVENT)


class _Owned:
    """LLM の直しの持ち物と、その録音を止めたタブ。hub は context だけを読む。"""

    def __init__(self, owner: "TabVoice", correction: Any) -> None:
        self.owner = owner
        self.correction = correction

    @property
    def context(self) -> Any:
        return self.correction.context


class TabVoices:
    """1 つの VoiceHub と、その持ち主のタブ。broadcast(宛先, 知らせ)は、全部のタブが同じように受ける知らせを窓へ送る。"""

    def __init__(self, hub: VoiceHub, broadcast: Callable[[str, dict[str, Any]], None]) -> None:
        self._hub = hub
        self._broadcast = broadcast
        self._lock = threading.Lock()
        self._owner: TabVoice | None = None
        self._bound = False

    def tab(self) -> "TabVoice":
        return TabVoice(self)

    def close(self) -> None:
        """比較の窓を閉じた。録音中なら取り消し、子を止める。"""
        with self._lock:
            self._owner = None
        self._hub.close()

    def _bind(self, settings: Callable[[], VoiceSettings]) -> None:
        with self._lock:
            if self._bound:
                return
            self._bound = True
        self._hub.bind(settings, self._deliver, self._correct)

    def _deliver(self, destination: str, payload: dict[str, Any]) -> None:
        if payload.get("type") in _BROADCAST_EVENTS:
            self._broadcast(destination, payload)
            return
        with self._lock:
            owner = self._owner
        if owner is not None and owner._deliver is not None:
            owner._deliver(destination, payload)

    def _correct(self, owned: _Owned, messages: list[Any], respond: Callable[[dict[str, Any]], None]) -> None:
        handler = owned.owner._correct
        if handler is None:
            respond({"error": "cancelled"})
            return
        handler(owned.correction, messages, respond)

    def _owns(self, tab: "TabVoice") -> bool:
        with self._lock:
            return self._owner is tab


class TabVoice:
    """タブ 1 つから見た音声入力(VoiceHub と同じ名前のメソッド)。"""

    def __init__(self, voices: TabVoices) -> None:
        self._voices = voices
        self._hub = voices._hub
        self._deliver: Callable[[str, dict[str, Any]], None] | None = None
        self._correct: Callable[..., None] | None = None

    def bind(
        self,
        settings: Callable[[], VoiceSettings],
        deliver: Callable[[str, dict[str, Any]], None],
        correct: Callable[..., None] | None = None,
    ) -> None:
        self._deliver = deliver
        self._correct = correct
        self._voices._bind(settings)

    def open(self) -> None:
        self._hub.open()

    def view(self) -> dict[str, Any]:
        return self._hub.view()

    def recording(self) -> bool:
        return self._hub.recording()

    def wants_correction(self) -> bool:
        return self._hub.wants_correction()

    def settings_changed(self) -> None:
        self._hub.settings_changed()

    def press(self, action: Any, pane: str = PANE_COMPARE, correction: Any = None) -> bool:
        voices = self._voices
        with voices._lock:
            previous = voices._owner
            if not self._hub.recording():
                voices._owner = self  # これから録音を始めるタブ
            elif previous is not self:
                return False
        owned = None if correction is None else _Owned(self, correction)
        pressed = self._hub.press(action, pane, owned)
        if not pressed:
            with voices._lock:
                if voices._owner is self:
                    voices._owner = previous
        return pressed

    def cancel(self) -> bool:
        """持ち主のタブが録音中か文字にしている途中なら取り消す。ほかのタブからは何もしない。"""
        if not self._voices._owns(self) or self._hub.view()["state"] not in (RECORDING, TRANSCRIBING):
            return False
        return self._hub.cancel()

    def cancel_corrections(self) -> None:
        if self._voices._owns(self):
            self._hub.cancel_corrections()

    def close(self) -> None:
        """このタブを閉じた。持ち主なら録音と直しを取り消す(子は止めない)。"""
        self.cancel()
        self.cancel_corrections()
        with self._voices._lock:
            if self._voices._owner is self:
                self._voices._owner = None
        self._deliver = None
        self._correct = None
