"""AI の窓(static/ai_pane.html)の Python の側(ADR-0160 決定3 / REQ-220 §4)。

状態・門・確かめ・送信の決まりは比較の窓の Python の側(compare_api.CompareApi)が持ち、ここは AI の面の操作だけを渡す薄い口。
入力を変える口(browse・paste・run・swap)や、保存・結果の行・ほかの窓を開く口は持たない。

- どのメソッドも CompareApi の同じ処理を _call_as("ai", …) で呼ぶ。返す view は AI の窓向け(送信前の確認・
  送り先の確認・AI の知らせは、AI の窓が開いている間はこちらにだけ入る。ADR-0160 決定6)。まとめて比べたときも
  全部の組をまとめた送信前の確認は1件で、まとめた確認(組のチェック)は無い(ADR-0152 決定3)
- form は CompareApi が持っている最後の値(_form_copy。AI の窓に比較の設定の欄は無い)
- ai_result() は結果の番号と AI の答えの部分だけを返す(結果の行は渡さない)。接続先の URL・キー・CLI の場所も渡さない
- 想定外の例外は bridge の _guarded と同じ形({"ok": false, "message": <文>})
- pywebview は js_api の _ で始まらない属性をたどって画面に出すので、内部の属性とメソッドは _ で始める

比較の窓がタブに分かれているとき(渡されるのがタブの入口 CompareTabsApi。ADR-0294 決定11 / REQ-447 §5)は、画面は
tabs() でタブの一覧を取り、tab_call(見えているタブの番号, 名前, 引数の並び) で呼ぶ。そのタブの CompareApi を持つ
AiPaneApi を呼び出しごとに作って渡す。番号の無いまま状態や送信のメソッドを呼んでも断る(送る瞬間の今のタブで
決め直さない。見えている対象に送る)。

窓は WebSession.open_ai_pane が開き、_attach で渡す。閉じたあとの処理(右の面に戻す)は、窓の closed の知らせから session が行う。
"""

import functools
from collections.abc import Callable
from typing import Any

from driftpilot.gui_web.bridge import Api, _failure, _guarded
from driftpilot.gui_web.compare_api import PANE_AI, CompareApi
from driftpilot.gui_web.compare_tabs_api import CompareTabsApi
from driftpilot.messages import gui_web_call_failed


def _one_tab(method: Callable[..., dict[str, Any]]) -> Callable[..., dict[str, Any]]:
    """タブの番号が要るメソッド。タブの入口につないだ AiPaneApi から、番号の無いまま呼んだら断る。"""

    @functools.wraps(method)
    def call(self: "AiPaneApi", *args: Any) -> dict[str, Any]:
        if self._compare is None:
            return _failure(gui_web_call_failed())
        return method(self, *args)

    return call


