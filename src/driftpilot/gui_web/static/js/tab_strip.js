// 比較の窓のタブの行と、タブのキー（ADR-0294 決定1・2 / REQ-447 §4）。窓のページ（compare_tabs.js）が使う。
//
// 名前・印・title・閉じるボタンの名前は Python（gui_web/compare_tabs_api.py）が作る。ここは textContent と属性に入れるだけ。
// タブの要素はタブの番号ごとに作って使い回す（描き直しでフォーカスや押している最中のボタンを失わないため）。

import { make, text } from "./dom.js";

const CLOSE_MARK = "×";

// キーの操作。"new"（足す）・"close"（閉じる）・"next"・"prev"・null。
// Mac は ⌘T・⌘W・⌃Tab・⌃⇧Tab、ほかは Ctrl+T・Ctrl+W・Ctrl+Tab・Ctrl+Shift+Tab。日本語の変換中は効かせない。
export function shortcutFor(event, mac) {
  if (event.isComposing || event.keyCode === 229 || event.altKey) {
    return null;
  }
  const key = typeof event.key === "string" ? event.key : "";
  if (key === "Tab") {
    if (!event.ctrlKey || event.metaKey) {
      return null;
    }
    return event.shiftKey ? "prev" : "next";
  }
  const command = mac ? event.metaKey && !event.ctrlKey : event.ctrlKey && !event.metaKey;
  if (!command || event.shiftKey) {
    return null;
  }
  const lower = key.toLowerCase();
  if (lower === "t") {
    return "new";
  }
  return lower === "w" ? "close" : null;
}

// 操作をしないときも、窓の側の既定の動きは止めるキー（⌘W、Windows は Ctrl+W）。Mac の pywebview は、ページが止めなかった ⌘W で
// 窓ごと閉じる（全部のタブの結果と会話が消える）。日本語の変換中も止める。変換中は key が "w" でないことがあるので、キーの位置も見る。
export function blocksDefault(event, mac) {
  if (!(mac ? event.metaKey : event.ctrlKey)) {
    return false;
  }
  const composing = event.isComposing || event.keyCode === 229;
  const key = typeof event.key === "string" ? event.key.toLowerCase() : "";
  return key === "w" || (composing && event.code === "KeyW");
}

// current の step 個となりのタブの番号（端は反対の端へ回る）。タブが無ければ null。
export function neighborId(tabs, current, step) {
  const index = tabs.findIndex((tab) => tab.id === current);
  if (index < 0) {
    return null;
  }
  return tabs[(index + step + tabs.length) % tabs.length].id;
}

// list は role="tablist" の要素。onSelect(番号, 選び方) の選び方は "click" か "key"。onClose(番号)。
export function createStrip({ list, onSelect, onClose }) {
  const items = new Map(); // 番号 → {item, tab, name, mark, close}
  let tabs = [];
  let current = null;

  function build(id) {
    const item = make("div", "pilot-doc-item", null);
    item.setAttribute("role", "presentation");
    const tab = make("button", "pilot-doc-tab", null);
    tab.type = "button";
    tab.id = `doc-tab-${id}`;
    tab.setAttribute("role", "tab");
    const name = make("span", "pilot-doc-name", null);
    const mark = make("span", "pilot-doc-mark", null);
    tab.append(name, mark);
    // 「×」はタブのボタンの外に置く（ボタンの入れ子にしない）
    const close = make("button", "pilot-doc-close", CLOSE_MARK);
    close.type = "button";
    item.append(tab, close);
    tab.addEventListener("click", () => onSelect(id, "click"));
    close.addEventListener("click", () => onClose(id));
    tab.addEventListener("keydown", (event) => onKey(event, id));
    return { item, tab, name, mark, close };
  }

  // 矢印のキー・Home・End で、タブを移る
  function onKey(event, id) {
    let next = null;
    if (event.key === "ArrowRight") {
      next = neighborId(tabs, id, 1);
    } else if (event.key === "ArrowLeft") {
      next = neighborId(tabs, id, -1);
    } else if (event.key === "Home") {
      next = tabs[0]?.id ?? null;
    } else if (event.key === "End") {
      next = tabs[tabs.length - 1]?.id ?? null;
    }
    if (next === null) {
      return;
    }
    event.preventDefault();
    onSelect(next, "key");
  }

  function render(nextTabs, nextCurrent) {
    tabs = nextTabs;
    const moved = current !== nextCurrent;
    current = nextCurrent;
    const ids = new Set(tabs.map((tab) => tab.id));
    for (const [id, parts] of items) {
      if (!ids.has(id)) {
        parts.item.remove();
        items.delete(id);
      }
    }
    for (const data of tabs) {
      let parts = items.get(data.id);
      if (parts === undefined) {
        parts = build(data.id);
        items.set(data.id, parts);
        list.append(parts.item); // 番号は増えるだけで並びは変わらないので、足すときは最後
      }
      const selected = data.id === current;
      parts.tab.setAttribute("aria-selected", String(selected));
      parts.tab.tabIndex = selected ? 0 : -1;
      parts.tab.title = data.title;
      text(parts.name, data.name);
      parts.mark.hidden = data.mark === null;
      text(parts.mark, data.mark === null ? "" : data.mark.text);
      parts.mark.dataset.kind = data.mark === null ? "" : data.mark.kind;
      parts.close.title = data.close_label;
      parts.close.setAttribute("aria-label", data.close_label);
    }
    if (moved) {
      items.get(current)?.item.scrollIntoView?.({ block: "nearest", inline: "nearest" });
    }
  }

  function focus(id) {
    items.get(id)?.tab.focus();
  }

  return { render, focus };
}
