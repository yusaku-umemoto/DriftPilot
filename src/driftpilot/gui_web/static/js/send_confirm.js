// AI に送る前の確認の本文を作る部品（REQ-431 / ADR-0284）。ai_view.js の showPreview が使う（比較の窓と AI の窓は同じ部品）。
//
// 並び: 題の下の 1 行 → 帯 → 「AI への質問」の欄 → 左に差分の枠（カード／文字の欄・変更後の全文・送らない行の形）と、
// 右に添付ファイルの枠とたたんだ「AI への指示」。下の帯の左に置く「コピー」「元に戻す」も作って返す。
//
// ★ 文は Python が決めた物（preview.labels・各欄の title など）を受け取って出すだけ。ここには文を書かない。
// ★ 受け取った文字は make / text（textContent）と textarea の value だけで入れる。HTML として解釈する書き方は使わない。
// ★ 直したかどうかは、欄に文を入れた直後の value を基準にして、input の後に基準と違えば直したとみなす（改行の違いだけでは直したことにしない）。
//   直していなければ collect() は null（Python には今までと同じ道で何も渡さない）。直していれば、直せる部分すべてを元の並びで返す。
//   直していない欄は、Python から受け取った文をそのまま入れる（欄の value の改行の正規化の影響を受けない）。
// ★ 差分・全文の欄は、直した後の文のまま Python に渡す（マスキングの判定には通さない。ADR-0284 決定3）。

import { make, text } from "./dom.js";
import { appendPagesLines, attachmentBand } from "./attachments_view.js";
import { renderCards, splitCards } from "./preview_cards.js";

const BODY_KINDS = ["diff", "full", "attachment", "other"]; // 先頭の空行（差分と全文の間の区切り）は欄に出さず、渡すときに戻す

function area(value, className, readOnly) {
  const el = make("textarea", className, null);
  el.value = value;
  el.readOnly = readOnly;
  el.spellcheck = false;
  return el;
}

function bandEl(title, body) {
  const el = make("div", "pilot-band pilot-band--warning", null);
  const inner = make("div", "pilot-band-body", null);
  inner.append(make("strong", "pilot-band-title", title), make("span", "pilot-band-text", body));
  el.append(inner);
  return el;
}

// 欄に入れる文と、欄に出さない先頭の空白（本文の欄だけ）
function splitLead(piece) {
  if (!BODY_KINDS.includes(piece.kind)) {
    return { lead: "", shown: piece.text };
  }
  const lead = /^\s*/.exec(piece.text)[0];
  return { lead, shown: piece.text.slice(lead.length) };
}

function newField(piece) {
  const { lead, shown } = splitLead(piece);
  const readOnly = !piece.editable;
  let className = "pilot-input pilot-mono ";
  if (piece.kind === "instruction") {
    className += "pilot-preview-instruction";
  } else if (piece.kind === "question") {
    className += "pilot-preview-question-input";
  } else if (piece.kind === "attachment") {
    className += "pilot-nowrap pilot-preview-attachment-text";
  } else if (piece.kind === "other") {
    className += "pilot-nowrap pilot-preview-diff pilot-preview-other";
  } else {
    className += `pilot-nowrap pilot-preview-${piece.kind}`;
  }
  const el = area(shown, className, readOnly);
  // 基準は、文を入れた直後の value（欄が改行を正規化しても、直したことにしない）
  const field = { piece, lead, el, base: el.value, edited: false, onChange: () => {} };
  if (!readOnly) {
    el.addEventListener("input", () => {
      field.edited = el.value !== field.base;
      field.onChange();
    });
  }
  return field;
}

// 送る文に入れる今の文（直した欄は、直した文。直していない欄は、Python から受け取った文のまま）
function fieldText(field) {
  return field.edited ? field.lead + field.el.value : field.piece.text;
}

function attachmentsBox(attachments, fields) {
  const box = make("section", "pilot-preview-box pilot-preview-box--attachments", null);
  box.append(make("p", "pilot-preview-box-title", attachments.title));
  if (attachments.sent.length > 0) {
    const list = make("ul", "pilot-attach-list", null);
    for (const item of attachments.sent) {
      const row = make("li", "pilot-preview-attach", null);
      const line = make("div", "pilot-attach-item", null);
      line.append(
        make("span", "pilot-attach-name", item.name),
        make("span", "pilot-attach-size", item.size),
        make("span", "pilot-attach-kind", item.kind),
      );
      appendPagesLines(line, item);
      row.append(line);
      const field = typeof item.part === "number" ? fields[item.part] : undefined;
      if (field !== undefined) {
        // 文字の添付の中身は、その行の下の閉じた欄（読むだけ。送る文に入る）
        const details = make("details", "pilot-preview-fold pilot-preview-fold--attachment", null);
        details.append(make("summary", "pilot-preview-fold-summary", field.piece.title), field.el);
        row.append(details);
      }
      list.append(row);
    }
    box.append(list);
  }
  if (attachments.not_sent.length > 0) {
    box.append(make("p", "pilot-preview-box-subtitle", attachments.not_sent_title));
    const list = make("ul", "pilot-attach-list", null);
    for (const item of attachments.not_sent) {
      const row = make("li", "pilot-attach-item", null);
      row.append(make("span", "pilot-attach-name", item.name), make("span", "pilot-attach-status", item.reason));
      list.append(row);
    }
    box.append(list);
  }
  return box;
}

