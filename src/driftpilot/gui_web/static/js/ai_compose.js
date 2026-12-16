// AI の欄の入力の面の部品（REQ-434 / ADR-0285）。ai_view.js が使う。
//
// document には触らない（要素と、外を押したときの知らせの登録は呼ぶ側が渡す）。受け取った名前は textContent だけで描く（dom.js の make）。
// ここに文は書かない。メニューの見出し・項目の名前は呼ぶ側が（Python が決めた文として）渡す。
//
// - fitInputHeight: 入力欄（#follow-up-question）の高さを文に合わせる（決定10）。初めは 2 行、上限は 10 行か AI の欄の高さの 4 割の低い方
// - createPlusMenu: 入力欄の中の「＋」のメニュー（決定9）。開け閉め・Esc・外を押す・上下の矢印
// - foldedRounds: 前のやり取りのたたみ（決定5）。どの往復をたたむか

import { make } from "./dom.js";

export const INPUT_MIN_LINES = 2;
export const INPUT_MAX_LINES = 10;
export const INPUT_MAX_RATIO = 0.4;
// 使用中の印（✓。ソースを ASCII に保つため、エスケープで書く）
const CHECK_MARK = "✓";

// 入力欄の高さ（px）を決める。contentHeight は文の高さ（scrollHeight）、lineHeight は 1 行の高さ、padding は上下の余白の合計
//（border-box の枠線を含む）、paneHeight は AI の欄の高さ。下限は 2 行、上限は 10 行と paneHeight の 4 割の低い方（下限より低くはしない）。
// scrolls は、上限を超えて中でスクロールするか。
export function inputHeight({ contentHeight, lineHeight, padding, paneHeight }) {
  const min = lineHeight * INPUT_MIN_LINES + padding;
  const max = Math.max(min, Math.min(lineHeight * INPUT_MAX_LINES + padding, paneHeight * INPUT_MAX_RATIO));
  const height = Math.min(max, Math.max(min, contentHeight));
  return { height, scrolls: contentHeight > max };
}

// 入力欄の高さを文に合わせ直す。文を入れる・貼る・音声入力で入る・定型の質問を入れる・送って空になる・窓の大きさが変わる、のどれでも呼ぶ。
// 高さは JavaScript で文の高さ（scrollHeight）に合わせる（CSS の field-sizing は WebView の版によって効かないので頼らない）。覚えない。
// 返すのは決めた高さ（px）。
export function fitInputHeight(el, { lineHeight, padding, paneHeight }) {
  el.style.height = "auto"; // 文だけの高さを測るため、前の高さをいったん外す
  const { height, scrolls } = inputHeight({ contentHeight: el.scrollHeight ?? 0, lineHeight, padding, paneHeight });
  el.style.height = `${height}px`;
  el.dataset.scrolls = scrolls ? "true" : "false";
  return height;
}

// node が root の中（root 自身を含む）にあるか
function within(node, root) {
  for (let el = node; el !== null && el !== undefined; el = el.parentNode) {
    if (el === root) {
      return true;
    }
  }
  return false;
}

