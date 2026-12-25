"""Python と画面のやりとりの形(ADR-0074 決定3 / REQ-103 §4)。REQ-104 以降はここに足していく。

- 画面から Python: create_window の js_api に渡す Api のメソッドだけ。返すのは JSON にできる値だけで、
  成功は {"ok": true, ...}、失敗は {"ok": false, "message": <messages.py の文>}。例外の文面・値は画面に出さない
- Python から画面: notify(window, event) で window.driftpilot.receive(event) を呼ぶ形だけ。
  event は {"type": <種類>, ...}。式は json.dumps で逃がした値を埋めるだけで、文字を組み立てない

pywebview は読まない(画面を開かずにテストする)。表示部品の名前は、読み込み済みの webview からだけ取る。
pywebview は js_api の _ で始まらない属性をたどって画面に出すので、内部の属性とメソッドは _ で始める。
ただし pywebview 6.2.1 は、画面からの呼び出しの名前の _ を確かめず、点でつないだ名前もたどる(util.js_bridge_call)。
そこで窓に渡す js_api は、public_api で公開のメソッドだけを持つ入れ物に包む(create_window_with_public_api)。
"""

import inspect
import json
import platform
import sys
import types
from collections.abc import Callable
from typing import Any

from driftpilot import __version__
from driftpilot.messages import GUI_WEB_TEXTS, gui_web_call_failed, gui_web_unknown_text

# 画面の側で知らせを受ける、決まった1つの関数(static/js/bridge.js が定義する)
RECEIVER = "window.driftpilot.receive"


def _failure(message: str) -> dict[str, Any]:
    return {"ok": False, "message": message}


def _guarded(func: Callable[..., dict[str, Any]], *args: Any) -> dict[str, Any]:
    """js_api の1つの呼び出し。想定外の例外は受け止めて、文面を出さない失敗の形にする。"""
    try:
        return func(*args)
    except Exception:  # noqa: BLE001 - どの例外も画面には同じ文で返す(例外の文面・値を出さない)
        return _failure(gui_web_call_failed())


def _renderer() -> str:
    """表示部品の名前(edgechromium・wkwebview など)。webview がまだ読まれていない・決まっていなければ空。"""
    webview = sys.modules.get("webview")
    name = getattr(webview, "renderer", None) if webview is not None else None
    return name if isinstance(name, str) else ""


class Api:
    """画面から呼べるメソッド(window.pywebview.api.<名前>)。"""

    def app_info(self) -> dict[str, Any]:
        """版・Python の版・表示部品の名前。見本のページの上部に出す。"""
        return _guarded(self._app_info)

    def messages(self, keys: Any) -> dict[str, Any]:
        """画面に出す文。keys は鍵の文字の list。1つでも知らない鍵があれば失敗(どれも返さない)。"""
        return _guarded(self._messages, keys)

    def _app_info(self) -> dict[str, Any]:
        return {"ok": True, "driftpilot": __version__, "python": platform.python_version(), "renderer": _renderer()}

    def _messages(self, keys: Any) -> dict[str, Any]:
        if not isinstance(keys, list) or not all(isinstance(key, str) and key in GUI_WEB_TEXTS for key in keys):
            return _failure(gui_web_unknown_text())
        return {"ok": True, "messages": {key: GUI_WEB_TEXTS[key] for key in keys}}


class PublicApi:
    """public_api が返す入れ物の元の型。属性を持たない(__slots__ が空。__dict__ も __weakref__ も無い)。"""

    __slots__ = ()


def _forwarder(name: str, target: Callable[..., Any]) -> Callable[..., Any]:
    """target(束縛メソッド)を呼ぶだけの関数。点の名前でたどっても内部へ届かない形にする。

    - target は関数の closure の中だけに持つ(__closure__ は tuple で、getattr では中身へ進めない)
    - __globals__・__builtins__ は、この関数だけの空に近い dict(モジュールの dict を見せない)
    - __wrapped__ は付けない(functools.wraps を使わない)
    """

    def make(target: Callable[..., Any]) -> Callable[..., Any]:
        def call(*args):  # type: ignore[no-untyped-def]  # 注記を付けない(__annotate__ を作らない)
            return target(*args)

        return call

    template = make(target)
    func = types.FunctionType(template.__code__, {"__builtins__": {}}, name, None, template.__closure__)
    func.__qualname__ = name
    return func


