"""複数の機器が入ったログを、機器ごとのファイルに分けて書き出す(ADR-0194 決定4。REQ-267 §4)。

書くのは、比べたときの文だけ(元のファイルは開かない)。選んだフォルダーの下に新しいフォルダー
`driftpilot-split-<YYYYMMDD-HHMMSS>`(同じ名前があれば `-2`・`-3`)を作り、その中の `before`・`after` に
`<hostname>.log` を書く。UTF-8(BOM なし)・改行はそのまま・上書きしない。書けなかったときは、途中まで書いたものを消さずに止める。
"""

import os
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path

from driftpilot.messages import device_split_failed
from driftpilot.segmentation import DeviceText, device_filenames, split_by_device

FOLDER_PREFIX = "driftpilot-split-"
BEFORE_DIR = "before"
AFTER_DIR = "after"
_MAX_SUFFIX = 1000
# 機器ごとのファイル名の長さの上限(拡張子と連番を含めた UTF-8 のバイト数)。多くのファイルシステムの 255 バイトに余裕を持たせる
MAX_NAME_BYTES = 200
_LOG_SUFFIX = ".log"


@dataclass(frozen=True)
class DeviceSplitWritten:
    """書いた場所と台数。before_dir・after_dir は、機器ごとのファイルを書いたフォルダー。"""

    folder: Path
    before_dir: Path
    after_dir: Path
    before_count: int
    after_count: int


class DeviceSplitError(Exception):
    """書けなかった。folder は途中まで書いたフォルダー(消さない)。"""

    def __init__(self, reason: str, folder: Path | None) -> None:
        super().__init__(device_split_failed(reason, folder))
        self.reason = reason
        self.folder = folder


def _new_folder(parent: Path, now: datetime) -> Path:
    base = f"{FOLDER_PREFIX}{now:%Y%m%d-%H%M%S}"
    for n in range(1, _MAX_SUFFIX + 1):
        folder = parent / (base if n == 1 else f"{base}-{n}")
        try:
            folder.mkdir(exist_ok=False)
        except FileExistsError:
            continue
        return folder
    raise FileExistsError(base)


def _cut_utf8(text: str, limit: int) -> str:
    """text を UTF-8 で limit バイト以内に切る(文字の途中では切らない)。"""
    return text.encode("utf-8")[:limit].decode("utf-8", errors="ignore")


def _limit_names(names: dict[str, str]) -> dict[str, str]:
    """長すぎるファイル名を MAX_NAME_BYTES 以内に切る。切って重なれば `-2`・`-3` を付ける(大文字・小文字は区別しない)。"""
    taken = {name.casefold() for name in names.values() if len(name.encode("utf-8")) <= MAX_NAME_BYTES}
    limited: dict[str, str] = {}
    for hostname, name in names.items():
        if len(name.encode("utf-8")) <= MAX_NAME_BYTES:
            limited[hostname] = name
            continue
        stem = name[: -len(_LOG_SUFFIX)] if name.endswith(_LOG_SUFFIX) else name
        n = 1
        while True:
            tail = _LOG_SUFFIX if n == 1 else f"-{n}{_LOG_SUFFIX}"
            cut = _cut_utf8(stem, MAX_NAME_BYTES - len(tail.encode("utf-8"))).rstrip(". ")
            candidate = f"{cut or '_'}{tail}"
            if candidate.casefold() not in taken:
                break
            n += 1
        taken.add(candidate.casefold())
        limited[hostname] = candidate
    return limited


def _write_side(folder: Path, devices: tuple[DeviceText, ...], names: dict[str, str]) -> None:
    folder.mkdir(exist_ok=False)
    for device in devices:
        # 上書きしない("x")。BOM なしの UTF-8、改行はそのまま
        with open(folder / names[device.hostname], "x", encoding="utf-8", newline="") as handle:
            handle.write(device.text)


def write_device_split(
    before_text: str,
    after_text: str,
    parent: str | os.PathLike[str],
    now: datetime | None = None,
) -> DeviceSplitWritten:
    """before_text・after_text を機器ごとに分けて、parent の下の新しいフォルダーに書く。書けなければ DeviceSplitError。"""
    parent = Path(parent)
    before = split_by_device(before_text)
    after = split_by_device(after_text)
    names = _limit_names(device_filenames([d.hostname for d in before], [d.hostname for d in after]))
    folder: Path | None = None
    try:
        folder = _new_folder(parent, now or datetime.now())
        before_dir = folder / BEFORE_DIR
        after_dir = folder / AFTER_DIR
        _write_side(before_dir, before, names)
        _write_side(after_dir, after, names)
    except OSError as exc:
        raise DeviceSplitError(exc.strerror or str(exc), folder) from exc
    return DeviceSplitWritten(folder, before_dir, after_dir, len(before), len(after))


@dataclass(frozen=True)
class DeviceSplitSingleWritten:
    """1 つの文を分けて書いた場所と台数(ログを見る窓の書き出し。before・after は作らない)。"""

    folder: Path
    count: int


def write_device_split_single(
    text: str,
    parent: str | os.PathLike[str],
    now: datetime | None = None,
) -> DeviceSplitSingleWritten:
    """text を機器ごとに分けて、parent の下の新しいフォルダーの直下に `<hostname>.log` で書く(ADR-0248 決定2 / REQ-377 §5)。

    フォルダー名・ファイル名の決まり・上書きしない・UTF-8(BOM なし)・改行はそのまま・途中で書けなくなったら残して止める、は
    write_device_split と同じ。比べるのではないので before・after のフォルダーは作らない。書けなければ DeviceSplitError。
    """
    parent = Path(parent)
    devices = split_by_device(text)
    names = _limit_names(device_filenames([d.hostname for d in devices]))
    folder: Path | None = None
    try:
        folder = _new_folder(parent, now or datetime.now())
        for device in devices:
            # 上書きしない("x")。BOM なしの UTF-8、改行はそのまま
            with open(folder / names[device.hostname], "x", encoding="utf-8", newline="") as handle:
                handle.write(device.text)
    except OSError as exc:
        raise DeviceSplitError(exc.strerror or str(exc), folder) from exc
    return DeviceSplitSingleWritten(folder, len(devices))