// ほかのタブの比較も送るときの一覧と添え書き（REQ-449）。名前と文は Python が決めた物を textContent で出すだけ。
function othersBox(others) {
  const box = make("section", "pilot-band pilot-band--warning pilot-preview-others", null);
  const inner = make("div", "pilot-band-body", null);
  const list = make("ul", "pilot-preview-others-list", null);
  list.append(...others.rows.map((row) => make("li", "pilot-lines", row)));
  inner.append(make("strong", "pilot-band-title", others.title), list, make("span", "pilot-band-text", others.note));
  box.append(inner);
  return box;
}

// 差分の枠: 題・印・切り替え・カード／文字の欄、続けて変更後の全文の欄。
function diffBox(preview, fields) {
  const labels = preview.labels;
  const diff = fields.find((field) => field.piece.kind === "diff");
  const full = fields.find((field) => field.piece.kind === "full");
  const box = make("section", "pilot-preview-box pilot-preview-box--diff", null);
  const head = make("div", "pilot-preview-box-head", null);
  const edited = make("span", "pilot-preview-mark pilot-preview-mark--edited", labels.edited);
  edited.hidden = true;
  head.append(make("span", "pilot-preview-box-title", diff !== undefined ? diff.piece.title : full.piece.title));
  if (preview.masked) {
    head.append(make("span", "pilot-preview-mark", labels.masked));
  }
  head.append(edited);
  const handles = { box, edited, toggle: null, cards: null, mode: "cards", rebuild: () => {} };
  if (diff !== undefined) {
    const cards = make("div", "pilot-preview-cards", null);
    const toggle = make("button", "pilot-button pilot-button--secondary pilot-preview-toggle", labels.edit_text);
    toggle.type = "button";
    handles.cards = cards;
    handles.toggle = toggle;
    // カードは、欄の今の文から作る（文字の欄が正。カードは見せ方だけ）
    handles.rebuild = () => cards.replaceChildren(renderCards(splitCards(diff.el.value), labels));
    const show = (mode) => {
      handles.mode = mode;
      cards.hidden = mode !== "cards";
      diff.el.hidden = mode !== "text";
      text(toggle, mode === "cards" ? labels.edit_text : labels.view_cards);
      if (mode === "cards") {
        handles.rebuild(); // 文字の欄で直した文から、カードを作り直す
      }
    };
    toggle.addEventListener("click", () => show(handles.mode === "cards" ? "text" : "cards"));
    head.append(toggle);
    box.append(head, cards, diff.el);
    show("cards");
  } else {
    box.append(head);
  }
  if (full !== undefined) {
    box.append(make("p", "pilot-preview-box-subtitle", full.piece.title), full.el);
  }
  handles.refresh = (anyBody) => {
    edited.hidden = !anyBody;
  };
  return handles;
}

