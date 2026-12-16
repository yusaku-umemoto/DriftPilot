// 確かめと知らせのダイアログ（REQ-104 §5）と、中身を置けるダイアログ（REQ-105 §4）。ほかの画面もこれを使う。
//
// 窓の中に <dialog class="pilot-dialog"> を作って showModal() で開き、閉じたら消す。
// 安全なほう（「いいえ」「送らない」「OK」「キャンセル」）を右に置き、開いたときにフォーカスする。Esc で閉じたら安全なほうを選んだのと同じ。
// 3択の確かめ（choose。REQ-112）だけは、開いたときのフォーカスを Python が決める（Esc は「キャンセル」）。
// 題・本文・ボタンの名前は、Python から受け取った文を textContent で入れる（dom.js の make）。
// pywebview の create_confirmation_dialog は使わない（既定のボタンを選べず、OS で見た目が違うため）。

import { make } from "./dom.js";

// buttons は [{label, value}] を左から順に。safe は安全なほうの番号。選んだボタンの value で解決する。
// body は本文の要素。options.wide なら大きいダイアログ（.pilot-dialog--wide）、options.focus は開いたときにフォーカスする要素、
// options.focusButton は開いたときにフォーカスするボタンの番号（どちらも省くと安全なほうのボタン）。
function open(title, body, buttons, safe, options = {}) {
  return new Promise((resolve) => {
    const dialog = make("dialog", "pilot-dialog", null);
    if (options.wide) {
      dialog.classList.add("pilot-dialog--wide");
    }
    if (options.className) {
      dialog.classList.add(options.className); // 大きいダイアログの形を変える印（AI に送る内容の確認の .pilot-dialog--preview）
    }
    const row = make("div", "pilot-dialog-buttons", null);
    if (options.leading) {
      // ボタンの行の左の端に置く要素（送る前の確認の「コピー」「元に戻す」。sendPanel）。答えは変えない
      const lead = make("div", "pilot-dialog-buttons-lead", null);
      lead.append(...options.leading);
      row.append(lead);
    }
    let answer = buttons[safe].value;
    const elements = buttons.map((button, index) => {
      const el = make("button", index === options.primary ? "pilot-button pilot-button--primary" : "pilot-button pilot-button--secondary", button.label);
      el.type = "button";
      el.addEventListener("click", () => {
        answer = button.value;
        dialog.close();
      });
      row.append(el);
      return el;
    });
    dialog.append(make("h2", "pilot-dialog-title", title), body, row);
    // Esc（cancel の知らせ）は安全なほう
    dialog.addEventListener("cancel", () => {
      answer = buttons[safe].value;
    });
    dialog.addEventListener("close", () => {
      dialog.remove();
      resolve(answer);
    });
    document.body.append(dialog);
    dialog.showModal();
    (options.focus || elements[options.focusButton ?? safe]).focus();
  });
}

// 3つ以上のボタンから選ぶ確かめ（上書きの確かめ。REQ-112）。choices は [{value, label}] を左から順に。
// 開いたときは focusValue のボタンにフォーカスし、Esc は cancelValue を選んだのと同じ。選んだボタンの value で解決する。
export function choose(title, body, choices, focusValue, cancelValue) {
  const buttons = choices.map((choice) => ({ label: choice.label, value: choice.value }));
  const safe = buttons.findIndex((button) => button.value === cancelValue);
  const focusButton = buttons.findIndex((button) => button.value === focusValue);
  return open(title, make("p", "pilot-dialog-body", body), buttons, safe, { focusButton: focusButton < 0 ? safe : focusButton });
}

// 本文の下にチェックが 1 つある choose（「HTML・CSV で出力…」の「秘密の行を伏せる」。ADR-0257）。check は {label, warning}。
// チェックは開くたびにオンから始め（前の選び方を覚えない）、外したときだけ warning の文を出し、オンに戻すと消す。
// フォーカス（focusValue のボタン）と Esc（cancelValue）は choose と同じ。チェックは標準のチェックボックスなので Tab で届き、Space で切り替わる。
// 解決する値は {value: 選んだボタンの value, checked: 閉じたときのチェックの状態}。文字はすべて textContent で入れる。
export async function chooseWithCheck(title, body, choices, focusValue, cancelValue, check) {
  const buttons = choices.map((choice) => ({ label: choice.label, value: choice.value }));
  const safe = buttons.findIndex((button) => button.value === cancelValue);
  const focusButton = buttons.findIndex((button) => button.value === focusValue);
  const box = make("input", "pilot-check", null);
  box.type = "checkbox";
  box.checked = true;
  const warning = make("p", "pilot-dialog-warning", check.warning);
  warning.hidden = box.checked;
  box.addEventListener("change", () => {
    warning.hidden = box.checked;
  });
  const label = make("label", "pilot-dialog-check", null);
  label.append(box, make("span", "", check.label));
  const content = make("div", "pilot-dialog-body", null);
  content.append(make("p", "pilot-dialog-text", body), label, warning);
  const value = await open(title, content, buttons, safe, { focusButton: focusButton < 0 ? safe : focusButton });
  return { value, checked: box.checked };
}

// はい・いいえの確かめ。「はい」なら true。既定（フォーカス・Esc）は noLabel のほう。
export function confirm(title, body, yesLabel, noLabel) {
  return open(title, make("p", "pilot-dialog-body", body), [{ label: yesLabel, value: true }, { label: noLabel, value: false }], 1);
}

// OK だけの知らせ。OK を押す（または Esc）まで待つ。
export async function notice(title, body, okLabel) {
  await open(title, make("p", "pilot-dialog-body", body), [{ label: okLabel, value: true }], 0);
}

// 中身を置けるボタンが 1 つの大きいダイアログ（一括比較の「内容を確かめる…」。REQ-213 §5）。parts は本文に縦に並べる要素。
// closeLabel のボタンか Esc で閉じるまで待つ。何も選ばせない（送る・送らないのボタンは無い）。
export async function view(title, parts, closeLabel) {
  const body = make("div", "pilot-dialog-body", null);
  body.append(...parts);
  await open(title, body, [{ label: closeLabel, value: true }], 0, { wide: true });
}

// AI に送る前の確認の窓（REQ-431 / ADR-0284 決定1）。ボタンは左から「送信しない」「送信する」で、主ボタン（青）は「送信する」だけ。
// 左の端に leading の要素（「送信するプロンプトを全てコピー」「元に戻す」）を置く。開いたときのフォーカスと Esc は「送信しない」。
// 「送信する」なら true、そうでなければ false で解決する。parts は本文に縦に並べる要素。
export function sendPanel(title, parts, sendLabel, dontSendLabel, leading, className = null) {
  const body = make("div", "pilot-dialog-body", null);
  body.append(...parts);
  return open(title, body, [{ label: dontSendLabel, value: false }, { label: sendLabel, value: true }], 0, {
    wide: true,
    className,
    leading,
    primary: 1,
  });
}

// 中身を置ける大きいダイアログ（貼り付け・送信前のプレビュー）。parts は本文に縦に並べる要素。
// 2つのボタンのうち、右（noLabel）が安全なほう（Esc も同じ）。左（yesLabel）を押したら true。
// focus は開いたときにフォーカスする要素（省くと安全なほうのボタン）。className はダイアログに足すクラス（省くと今の大きいダイアログ）。
export function panel(title, parts, yesLabel, noLabel, focus = null, className = null) {
  const body = make("div", "pilot-dialog-body", null);
  body.append(...parts);
  return open(title, body, [{ label: yesLabel, value: true }, { label: noLabel, value: false }], 1, { wide: true, focus, className });
}
