// AI の面の添付の一覧と、送る前の確認の窓の添付を描く部品（REQ-412 / ADR-0276 決定1・5）。ai_view.js が使う。
//
// ★ 受け取った名前・大きさ・種類・状態・理由は textContent だけで描く（dom.js の make）。HTML として解釈する書き方は使わない。
// ★ 文は Python が決めた物を受け取って出すだけ。ここには文を書かない（外すボタンの aria-label も Python の文）。
// 添付の名前・中身はここに残さない（描くだけ）。外す・添付する・送るかどうかは Python が決める。

import { make } from "./dom.js";

// × の字（ソースを ASCII に保つため、エスケープで書く）
const CROSS = "\u00d7";

// 一覧の 1 件。名前・大きさ・種類と、状態の文（あれば。色だけで分けないため文字でも出す）、外すボタン。
// item は Python の view.ai.attachments.items の 1 件、onRemove は外すボタンを押したときに id を受ける関数、
// enabled は外せるか（比較中・質問中は偽）。
function itemRow(item, enabled, onRemove) {
  const row = make("li", "pilot-attach-item", null);
  row.append(
    make("span", "pilot-attach-name", item.name),
    make("span", "pilot-attach-size", item.size),
    make("span", "pilot-attach-kind", item.kind),
  );
  if (item.state !== null && item.state !== undefined) {
    row.append(make("span", "pilot-attach-status", item.state));
  }
  const remove = make("button", "pilot-icon-button pilot-attach-remove", CROSS);
  remove.type = "button";
  remove.setAttribute("aria-label", item.remove_label);
  remove.title = item.remove_label;
  remove.disabled = !enabled;
  remove.addEventListener("click", () => onRemove(item.id));
  row.append(remove);
  return row;
}

// AI の面の添付の一覧（ul）を描く。view は Python の view.ai.attachments（{title, button, can_change, items}）。
// 件が無ければ隠す。前と同じ内容なら作り直さない（外すボタンのフォーカスを描き直しで失わないため）。
export function renderAttachmentList(list, view, onRemove) {
  const items = view === null || view === undefined ? [] : view.items;
  const key = JSON.stringify(view ?? null);
  if (list.dataset.key === key) {
    return;
  }
  list.dataset.key = key;
  list.hidden = items.length === 0;
  list.replaceChildren(...items.map((item) => itemRow(item, view.can_change === true, onRemove)));
}

// 確認の窓の先頭の帯（添付があるとき。Python が band の文を渡す）。
export function attachmentBand(attachments) {
  return make("p", "pilot-band pilot-band--warning", attachments.band);
}

// 確認の窓の、送る添付と送らない添付の一覧（要約の後に並べる）。送る添付は名前・大きさ・種類、送らない添付は名前と理由。
// 件が無い側は出さない。
export function attachmentBody(attachments) {
  const parts = [];
  if (attachments.sent.length > 0) {
    parts.push(make("p", "pilot-preview-title", attachments.sent_title));
    const list = make("ul", "pilot-attach-list", null);
    for (const item of attachments.sent) {
      const row = make("li", "pilot-attach-item", null);
      row.append(
        make("span", "pilot-attach-name", item.name),
        make("span", "pilot-attach-size", item.size),
        make("span", "pilot-attach-kind", item.kind),
      );
      list.append(row);
    }
    parts.push(list);
  }
  if (attachments.not_sent.length > 0) {
    parts.push(make("p", "pilot-preview-title", attachments.not_sent_title));
    const list = make("ul", "pilot-attach-list", null);
    for (const item of attachments.not_sent) {
      const row = make("li", "pilot-attach-item", null);
      row.append(make("span", "pilot-attach-name", item.name), make("span", "pilot-attach-status", item.reason));
      list.append(row);
    }
    parts.push(list);
  }
  return parts;
}