// 入力欄の中の「＋」のメニュー。button は「＋」のボタン、menu はメニューの要素（role=menu）。
// 開いている間は button の aria-expanded を "true" にする。項目は show(items) のたびに作り直す。
// items の 1 件: { kind: "item", label, disabled, reason, checked, radio, onSelect } か { kind: "separator" } か { kind: "heading", label }。
// 項目を押すとメニューを閉じて onSelect を呼ぶ。
export function createPlusMenu({ button, menu }) {
  let entries = []; // 押せる項目のボタン（矢印で動く順）
  let isOpen = false;
  let cursor = -1; // 今フォーカスのある項目の位置（entries の番号。無ければ -1）

  function focusAt(index) {
    cursor = index;
    entries[index].focus();
  }

  function setOpen(value) {
    isOpen = value;
    menu.hidden = !value;
    button.setAttribute("aria-expanded", String(value));
  }

  function close(refocus = false) {
    if (!isOpen) {
      return;
    }
    setOpen(false);
    entries = [];
    cursor = -1;
    if (refocus) {
      button.focus();
    }
  }

  function itemButton(item) {
    const role = item.radio ? "menuitemradio" : "menuitem";
    const el = make("button", "pilot-plus-item", null);
    el.type = "button";
    el.setAttribute("role", role);
    if (item.radio) {
      el.setAttribute("aria-checked", String(item.checked === true));
    }
    // ✓ は使用中の印（読み上げには aria-checked を使うので隠す）
    const check = make("span", "pilot-plus-check", item.checked === true ? CHECK_MARK : "");
    check.setAttribute("aria-hidden", "true");
    el.append(check, make("span", "pilot-plus-label", item.label));
    if (item.reason) {
      el.append(make("span", "pilot-plus-reason", item.reason));
    }
    el.disabled = item.disabled === true;
    if (item.disabled === true && item.reason) {
      el.title = item.reason;
    }
    el.addEventListener("click", () => {
      if (el.disabled) {
        return;
      }
      close(false);
      item.onSelect();
    });
    return el;
  }

  function show(items) {
    const nodes = [];
    entries = [];
    for (const item of items) {
      if (item.kind === "separator") {
        const line = make("div", "pilot-plus-separator", null);
        line.setAttribute("role", "separator");
        nodes.push(line);
      } else if (item.kind === "heading") {
        const heading = make("div", "pilot-plus-heading", item.label);
        heading.setAttribute("role", "presentation");
        nodes.push(heading);
      } else {
        const el = itemButton(item);
        nodes.push(el);
        if (!el.disabled) {
          entries.push(el);
        }
      }
    }
    menu.replaceChildren(...nodes);
    setOpen(true);
    entries.forEach((el, index) => el.addEventListener("focus", () => (cursor = index)));
    // 開いたら、使用中の項目（無ければ最初の押せる項目）に移す
    const current = entries.findIndex((el) => el.getAttribute("aria-checked") === "true");
    if (entries.length > 0) {
      focusAt(current >= 0 ? current : 0);
    }
  }

  // 矢印の上下で押せる項目を動く（端で折り返す）。まだどの項目にも移っていなければ、下は最初・上は最後へ。
  function move(step) {
    if (!isOpen || entries.length === 0) {
      return;
    }
    focusAt(cursor < 0 ? (step > 0 ? 0 : entries.length - 1) : (cursor + step + entries.length) % entries.length);
  }

  // キーを受ける（「＋」のボタンとメニューのどちらの keydown からも呼ぶ）。扱ったら true。
  function onKey(event) {
    if (!isOpen) {
      return false;
    }
    if (event.key === "Escape") {
      event.preventDefault();
      close(true);
      return true;
    }
    if (event.key === "ArrowDown" || event.key === "ArrowUp") {
      event.preventDefault();
      move(event.key === "ArrowDown" ? 1 : -1);
      return true;
    }
    return false;
  }

  // メニューと「＋」の外を押したとき閉じる（呼ぶ側が document の押した知らせから渡す）
  function outside(target) {
    if (isOpen && !within(target, menu) && !within(target, button)) {
      close(false);
    }
  }

  button.setAttribute("aria-expanded", "false");
  return {
    show,
    close,
    move,
    onKey,
    outside,
    get isOpen() {
      return isOpen;
    },
  };
}

// 前のやり取りのたたみ（決定5）。fold は Python の follow_up.fold（{hidden, label}。たたまないときは null）、rounds は往復の番号の並び、
// open は利用者が開いているか。たたむ往復には true を返す（往復の番号が fold.hidden より小さいもの。開いていれば全部 false）。
export function foldedRounds(fold, rounds, open) {
  return rounds.map((round) => fold !== null && fold !== undefined && !open && round < fold.hidden);
}
