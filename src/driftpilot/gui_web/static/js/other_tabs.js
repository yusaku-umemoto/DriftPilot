// AI の欄の「ほかのタブも送る ▾」（REQ-449 / ADR-0294 決定4・6・7）。ai_view.js が使う（比較の窓と AI の窓は同じ部品）。
//
// ★ 名前・件数・理由・状態の文は Python が決めた物を受け取り、textContent だけで描く。押せるかも Python が決める。
// チェックの付け外しと開け閉めは Python に渡すだけで、ここには残さない（開いている間だけ Python が行を渡す。どこにも保存しない）。

import { make, text } from "./dom.js";

// 描いた中身（同じなら作り直さない。チェックの欄のフォーカスを保つ）と、Python が知っている開け閉め
let drawn = null;
let known = false;
let listening = null; // 開け閉めを聞いている要素

function checkRow(className, label, checked, enabled, key, onChange) {
  const row = make("label", className, null);
  const input = make("input", "pilot-check", null);
  input.type = "checkbox";
  input.checked = checked;
  input.disabled = !enabled;
  input.dataset.other = key;
  input.addEventListener("change", () => onChange(input.checked));
  row.append(input, make("span", "pilot-ai-other-name", label));
  return row;
}

function otherRow(item, onCheck, onFull) {
  const el = make("li", "pilot-ai-other", null);
  el.title = item.title;
  const head = checkRow("pilot-ai-other-head", item.name, item.checked, item.enabled, `${item.id}`, (value) => onCheck(item.id, value));
  if (item.count !== null) {
    head.append(make("span", "pilot-ai-other-count", item.count));
  }
  if (item.state !== null) {
    head.append(make("span", "pilot-ai-mark", item.state));
  }
  el.append(head);
  if (item.reason !== null) {
    el.append(make("p", "pilot-note pilot-lines pilot-ai-other-reason", item.reason));
  }
  if (item.full !== null) {
    const full = item.full;
    el.append(checkRow("pilot-ai-other-full", full.label, full.checked, full.enabled, `${item.id}-full`, (value) => onFull(item.id, value)));
    if (full.reason !== null) {
      el.append(make("p", "pilot-note pilot-lines pilot-ai-other-reason", full.reason));
    }
  }
  return el;
}

// others は view.ai.others（{button, summary, open, rows}。ほかに比べ終わったタブが無ければ null）。$ は id で要素を取る関数。
export function renderOtherTabs($, others, { onOpen, onCheck, onFull }) {
  const fold = $("ai-others-fold");
  if (listening !== fold) {
    listening = fold;
    // 利用者が開け閉めしたときだけ知らせる（描き直しで open を入れたときは、Python と同じなので知らせない）
    fold.addEventListener("toggle", () => {
      const open = fold.open === true;
      if (drawn !== null && drawn !== "null" && open !== known) {
        known = open;
        onOpen(open);
      }
    });
  }
  const box = $("ai-others");
  box.hidden = others === null;
  const key = JSON.stringify(others);
  if (key === drawn) {
    return;
  }
  drawn = key;
  if (others === null) {
    known = false;
    fold.open = false;
    $("ai-others-list").replaceChildren();
    $("ai-others-summary").hidden = true;
    text($("ai-others-summary"), "");
    return;
  }
  known = others.open;
  fold.open = others.open;
  text($("ai-others-button"), others.button);
  $("ai-others-summary").hidden = others.summary === null;
  text($("ai-others-summary"), others.summary);
  const focused = document.activeElement?.dataset?.other ?? null;
  const rows = others.rows.map((item) => otherRow(item, onCheck, onFull));
  $("ai-others-list").replaceChildren(...rows);
  if (focused !== null) {
    for (const row of rows) {
      for (const line of Array.from(row.children)) {
        const input = line.children[0];
        if (input?.dataset?.other === focused) {
          input.focus();
        }
      }
    }
  }
}