def public_api(api: Any) -> PublicApi:
    """api の公開のメソッド(_ で始まらない、メソッドか関数の属性)だけを持つ入れ物を返す。

    pywebview は dir() で関数を並べて画面にスタブを作る(util.inject_pywebview の get_functions)ので、
    入れ物でも今までどおり全部の公開メソッドが画面から呼べる。入れ物から元の api・_window などへはたどれない。
    """
    if isinstance(api, PublicApi):
        return api
    methods: dict[str, Any] = {"__slots__": ()}
    for name in dir(api):
        if name.startswith("_"):
            continue
        attr = getattr(api, name)
        if not getattr(attr, "_serializable", True):
            continue
        if inspect.ismethod(attr) or inspect.isfunction(attr):
            methods[name] = staticmethod(_forwarder(name, attr))
    return type("PublicApi", (PublicApi,), methods)()


def original_api(container: PublicApi) -> Any:
    """入れ物の元の api(テストで窓に渡した api を確かめるため)。closure の中から取る。"""
    for name in dir(container):
        if not name.startswith("_"):
            target = getattr(container, name).__closure__[0].cell_contents
            return getattr(target, "__self__", None)
    return None


def create_window_with_public_api(create_window: Callable[..., Any]) -> Callable[..., Any]:
    """create_window を包む。js_api があれば public_api で包んでから渡す(B11)。"""

    def create(*args: Any, **kwargs: Any) -> Any:
        if kwargs.get("js_api") is not None:
            kwargs["js_api"] = public_api(kwargs["js_api"])
        return create_window(*args, **kwargs)

    return create


def receive_script(event: dict[str, Any]) -> str:
    """window.driftpilot.receive(<JSON>) の式。event は "type" が文字の dict に限る。

    json.dumps の既定(ensure_ascii=True)で、引用符・改行・</script>・U+2028 なども式を壊さない形に逃がす。
    """
    if not isinstance(event, dict) or not isinstance(event.get("type"), str):
        raise ValueError("event は type が文字の dict にする")
    return f"{RECEIVER}({json.dumps(event)})"


def notify(window: Any, event: dict[str, Any]) -> Any:
    """Python から画面へ知らせる(進み具合など)。window は pywebview の Window。evaluate_js の戻り値を返す。

    window が TabWindow(比較の画面のタブ 1 つ分の窓)なら、タブの番号を付けて本物の窓へ送る。
    """
    if isinstance(window, TabWindow):
        return window._send(event)
    return window.evaluate_js(receive_script(event))


# タブの番号を付けた知らせの種類(窓のページと AI の窓が、そのタブの枠・表示へ渡す。REQ-447 §2-4)
TAB_EVENT = "tab.event"


class TabWindow:
    """本物の窓を包む、比較の画面のタブ 1 つ分の窓(REQ-447 §2-4)。CompareApi には本物の窓の代わりにこれを渡す。

    知らせ(notify)は {"type": "tab.event", "tab": 番号, "event": 元の知らせ} に包んで本物の窓へ送る。ファイルのダイアログと
    窓を閉じる操作は、本物へそのまま渡す。閉じたタブ(_closed が真)の知らせは捨てる。sent を渡すと、知らせを送るたびに
    (番号, 元の知らせ)で呼ぶ(タブの名前と印を見直すため)。
    """

    def __init__(self, window: Any, number: int, sent: Callable[[int, dict[str, Any]], None] | None = None) -> None:
        self._window = window
        self._number = number
        self._sent = sent
        self._closed = False

    def create_file_dialog(self, *args: Any, **kwargs: Any) -> Any:
        if self._closed:
            return None
        return self._window.create_file_dialog(*args, **kwargs)

    def destroy(self) -> None:
        self._window.destroy()

    def _close_tab(self) -> None:
        self._closed = True

    def _send(self, event: dict[str, Any]) -> Any:
        if self._closed:
            return None
        receive_script(event)  # 形の確かめ(type が文字の dict)
        try:
            return self._window.evaluate_js(receive_script({"type": TAB_EVENT, "tab": self._number, "event": event}))
        finally:
            if self._sent is not None:
                self._sent(self._number, event)