class AiPaneApi(Api):
    """AI の窓から呼べるメソッド(window.pywebview.api.<名前>)。REQ-103 の app_info・messages も使える。"""

    def __init__(self, compare: "CompareApi | CompareTabsApi") -> None:
        self._host = compare if isinstance(compare, CompareTabsApi) else None
        self._compare: Any = None if self._host is not None else compare
        self._window: Any = None

    def _attach(self, window: Any) -> None:
        """pywebview の窓(「閉じる」に使う)。WebSession.open_ai_pane が渡す。"""
        self._window = window

    # --- 画面から呼ぶメソッド ---

    def tabs(self) -> dict[str, Any]:
        """比較の窓のタブの一覧と今のタブ。タブに分かれていなければ tabs は None。"""
        if self._host is None:
            return {"ok": True, "tabs": None}
        return self._host.tabs()

    def tab_call(self, number: Any, name: Any, args: Any) -> dict[str, Any]:
        """タブ number に対して、この窓の公開のメソッド name を引数の並び args で呼ぶ。"""
        return _guarded(self._tab_call, number, name, args)

    @_one_tab
    def state(self) -> dict[str, Any]:
        """今の状態(AI の窓向けの view)。読むだけ。"""
        return self._compare._call(self._compare._state_for, PANE_AI)

    @_one_tab
    def ai_result(self) -> dict[str, Any]:
        """結果の番号と AI の答え(llm・llm_blocks・llm_copy)だけ。結果の行は入れない。"""
        return self._compare._call_as(PANE_AI, self._compare._ai_result)

    @_one_tab
    def send_llm(self, instruction: Any = "") -> dict[str, Any]:
        """「定型の質問で解析」(比較の窓の send_llm と同じ。確かめと送信前の確認も同じ。空でない文を渡すと送らない)。"""
        return self._with_form(self._compare._send_llm, instruction)

    @_one_tab
    def prompt_text(self) -> dict[str, Any]:
        """「定型の質問を入れる」(比較の窓の prompt_text と同じ。本文を返すだけで送らない。読むだけなので、もう一方の窓へ知らせない。REQ-410)。"""
        compare = self._compare
        return compare._call_as(PANE_AI, compare._prompt_text, compare._form_copy())

    @_one_tab
    def send_prompt(self, text: Any) -> dict[str, Any]:
        """欄の文に {{diff}} があるときの送信(比較の窓の send_prompt と同じ。確かめと送信前の確認も同じ。REQ-410)。"""
        return self._with_form(self._compare._send_prompt, text)

    @_one_tab
    def ask_shown(self, question: Any, confirm: Any = None) -> dict[str, Any]:
        """「表示中の差分に質問」(比較の窓の ask_shown と同じ。今表示している差分は比較の窓の画面が知らせた値を使う。REQ-312)。

        会話があるときは今の会話に差分を足して続ける(REQ-434)。送り先が変わっていれば confirm を返し、「はい」で番号を付けて呼び直す。
        """
        return self._with_form(self._compare._ask_shown, question, confirm)

    @_one_tab
    def clear_shown_row(self) -> dict[str, Any]:
        """質問の対象の「×」(比較の窓の clear_shown_row と同じ。1 行だけの対象を外す。REQ-434 §6.8)。"""
        return self._with_form(self._compare._clear_shown_row)

    @_one_tab
    def ask_follow_up(self, question: Any, confirm: Any = None) -> dict[str, Any]:
        """「質問する」(比較の窓の ask_follow_up と同じ)。送り先が変わっていれば confirm を返し、「はい」で番号を付けて呼び直す。"""
        return self._with_form(self._compare._ask_follow_up, question, confirm)

    @_one_tab
    def use_ai_profile(self, index: Any, label: Any) -> dict[str, Any]:
        """「AI プロファイル」を選んだとき(比較の窓と同じく使用中を変える)。"""
        return self._with_form(self._compare._use_profile, index, label, "llm")

    @_one_tab
    def use_prompt_profile(self, index: Any, label: Any) -> dict[str, Any]:
        """「プロンプト」を選んだとき(比較の窓と同じく使用中を変える)。"""
        return self._with_form(self._compare._use_profile, index, label, "prompt")

    @_one_tab
    def answer_preview(self, yes: Any, instructions: Any = None, number: Any = None) -> dict[str, Any]:
        """送信前の確認の答え。「送信する」(yes が真)のときだけ送る。

        instructions は指示の欄を直したときだけ渡す、指示の部分の文の並び(REQ-266。直さなければ None)。
        number は答えた確認の番号(view.preview.id。比較の窓と同じく、待っている確認と違えば送らない)。
        """
        return self._with_form(self._compare._answer_preview, yes, instructions, number)

    @_one_tab
    def attach_files(self) -> dict[str, Any]:
        """「添付…」(比較の窓の attach_files と同じ。AI の窓のファイルのダイアログで複数を選ぶ。REQ-412)。一覧は比較の窓と同じ 1 つ。"""
        return self._with_form(self._compare._attach_files)

    @_one_tab
    def remove_attachment(self, attachment_id: Any) -> dict[str, Any]:
        """添付の一覧の × で 1 件外す(比較の窓の remove_attachment と同じ。どちらの窓で外しても両方から消える。REQ-412)。"""
        return self._with_form(self._compare._remove_attachment, attachment_id)

    @_one_tab
    def set_attachment_pages(self, attachment_id: Any, text: Any) -> dict[str, Any]:
        """「送るページ」の欄の値を入れる(比較の窓の set_attachment_pages と同じ。一覧は比較の窓と同じ 1 つ。REQ-438)。"""
        return self._with_form(self._compare._set_attachment_pages, attachment_id, text)

    @_one_tab
    def cancel(self) -> dict[str, Any]:
        """「中止」(比較の窓と同じ。送った要求は止められないので、届いた答えを捨てる)。"""
        return self._compare._call_as(PANE_AI, self._compare._cancel)

    @_one_tab
    def set_others_open(self, opened: Any) -> dict[str, Any]:
        """「ほかのタブも送る ▾」の開け閉め(比較の窓と同じ。REQ-449)。"""
        return self._with_form(self._compare._set_others_open, opened)

    @_one_tab
    def set_other_tab(self, number: Any, checked: Any) -> dict[str, Any]:
        """「ほかのタブも送る」のタブのチェック(比較の窓と同じ。REQ-449)。"""
        return self._with_form(self._compare._set_other, number, checked, False)

    @_one_tab
    def set_other_full(self, number: Any, checked: Any) -> dict[str, Any]:
        """「ほかのタブも送る」の「全文も送る」(比較の窓と同じ。REQ-449)。"""
        return self._with_form(self._compare._set_other, number, checked, True)

    @_one_tab
    def set_full_text(self, checked: Any) -> dict[str, Any]:
        """「差分＋全文を送る」を変えたとき(比較の窓と同じ)。"""
        return self._with_form(self._compare._set_full_text, checked)

    @_one_tab
    def set_send_masked(self, checked: Any) -> dict[str, Any]:
        """「秘密語を伏せて送る」を変えたとき(比較の窓と同じ。ADR-0270 決定2)。"""
        return self._with_form(self._compare._set_send_masked, checked)

    def close(self) -> dict[str, Any]:
        """この窓を閉じる。比較の窓の右の面に戻す処理は、窓の closed の知らせから行う。"""
        if self._compare is None:
            if self._window is not None:
                self._window.destroy()
            return {"ok": True}
        return self._compare._call_as(PANE_AI, self._close)

    # --- 音声入力(ADR-0233 / REQ-341。状態は比較の窓の hub が持つ。compare.changed は送らない) ---

    @_one_tab
    def voice_state(self) -> dict[str, Any]:
        """音声入力のボタンの状態(比較の窓と共用の 1 つ)。読むだけ。"""
        return _guarded(self._compare._voice_state)

    @_one_tab
    def voice_press(self, action: Any) -> dict[str, Any]:
        """マイクのボタンを押した・離した(action は "toggle"・"down"・"up")。押した面は AI の窓。文字は、この窓の入力欄に入る。"""
        return _guarded(self._compare._voice_press, action, PANE_AI)

    @_one_tab
    def voice_cancel(self) -> dict[str, Any]:
        """録音中の取り消し(Esc)。"""
        return _guarded(self._compare._voice_cancel)

    # --- 中で使う ---

    def _tab_call(self, number: Any, name: Any, args: Any) -> dict[str, Any]:
        host = self._host
        compare = None if host is None else host._tab_api(number)
        if host is None or compare is None or not isinstance(name, str) or name not in _TAB_METHODS or not isinstance(args, list):
            return _failure(gui_web_call_failed())
        pane = AiPaneApi(compare)
        pane._window = self._window
        try:
            return _TAB_METHODS[name](pane, *args)
        finally:
            host._refresh(number)

    def _with_form(self, func: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
        """form を付けて CompareApi の処理を AI の窓として呼ぶ。form は呼ぶ直前に CompareApi の最後の値を写す。"""
        compare = self._compare
        return compare._call_as(PANE_AI, lambda: func(compare._form_copy(), *args))

    def _close(self) -> dict[str, Any]:
        result = self._compare._state_for(PANE_AI)
        window = self._window
        if window is not None:
            window.destroy()
        return result


# tab_call で呼べる名前(この窓の公開のメソッドだけ。画面から来た文字で属性をたどらない)
_TAB_METHODS: dict[str, Callable[..., dict[str, Any]]] = {
    name: value for name in dir(AiPaneApi) if not name.startswith("_") and callable(value := getattr(AiPaneApi, name))
}
del _TAB_METHODS["tabs"], _TAB_METHODS["tab_call"]
