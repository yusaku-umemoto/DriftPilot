// AI に送る前の確認の、差分を件ごとのカードで見せる部品（REQ-431 / ADR-0284 決定2）。send_confirm.js が使う。
//
// ★ カードは見せ方だけ。送る文は変えない（カードの元は、差分の欄の今の文字）。文を直したら、欄の文からカードを作り直す。
// ★ 受け取った文字は make / text（textContent だけ）で入れる。HTML として解釈する書き方は使わない。
// ★ ここには文を書かない。「変更前」「変更後」「前後の行を表示」などの言葉は、呼ぶ側が Python の文を labels で渡す。
// 変更前と変更後の見分けは行の頭の「-」「+」で行い、言語ごとの見出しの文字には頼らない。
//
// splitCards(text) は DOM を使わない（node でそのまま試せる）。renderCards(cards, labels) は 1 つの DocumentFragment にまとめて作る
// （1,000 件でも固まらないように。前後の行の中身は、開いたときに初めて作る）。

import { make } from "./dom.js";

// 単純比較の「親:」の行（日本語は「親:」、英語は「parent:」。行の頭は空白 2 つ）
const PARENT = /^ {2}(?:\u89aa|parent):/; // \u89aa は「親」（ソースを ASCII に保つため、エスケープで書く）
// 送る文の区切り・節の見出しの形の行（「=== … ===」）。差分の欄の先頭と最後に入っているだけの枠で、カードにしない
const FRAME = /^=== .* ===$/;
// 構造化比較の 1 行の頭
const STRUCTURED = /^\[(added|removed|changed)\]/;

function parseHunk(head, lines) {
  const hunk = { head, parents: [], removed: [], added: [], context: [] };
  for (const line of lines) {
    if (PARENT.test(line)) {
      hunk.parents.push(line.trim());
    } else if (line.startsWith("- ")) {
      hunk.removed.push(line);
    } else if (line.startsWith("+ ")) {
      hunk.added.push(line);
    } else {
      hunk.context.push(line);
    }
  }
  return hunk;
}

function sameParents(a, b) {
  return a.parents.length === b.parents.length && a.parents.every((parent, index) => parent === b.parents[index]);
}

function titleOf(hunk) {
  return hunk.parents.length > 0 ? hunk.parents[hunk.parents.length - 1] : hunk.head;
}

// 1 件の `@@` の件を、カードの形にする。変更前（- の行）と変更後（+ の行）の区画を、あるものだけ持つ。
function hunkCard(hunks) {
  const sections = [];
  const removed = hunks.flatMap((hunk) => hunk.removed);
  const added = hunks.flatMap((hunk) => hunk.added);
  if (removed.length > 0) {
    sections.push({ side: "before", lines: removed });
  }
  if (added.length > 0) {
    sections.push({ side: "after", lines: added });
  }
  return { kind: "hunk", title: titleOf(hunks[0]), sections, context: hunks.flatMap((hunk) => hunk.context) };
}

// 単純比較: `@@` で始まる行から次の `@@` の行の前までを 1 件にする。`@@` の前の行・件の途中の読めない行は、文字のまま 1 枚。
function splitRaw(lines) {
  const out = [];
  let plain = [];
  let current = null;
  const flushPlain = () => {
    if (plain.length > 0) {
      out.push({ kind: "plain", text: plain.join("\n") });
      plain = [];
    }
  };
  const flushHunk = () => {
    if (current !== null) {
      out.push({ kind: "hunk-raw", hunk: parseHunk(current.head, current.lines) });
      current = null;
    }
  };
  for (const line of lines) {
    if (line.startsWith("@@")) {
      flushPlain();
      flushHunk();
      current = { head: line, lines: [] };
    } else if (current !== null && (line.startsWith("  ") || line.startsWith("- ") || line.startsWith("+ "))) {
      current.lines.push(line);
    } else if (line.trim() === "") {
      // 件と件の間の空行は、どのカードにも入れない（文字の欄には残っている）
      if (current === null && plain.length > 0) {
        plain.push(line);
      }
    } else {
      flushHunk();
      plain.push(line);
    }
  }
  flushPlain();
  flushHunk();
  // 隣り合う 2 件で、前が「-」の行だけ・後が「+」の行だけ、「親:」の行がすべて同じなら 1 枚にまとめる
  const cards = [];
  for (let index = 0; index < out.length; index += 1) {
    const item = out[index];
    if (item.kind === "plain") {
      cards.push(item);
      continue;
    }
    const next = out[index + 1];
    const first = item.hunk;
    if (
      next !== undefined &&
      next.kind === "hunk-raw" &&
      first.added.length === 0 &&
      first.removed.length > 0 &&
      next.hunk.removed.length === 0 &&
      next.hunk.added.length > 0 &&
      sameParents(first, next.hunk)
    ) {
      cards.push(hunkCard([first, next.hunk]));
      index += 1;
    } else {
      cards.push(hunkCard([first]));
    }
  }
  return cards;
}

