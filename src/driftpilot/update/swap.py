"""入れ替えの途中経過の記録(swap.json)と、OS に頼る小さな操作(2026-12-16。途中で落ちても起動できる形を残す)。

入れ替える側(apply.py)は、新しい中身を同じボリュームの一時の名前(入れる前の置き場)に全部写して確かめてから、
名前の変更だけで入れ替える。その間の進み具合を、ここの記録に書く。

- 記録の場所: Windows は <場所>\\_update\\swap.json、Mac は準備の場所(~/Library/Caches/DriftPilot/update/)の swap.json
- 書き方: 一時ファイル(swap.json.tmp)に書いて fsync し、os.replace で置き換える(途中で切れた記録を残さない)
- 段(phase): copying(写している) → committing(写し終えて確かめた。名前の変更で入れ替えている) → committed(入れ替えた)
  → done(控えを消している)。元に戻すときは rolling-back
- 入れる前の置き場: Windows は <場所>\\_update\\incoming-<新しい版>\\、Mac は .app の隣の .DriftPilot-<新しい版>-incoming.app

このファイルは標準のモジュールと check.py の決まった名前だけを読む(起動のときに記録の有無を見るため。軽く保つ)。
記録の中身の確かめと、進める・戻す処理は apply.py にある。
"""

import json
import os
import re
import shutil
import sys
import tempfile
from pathlib import Path
from typing import Any

from driftpilot.update.check import INSTALL_WINDOWS_ZIP

SWAP_JOURNAL = "swap.json"
JOURNAL_FORMAT = 1
JOURNAL_MAX_BYTES = 256 * 1024
PHASE_COPYING = "copying"
PHASE_COMMITTING = "committing"
PHASE_COMMITTED = "committed"
PHASE_DONE = "done"
PHASE_ROLLING_BACK = "rolling-back"
PHASES = (PHASE_COPYING, PHASE_COMMITTING, PHASE_COMMITTED, PHASE_DONE, PHASE_ROLLING_BACK)
FINISHED_PHASES = (PHASE_COMMITTED, PHASE_DONE)  # 新しい版が丸ごと置かれた(入れ替えが済んだ)
FORWARD_PHASES = (PHASE_COMMITTING, PHASE_COMMITTED, PHASE_DONE)  # 新しい側を写し終えて確かめ済み(進める)
BROKEN = "broken"  # 記録が読めない(途中で切れた JSON など)

# 始める前の空きの確かめ: 新しい中身の大きさに、この余りを足した空きが要る
SPACE_MARGIN_BYTES = 32 * 1024 * 1024

WINDOWS_INCOMING_DIR = re.compile(r"incoming-(\d+\.\d+\.\d+)")
MAC_INCOMING_APP = re.compile(r"\.DriftPilot-(\d+\.\d+\.\d+)-incoming\.app")
WINDOWS_BACKUP_ANY = re.compile(r"backup-(\d+\.\d+\.\d+)|backup-keep-(\d+\.\d+\.\d+)-\d+(?:-\d+)?")
MAC_BACKUP_ANY = re.compile(r"\.DriftPilot-(\d+\.\d+\.\d+)-backup(?:-keep-\d+(?:-\d+)?)?\.app")

STATE_NONE = "none"
STATE_FINISHED = "finished"
STATE_IN_PROGRESS = "in-progress"


def incoming_path(kind: str, target: Path, root: Path, to_version: str) -> Path:
    """入れる前の置き場(Windows はフォルダー、Mac は .app)。どちらも入れ替える場所と同じボリューム。"""
    if kind == INSTALL_WINDOWS_ZIP:
        return Path(root) / f"incoming-{to_version}"
    return Path(target).parent / f".DriftPilot-{to_version}-incoming.app"


def backup_path(kind: str, target: Path, root: Path, name: str) -> Path:
    """控えの場所(Windows は _update の中のフォルダー、Mac は .app の隣)。"""
    if kind == INSTALL_WINDOWS_ZIP:
        return Path(root) / name
    return Path(target).parent / name


def backup_name_ok(kind: str, name: Any, from_version: str) -> bool:
    """記録に書かれた控えの名前が、決まった形(元の版の控え・戻せなかった控え)か。"""
    if not isinstance(name, str):
        return False
    pattern = WINDOWS_BACKUP_ANY if kind == INSTALL_WINDOWS_ZIP else MAC_BACKUP_ANY
    found = pattern.fullmatch(name)
    if found is None:
        return False
    return from_version in [group for group in found.groups() if group]


