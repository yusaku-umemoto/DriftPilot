// 比較の窓のページ（static/compare_tabs.html。ADR-0294 / REQ-447）。対になる Python の側は driftpilot/gui_web/compare_tabs_api.py。
//
// このページが持つのは、タブの行と枠の並びとドロップの受け皿だけ。比較の画面は枠の中（static/compare.html と js/compare.js）。
// - タブの一覧・名前・印・上限・閉じる前の確かめは Python が決める。ここは描いて、操作を渡す
// - Python からの知らせは、タブの番号（tab.event）を見て、そのタブの枠へ渡す。隠れた枠にも渡す
// - フォルダーを落としたときの確かめ（tabs.ask）と知らせ（tabs.notice）はこのページで出す。ダイアログは重ねず順に出す
// - Python がタブを替えたら（tabs.moved）、新しい今の枠にフォーカスを移す（隠れた枠に残すとキーが効かないため。REQ-448）
// - 受け取った文字は textContent と属性にだけ入れる

import { call, on } from "./bridge.js";
import { confirm, notice } from "./dialog.js";
import { text } from "./dom.js";
import { isMacPlatform } from "./find_bar.js";
import { createFrames } from "./tab_frames.js";
import { blocksDefault, createStrip, neighborId, shortcutFor } from "./tab_strip.js";
import "./drop.js"; // ファイルのドロップを印の要素へ送る（REQ-205 / ADR-0147）

const $ = (id) => document.getElementById(id);
const mac = isMacPlatform(globalThis.navigator);

let tabs = []; // Python が返したタブの一覧
let current = null; // 今のタブの番号
let revision = 0;
let closing = false; // 閉じる操作の途中（確かめを 2 つ出さない）
let dialogs = Promise.resolve(); // 出しているダイアログの列（重ねない）

// 新しい枠は、そのときの画面の色で開く（"system" は付けない）
function frameSource() {
  const theme = document.documentElement.getAttribute("data-theme");
  return theme === "light" || theme === "dark" ? `compare.html#theme=${theme}` : "compare.html";
}

const frames = createFrames({
  container: $("doc-frames"),
  cover: $("drop-cover"),
  anchor: $("drop-anchor"),
  create: () => document.createElement("iframe"),
  source: frameSource,
  title: () => $("doc-frame-title").textContent,
  call: (id, name, args) => call("tab_call", id, name, args),
  onKey,
  park: () => strip.focus(current), // 読み終わっていない枠の代わりに、このページの今のタブにフォーカスを置く
});
const strip = createStrip({ list: $("doc-tabs"), onSelect: select, onClose: closeTab });

function note(message) {
  $("doc-note").hidden = message === null || message === undefined;
  text($("doc-note"), message);
}

// タブの一覧を描く。知らせと返事の順が入れ替わっても、古い番号は捨てる
function apply(state) {
  if (state.revision < revision) {
    return;
  }
  revision = state.revision;
  tabs = state.tabs;
  current = state.current;
  frames.sync(
    tabs.map((tab) => tab.id),
    current,
  );
  strip.render(tabs, current);
}

function handle(result) {
  if (!result.ok) {
    note(result.message);
    return false;
  }
  note(null);
  apply(result);
  return true;
}

async function select(id, how) {
  if (id === current) {
    return;
  }
  if (handle(await call("select_tab", id))) {
    if (how === "key") {
      strip.focus(current); // 矢印のキーで移っている間は、フォーカスをタブに残す
    } else {
      frames.focus(current);
    }
  }
}

async function addTab() {
  if (handle(await call("add_tab"))) {
    frames.focus(current);
  }
}

// ダイアログを出す仕事 job を、前のダイアログが閉じてから動かす。job の返す値を返す
function inTurn(job) {
  const done = dialogs.then(job);
  dialogs = done.catch(() => {});
  return done;
}

// 今の枠へフォーカスを移す。このページの確かめが出ている間は動かさない
function focusCurrent() {
  if (document.querySelector("dialog") === null) {
    frames.focus(current);
  }
}

