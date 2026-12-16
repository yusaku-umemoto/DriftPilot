"""配る物に付ける THIRD_PARTY_LICENSES.txt を書く（pip-licenses の代わり）。

pip-licenses --with-license-file は、*.dist-info/licenses/ の下の本文を読めず、本文の欄が UNKNOWN になった。
ここでは importlib.metadata で各部品の名前・版・ライセンス名・ライセンスのファイルの全文を集める。
本文は、次の順で探す。
  1. dist-info の中の LICENSE*・LICENCE*・COPYING*・NOTICE*・AUTHORS*、licenses/ の下の全部（複数あれば全部）
  2. METADATA の License 欄が全文のとき（複数行か 200 文字より長い）、その文
  3. packaging/licenses/<名前>.txt（手元の他の dist-info から写した物。名前は小文字・区切りは -）
どれも無い部品は、名前を並べて終了コード 1 で終わる（UNKNOWN のまま配らない）。
METADATA のライセンス名だけで通す部品は METADATA_ONLY に、理由つきで明示する（既定は空）。

使い方:
    python packaging/third_party_licenses.py                    # 標準出力へ（UTF-8）
    python packaging/third_party_licenses.py --output FILE
    python packaging/third_party_licenses.py --verify FILE      # UNKNOWN が無い・部品の数が合う
"""

import importlib.metadata as md
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LICENSES_DIR = HERE / "licenses"
sys.path.insert(0, str(HERE))

from runtime_packages import runtime_packages  # noqa: E402

# METADATA のライセンス名だけで通す部品: {名前（小文字・区切りは -）: 理由}。入れるかは設計側が決める
METADATA_ONLY: dict[str, str] = {}
# METADATA にライセンス名がどこにも無い部品の名前: {名前（小文字・区切りは -）: 名前}。同梱の本文を人が読んで決めた物だけ書く。
# METADATA に名前があるとき（版が上がって書かれたときも）は METADATA を使う
LICENSE_NAMES: dict[str, str] = {
    "clr-loader": "MIT",  # 0.3.1。本文（dist-info/licenses/LICENSE）は MIT License。Windows だけの部品（2026-12-17）
}
# 一覧の License: の行の下に 1 行足す注: {名前（小文字・区切りは -）: 注}。表記と同梱の文が食い違う部品などに使う
NOTES: dict[str, str] = {
    "proxy-tools": "Note: the package metadata says MIT, but the upstream LICENSE.txt (reproduced below, from "
    "github.com/jtushman/proxy_tools) is a 2-clause BSD license.",
}

HEADER = "### PACKAGE: "
NOTE = "(ライセンスの文は付属していない。METADATA のライセンス名のみ"
_FILE_NAME = re.compile(r"^(LICEN[CS]E|COPYING|NOTICE|AUTHORS)", re.IGNORECASE)


def normalize(name: str) -> str:
    return re.sub(r"[-_.]+", "-", name).lower()


def _license_name(meta) -> str:
    expression = (meta.get("License-Expression") or "").strip()
    if expression:
        return expression
    text = (meta.get("License") or "").strip()
    if text and "\n" not in text and len(text) <= 100:
        return text
    names = [c.split("::")[-1].strip() for c in meta.get_all("Classifier", []) if c.startswith("License ::")]
    names = [n for n in names if n != "OSI Approved"]
    return ", ".join(names) if names else LICENSE_NAMES.get(normalize(meta.get("Name") or ""), "UNKNOWN")


def _license_files(dist) -> list[tuple[str, str]]:
    found = []
    for f in dist.files or []:
        parts = f.parts
        if not parts or not parts[0].endswith((".dist-info", ".egg-info")) or len(parts) < 2:
            continue
        inner = parts[1:]
        if "licenses" in inner[:-1] or (len(inner) == 1 and _FILE_NAME.match(inner[0])):
            path = Path(str(dist.locate_file(f)))
            if path.is_file():
                found.append(("/".join(inner), path.read_text(encoding="utf-8", errors="replace").strip()))
    return sorted(found)


def collect(dist) -> dict:
    """1 部品の {name, version, license, texts: [(出どころ, 全文)], metadata_only}。texts が空なら本文なし。"""
    meta = dist.metadata
    name = meta["Name"]
    texts = _license_files(dist)
    field = (meta.get("License") or "").strip()
    if not texts and ("\n" in field or len(field) > 200):
        texts = [("METADATA License", field)]
    if not texts:
        fallback = LICENSES_DIR / f"{normalize(name)}.txt"
        if fallback.is_file():
            texts = [(f"packaging/licenses/{fallback.name}", fallback.read_text(encoding="utf-8").strip())]
    return {
        "name": name, "version": dist.version, "license": _license_name(meta), "texts": texts,
        "metadata_only": normalize(name) in METADATA_ONLY,
    }


def missing(entries: list[dict]) -> list[str]:
    return [e["name"] for e in entries
            if not e["texts"] and not (e["metadata_only"] and e["license"] != "UNKNOWN")]


def render(entries: list[dict]) -> str:
    bar = "=" * 72
    blocks = []
    for e in entries:
        lines = [bar, f"{HEADER}{e['name']} {e['version']}", f"License: {e['license']}"]
        if normalize(e["name"]) in NOTES:
            lines.append(NOTES[normalize(e["name"])])
        lines.append(bar)
        if e["texts"]:
            for label, text in e["texts"]:
                lines += [f"[{label}]", text, ""]
        else:
            lines += [f"{NOTE}: {METADATA_ONLY[normalize(e['name'])]})", ""]
        blocks.append("\n".join(lines))
    return "\n".join(blocks) + "\n"


def build(names: list[str] | None = None) -> str:
    """文を返す。本文が取れない部品があれば SystemExit(1)。"""
    names = runtime_packages() if names is None else names
    entries = [collect(md.distribution(n)) for n in names]
    bad = missing(entries)
    if bad:
        print("ライセンスの本文が取れない部品: " + " ".join(bad), file=sys.stderr)
        raise SystemExit(1)
    return render(entries)


def verify(text: str, expected: int) -> list[str]:
    """(a) License: UNKNOWN の行が無い (b) 各部品の見出しの後に本文の塊か METADATA_ONLY の注がある (c) 部品の数が合う。"""
    problems = []
    lines = text.splitlines()
    if any(line.strip() == "License: UNKNOWN" for line in lines):
        problems.append("License: UNKNOWN の部品がある")
    heads = [i for i, line in enumerate(lines) if line.startswith(HEADER)]
    if len(heads) != expected:
        problems.append(f"部品の数が合わない（一覧 {len(heads)}・依存 {expected}）")
    for n, i in enumerate(heads):
        block = lines[i + 1:(heads[n + 1] if n + 1 < len(heads) else len(lines))]
        if not any(l.startswith("[") and l.endswith("]") or l.startswith(NOTE) for l in block):
            problems.append(f"本文が無い部品: {lines[i][len(HEADER):]}")
    return problems


def main(argv: list[str]) -> int:
    if len(argv) >= 2 and argv[0] == "--verify":
        problems = verify(Path(argv[1]).read_text(encoding="utf-8"), len(runtime_packages()))
        for p in problems:
            print(f"THIRD_PARTY_LICENSES.txt: {p}", file=sys.stderr)
        return 1 if problems else 0
    text = build()
    if len(argv) >= 2 and argv[0] == "--output":
        Path(argv[1]).write_text(text, encoding="utf-8", newline="\n")
    else:
        sys.stdout.reconfigure(encoding="utf-8", newline="\n")
        sys.stdout.write(text)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
