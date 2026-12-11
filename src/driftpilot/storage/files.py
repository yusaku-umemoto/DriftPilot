"""新しいファイルの書き出しの口(上書きしない・権限 0600・途中で失敗しても書きかけを残さない)。

記録(伏せない config と AI の答え)・伏せない出力・result.json は他のユーザーに読まれたくないので、
umask に任せず 0600 で作る(POSIX だけ効く。Windows では mode は無視される)。
ほかの層(batch_io・cli)から使えるよう、storage の中で他のモジュールを読み込まない。
"""

import errno
import io
import os
import secrets
from collections.abc import Callable
from pathlib import Path
from typing import IO, Any

PRIVATE_MODE = 0o600
_BINARY = getattr(os, "O_BINARY", 0)
_CREATE_NEW = os.O_WRONLY | os.O_CREAT | os.O_EXCL | _BINARY


def open_new_private(path: str | os.PathLike[str], mode: str = "wb", **kwargs: Any) -> IO[Any]:
    """新しいファイルを排他作成(既にあれば FileExistsError)・0600 で開く。mode は "w" か "wb"(encoding・newline は kwargs)。"""
    fd = os.open(path, _CREATE_NEW, PRIVATE_MODE)
    try:
        return os.fdopen(fd, mode, **kwargs)
    except BaseException:
        os.close(fd)
        raise


def write_new_atomic(target: str | os.PathLike[str], fill: Callable[[Any], None], *, text: bool = False) -> Path:
    """同じフォルダーの一時ファイル(0600)に全部書き、fsync してから、上書きしない形で target に置く。

    fill(fh) が書く。text なら UTF-8・`\\n` の文字列の口、そうでなければバイト列の口。
    既にあれば FileExistsError、フォルダが無ければ FileNotFoundError(どちらも OSError)。
    孤立サロゲートなど UTF-8 にできない文字があれば UnicodeEncodeError。失敗したら一時ファイルを消す。
    """
    path = Path(target)
    if os.path.lexists(path):
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path))
    tmp = path.with_name(f".{path.name}.{secrets.token_hex(6)}.tmp")
    try:
        with open_new_private(tmp, "wb") as raw:
            if text:
                wrapper = io.TextIOWrapper(raw, encoding="utf-8", newline="\n")
                try:
                    fill(wrapper)
                    wrapper.flush()
                finally:
                    wrapper.detach()
            else:
                fill(raw)
            raw.flush()
            os.fsync(raw.fileno())
        _publish(tmp, path)
    except BaseException:
        try:
            tmp.unlink()
        except OSError:
            pass
        raise
    return path


def _publish(tmp: Path, path: Path) -> None:
    """tmp を path に置く。POSIX は os.link(既にあれば FileExistsError)→ tmp を消す。使えなければ確かめてから os.replace。"""
    try:
        os.link(tmp, path)
    except FileExistsError:
        raise
    except (OSError, NotImplementedError, AttributeError):  # ハードリンクを使えないファイルシステム
        if os.path.lexists(path):
            raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(path)) from None
        os.replace(tmp, path)
        return
    try:
        tmp.unlink()
    except OSError:  # 置くのは済んでいる。一時ファイルが残るだけ
        pass