def _fsync_dir(path: Path) -> None:
    """フォルダーの項目(名前の変更・置き換え)を書き出す。Windows はできないので何もしない。"""
    if os.name == "nt":
        return
    try:
        fd = os.open(path, os.O_RDONLY)
    except OSError:
        return
    try:
        os.fsync(fd)
    except OSError:
        pass
    finally:
        os.close(fd)


def write_journal(path: Path, data: bytes) -> None:
    """記録を一時ファイルに書いて fsync し、os.replace で置き換える。"""
    path = Path(path)
    temp = path.with_name(path.name + ".tmp")
    with open(temp, "wb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temp, path)
    _fsync_dir(path.parent)


def remove_journal(path: Path) -> None:
    """記録を消す(無ければ何もしない)。"""
    path = Path(path)
    try:
        path.unlink()
    except FileNotFoundError:
        return
    _fsync_dir(path.parent)


def journal_bytes(body: dict) -> bytes:
    return (json.dumps(body, ensure_ascii=False, indent=1, sort_keys=True) + "\n").encode("utf-8")


def read_journal(path: Path) -> dict | str | None:
    """記録を読む。無ければ None、読めない・形が違えば BROKEN、読めれば中身(形・段だけ確かめた辞書)。"""
    path = Path(path)
    try:
        if not path.exists() and not path.is_symlink():
            return None
        if path.is_symlink() or not path.is_file():
            return BROKEN
        with open(path, "rb") as stream:
            data = stream.read(JOURNAL_MAX_BYTES + 1)
    except OSError:
        return BROKEN
    if len(data) > JOURNAL_MAX_BYTES:
        return BROKEN
    try:
        body = json.loads(data.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return BROKEN
    if not isinstance(body, dict) or body.get("format") != JOURNAL_FORMAT or body.get("phase") not in PHASES:
        return BROKEN
    return body


def journal_state(path: Path) -> str:
    """掃除のための記録の状態。none(無い)・finished(入れ替えが済んだ)・in-progress(途中か、読めない)。"""
    body = read_journal(path)
    if body is None:
        return STATE_NONE
    if isinstance(body, dict) and body.get("phase") in FINISHED_PHASES:
        return STATE_FINISHED
    return STATE_IN_PROGRESS


def sync_tree(root: Path) -> None:
    """写した中身をディスクに書き出す(電源が落ちても、確かめ済みの記録の後に中身が欠けないように)。

    ファイルごとに fsync する(Windows の fsync は FlushFileBuffers で、書ける開き方が要る)。Mac は最後に F_FULLFSYNC を
    1 回呼んで、ディスクの中の溜めも書き出す。開けない・書き出せないファイルは飛ばす(誤りにしない)。
    """
    root = Path(root)
    files: list[Path] = []
    dirs: list[Path] = []
    if root.is_symlink():
        return
    if root.is_dir():
        for dirpath, _dirnames, filenames in os.walk(root):
            dirs.append(Path(dirpath))
            files.extend(Path(dirpath) / name for name in filenames)
    elif root.is_file():
        files.append(root)
    flags = (os.O_RDWR if os.name == "nt" else os.O_RDONLY) | getattr(os, "O_BINARY", 0)
    for path in files:
        if path.is_symlink():
            continue
        try:
            fd = os.open(path, flags)
        except OSError:
            continue
        try:
            os.fsync(fd)
        except OSError:
            pass
        finally:
            os.close(fd)
    for folder in dirs:
        _fsync_dir(folder)
    if sys.platform == "darwin":
        try:
            import fcntl

            fd = os.open(root if root.is_dir() else root.parent, os.O_RDONLY)
            try:
                fcntl.fcntl(fd, fcntl.F_FULLFSYNC)
            finally:
                os.close(fd)
        except (OSError, AttributeError, ImportError):
            pass


def tree_size(root: Path) -> int:
    """フォルダー(またはファイル)の中のファイルの大きさの合計。リンクはたどらない。読めない物は数えない。"""
    root = Path(root)
    if root.is_symlink():
        return 0
    if root.is_file():
        return root.stat().st_size
    total = 0
    for dirpath, _dirnames, filenames in os.walk(root):
        for name in filenames:
            try:
                info = os.lstat(os.path.join(dirpath, name))
            except OSError:
                continue
            if not os.path.islink(os.path.join(dirpath, name)):
                total += info.st_size
    return total


def free_bytes(path: Path) -> int:
    """path のあるボリュームの空き(バイト)。"""
    return shutil.disk_usage(path).free


def probe_writable(folder: Path) -> None:
    """folder に試しのファイルを作って消す。書けなければ OSError。"""
    with tempfile.NamedTemporaryFile(prefix=".driftpilot-probe-", dir=folder):
        pass