// 確認の本文を作る。deps.copy(文, ボタン) は文をクリップボードへ入れる関数（ai_view.js の copyText）。
// 返すのは、本文に並べる要素 body・下の帯の左に置く leading（コピーと元に戻す）・今の欄から Python に渡す値を作る collect。
export function buildSendConfirm(preview, deps) {
  const labels = preview.labels;
  const body = [];
  const attachments = preview.attachments ?? null;
  body.push(make("p", "pilot-preview-summary", preview.summary_line));
  // 帯: 秘密語を伏せずに送り、添付もあるときは 1 本にまとめる（ADR-0284 決定5）。片方だけのときは今の帯。全文の帯は別に出す
  if (preview.send_band !== null && preview.send_band !== undefined) {
    body.push(bandEl(preview.send_band.title, preview.send_band.text));
  } else if (attachments !== null) {
    body.push(attachmentBand(attachments));
  }
  if (preview.full_text !== null) {
    body.push(make("p", "pilot-band pilot-band--warning", preview.full_text)); // 変更後の全文も送る（ADR-0158 決定6）
  }
  if ((preview.send_band === null || preview.send_band === undefined) && preview.unmasked !== null) {
    body.push(make("p", "pilot-band pilot-band--warning", preview.unmasked)); // 秘密語を伏せずに送る（ADR-0270 決定2）
  }
  if (preview.others !== null && preview.others !== undefined) {
    body.push(othersBox(preview.others));
  }
  if (preview.notes.length > 0) {
    body.push(make("p", "pilot-lines", preview.notes.join("\n")));
  }

  const fields = preview.parts === null ? [] : preview.parts.map((piece) => newField(piece));
  const editable = fields.filter((field) => field.piece.editable);
  const reset = make("button", "pilot-button pilot-button--secondary", preview.reset);
  reset.type = "button";
  reset.disabled = true; // どこかを直したときだけ押せる
  let diffHandles = null;
  const refresh = () => {
    reset.disabled = !editable.some((field) => field.edited);
    if (diffHandles !== null) {
      diffHandles.refresh(editable.some((field) => (field.piece.kind === "diff" || field.piece.kind === "full") && field.edited));
    }
  };
  for (const field of fields) {
    field.onChange = refresh;
  }

  // 質問があるときだけ、「AI への質問」の欄を出す
  for (const field of fields.filter((item) => item.piece.kind === "question")) {
    const section = make("section", "pilot-preview-question", null);
    section.append(make("p", "pilot-preview-box-title", field.piece.title), field.el);
    body.push(section);
  }

  const layout = make("div", "pilot-preview-layout", null);
  const main = make("div", "pilot-preview-main", null);
  const aside = make("div", "pilot-preview-aside", null);
  if (preview.parts !== null) {
    diffHandles = diffBox(preview, fields);
    main.append(diffHandles.box);
    // 別の比較（読むだけ。自分の差分などは上で今までどおり直せる）
    for (const field of fields.filter((item) => item.piece.kind === "other")) {
      const section = make("section", "pilot-preview-box pilot-preview-box--diff", null);
      section.append(make("p", "pilot-preview-box-title", field.piece.title), field.el);
      main.append(section);
    }
  } else {
    // 部分に分けない確認（追加の質問で全文を送る前の確認）は、今の読むだけの 1 つの欄
    const box = make("section", "pilot-preview-box pilot-preview-box--diff", null);
    box.append(make("p", "pilot-preview-box-title", preview.payload_title), area(preview.payload, "pilot-input pilot-mono pilot-nowrap pilot-preview-diff", true));
    main.append(box);
  }
  if (preview.unsent_shapes.length > 0) {
    main.append(area(preview.unsent_shapes.join("\n"), "pilot-input pilot-mono pilot-nowrap pilot-preview-unsent", true));
  }
  if (attachments !== null) {
    aside.append(attachmentsBox(attachments, fields));
  }
  const instructions = fields.filter((field) => field.piece.kind === "instruction");
  if (instructions.length > 0) {
    // 質問の文を除いた指示は、たたむ（初めは閉じる）。開くと今と同じく直せる
    const fold = make("details", "pilot-preview-fold pilot-preview-fold--instructions", null);
    fold.append(make("summary", "pilot-preview-fold-summary", labels.instructions), ...instructions.map((field) => field.el));
    aside.append(fold);
  }
  layout.append(main);
  if (aside.children.length > 0) {
    layout.append(aside);
  }
  body.push(layout);

  // 「元に戻す」: 全部の欄を確認を出したときの文に戻し、直した印を消し、カードも作り直す
  reset.addEventListener("click", () => {
    for (const field of editable) {
      field.el.value = field.base;
      field.edited = false;
    }
    refresh();
    if (diffHandles !== null) {
      diffHandles.rebuild();
    }
  });

  // 「送信するプロンプトを全てコピー」: 今の全部の部分（直した後の文と、読むだけの添付）を元の並びでつなぎ、答えの書き方の決まりを足す
  const copy = make("button", "pilot-button pilot-button--secondary", preview.copy);
  copy.type = "button";
  let timer = null;
  copy.addEventListener("click", async () => {
    const whole = preview.parts === null ? preview.payload : fields.map((field) => fieldText(field)).join("");
    await deps.copy(whole + preview.copy_tail, copy);
    text(copy, preview.copy_done);
    clearTimeout(timer);
    timer = setTimeout(() => text(copy, preview.copy), 2000);
  });

  // 直していなければ null。直していれば、直せる部分すべての文を元の並びで返す
  const collect = () => (editable.some((field) => field.edited) ? editable.map((field) => fieldText(field)) : null);
  return { body, leading: [copy, reset], collect, handles: { fields, reset, copy, diff: diffHandles, layout } };
}