// フォルダーの組が多すぎるときの確かめ。答えは番号と一緒に Python へ返す（フォルダーの場所は Python だけが持つ）
function askFolders(ask) {
  return inTurn(async () => {
    frames.hideCover();
    const yes = await confirm(ask.title, ask.body, ask.yes, ask.no);
    const result = await call("answer_folders", ask.id, yes);
    if (!result.ok) {
      note(result.message);
    } else if (result.notice) {
      await notice(result.notice.title, result.notice.body, result.notice.ok);
    }
    if (!yes || !result.ok || result.notice) {
      focusCurrent(); // 一括比較の窓を開いたときは、フォーカスを取り戻さない
    }
  });
}

function showNotice(event) {
  return inTurn(async () => {
    frames.hideCover();
    await notice(event.title, event.body, event.ok);
    focusCurrent();
  });
}

// 「×」と ⌘W（Ctrl+W）。結果か AI の会話があれば Python が confirm を返すので、確かめて「閉じる」のときだけ呼び直す
async function closeTab(id) {
  if (closing || id === null) {
    return;
  }
  closing = true;
  try {
    let result = await call("close_tab", id, false);
    if (result.ok && result.confirm) {
      apply(result);
      const ask = result.confirm;
      if (!(await inTurn(() => confirm(ask.title, ask.body, ask.yes, ask.no)))) {
        return;
      }
      result = await call("close_tab", id, true);
    }
    if (handle(result)) {
      frames.focus(current);
    }
  } finally {
    closing = false;
  }
}

// 窓のページと全部の枠の keydown
function onKey(event) {
  if (event.key === "Escape") {
    frames.hideCover();
    return;
  }
  const action = shortcutFor(event, mac);
  if (action === null) {
    if (blocksDefault(event, mac)) {
      event.preventDefault(); // 変換中はタブを閉じないが、窓の側の ⌘W（窓を閉じる）には渡さない
    }
    return;
  }
  event.preventDefault(); // 窓の側の ⌘W（窓を閉じる）などに渡さない
  event.stopPropagation();
  if (current === null || document.querySelector("dialog") !== null) {
    return; // このページの確かめが出ている間は効かせない
  }
  if (action === "next" || action === "prev") {
    const id = neighborId(tabs, current, action === "next" ? 1 : -1);
    if (id !== null) {
      select(id, "shortcut");
    }
  } else if (!event.repeat) {
    if (action === "new") {
      addTab();
    } else {
      closeTab(current);
    }
  }
}

// data-text・data-label の鍵の文を messages.py から取って入れる（HTML には文を書かない）。
// <html lang> に入れる言語の鍵（ADR-0190。"en"・"ja"）
const PAGE_LANG = "page.lang";

async function fillTexts() {
  const elements = Array.from(document.querySelectorAll("[data-text]"));
  const labelled = Array.from(document.querySelectorAll("[data-label]"));
  const keys = Array.from(new Set([...elements.map((el) => el.dataset.text), ...labelled.map((el) => el.dataset.label)]));
  const result = await call("messages", [...keys, PAGE_LANG]);
  if (!result.ok) {
    note(result.message);
    return;
  }
  document.documentElement.lang = result.messages[PAGE_LANG];
  for (const el of elements) {
    text(el, result.messages[el.dataset.text]);
  }
  for (const el of labelled) {
    el.title = result.messages[el.dataset.label];
    el.setAttribute("aria-label", result.messages[el.dataset.label]);
  }
  frames.setTitle();
}

on("tabs.changed", apply);
on("tabs.moved", focusCurrent);
on("tabs.ask", askFolders);
on("tabs.notice", showNotice);
on("tab.event", (event) => frames.send(event.tab, event.event)); // 隠れた枠にも渡す（返事が届いたら描いておく）
on("theme", (event) => frames.broadcast(event)); // このページの色は js/theme.js が当てる
on("voice.changed", (event) => frames.broadcast(event));
on("voice.level", (event) => frames.send(current, event));
$("doc-add").addEventListener("click", () => addTab());
document.addEventListener("keydown", onKey, true);
for (const type of ["drop", "dragend"]) {
  document.addEventListener(type, () => frames.hideCover());
}

// 最初の枠は、Python の準備を待たずに作る（枠の読み込みと並行。呼び出しは番号が決まるまで待つ。ADR-0290）
frames.add(null);
handle(await call("tabs"));
await fillTexts();