// 構造化比較: [added]・[removed]・[changed] で始まる 1 行を 1 件にする。それ以外の行は、続く行をまとめて文字のまま 1 枚。
function splitStructured(lines) {
  const cards = [];
  let plain = [];
  const flushPlain = () => {
    if (plain.length > 0) {
      cards.push({ kind: "plain", text: plain.join("\n") });
      plain = [];
    }
  };
  for (const line of lines) {
    const match = STRUCTURED.exec(line);
    if (match !== null) {
      flushPlain();
      cards.push({ kind: "item", op: match[1], text: line });
    } else if (line.trim() !== "" || plain.length > 0) {
      plain.push(line);
    }
  }
  flushPlain();
  return cards;
}

// 差分の欄の文字から、カードの並びを作る（DOM は使わない）。
// カードの種類: frame（先頭と最後の「=== … ===」の枠の行）・hunk（単純比較の 1 件か、まとめた変更前と変更後）・
// item（構造化比較の 1 行）・plain（どちらにも当たらない文。文字のまま 1 枚）。
export function splitCards(value) {
  const text = value === null || value === undefined ? "" : String(value);
  const lines = text.split("\n");
  const frames = { head: null, tail: null };
  let body = lines;
  if (body.length >= 2 && FRAME.test(body[0])) {
    frames.head = body[0];
    body = body.slice(1);
  }
  while (body.length > 0 && body[body.length - 1].trim() === "") {
    body = body.slice(0, -1); // 後ろの空行は、枠の行の前に出るものとして落とす（文字の欄には残っている）
  }
  if (body.length >= 1 && FRAME.test(body[body.length - 1])) {
    frames.tail = body[body.length - 1];
    body = body.slice(0, -1);
  }
  const raw = body.some((line) => line.startsWith("@@"));
  const structured = !raw && body.some((line) => STRUCTURED.test(line));
  if (!raw && !structured) {
    return [{ kind: "plain", text }]; // 形が読めない文は、カードにせず文字のまま 1 枚
  }
  const cards = raw ? splitRaw(body) : splitStructured(body);
  return [
    ...(frames.head === null ? [] : [{ kind: "frame", text: frames.head }]),
    ...cards,
    ...(frames.tail === null ? [] : [{ kind: "frame", text: frames.tail }]),
  ];
}

function lineEl(line, className) {
  return make("div", `pilot-preview-line ${className}`, line);
}

function contextEl(lines, labels) {
  const details = make("details", "pilot-preview-context", null);
  details.append(make("summary", "pilot-preview-context-summary", labels.show_context));
  // 中身は開いたときに初めて作る（件が多いときの要素の数を抑える）
  let built = false;
  details.addEventListener("toggle", () => {
    if (details.open && !built) {
      built = true;
      details.append(make("pre", "pilot-preview-context-lines pilot-mono", lines.join("\n")));
    }
  });
  return details;
}

function cardClass(card) {
  return card.kind === "plain" || card.kind === "item" ? `pilot-preview-card pilot-preview-card--${card.kind}` : "pilot-preview-card";
}

function cardEl(card, labels) {
  if (card.kind === "frame") {
    return make("div", "pilot-preview-frame pilot-mono", card.text);
  }
  const el = make("div", cardClass(card), null);
  if (card.kind === "plain") {
    el.append(make("pre", "pilot-preview-plain pilot-mono", card.text));
    return el;
  }
  if (card.kind === "item") {
    el.append(lineEl(card.text, `pilot-preview-line--${card.op} pilot-mono`));
    return el;
  }
  el.append(make("div", "pilot-preview-card-title", card.title));
  for (const section of card.sections) {
    const part = make("div", "pilot-preview-section", null);
    part.append(make("div", "pilot-preview-section-label", section.side === "before" ? labels.before : labels.after));
    const className = section.side === "before" ? "pilot-preview-line--removed" : "pilot-preview-line--added";
    for (const line of section.lines) {
      part.append(lineEl(line, `${className} pilot-mono`));
    }
    el.append(part);
  }
  if (card.context.length > 0) {
    el.append(contextEl(card.context, labels));
  }
  return el;
}

// カードの並びを、1 つの DocumentFragment にして返す。labels は Python の文（before・after・show_context）。
export function renderCards(cards, labels) {
  const fragment = document.createDocumentFragment();
  for (const card of cards) {
    fragment.append(cardEl(card, labels));
  }
  return fragment;
}
