// 比較の窓のタブごとの枠（static/compare.html）の作成・切り替え・知らせの配達・ファイルの受け皿（ADR-0294 決定12 / REQ-447 §3）。
//
// - 枠はタブごとに 1 つ作り、切り替えは表示だけを変える（描き直さない）。隠した枠は inert と visibility: hidden にする
//   （大きさは保つ。高さが 0 になると、見えている行だけを作る表が崩れるため）
// - 枠からの呼び出しの口（要素の driftpilotLink。js/bridge.js が window.frameElement から読む）は、ここで枠ごとに作り、
//   タブの番号を閉じ込める。枠は番号を渡せない（枠の URL の文字も見ない）
// - ドロップは窓のページで受ける（pywebview がファイルの場所を渡すのは窓のページだけ）。ファイルのドラッグが枠に入ったら、
//   枠の上に透明な受け皿を出す。受け皿が出る前に枠へ落ちたファイルも、ここで拾って印の要素へ渡す
//   （渡し方は js/drop.js と同じ。本物のファイルの物を入れる）
// - pywebview が窓のページにだけ付ける動き（Ctrl＋ホイールの拡大を止める・画像とリンクのドラッグを止める）を、枠にも付ける
// - 読み終わっていない枠にはフォーカスを渡さない（inert にもする）。枠の keydown を受ける登録は load の後にしか付かず、
//   その前に枠がフォーカスを持つと、Mac の ⌘W が止まらずに窓ごと閉じるため。フォーカスは窓のページに残し、load の後に渡す

const COVER_TIMEOUT_MS = 1000; // dragover がこれだけ途切れたら受け皿を消す（Esc や窓の外への知らせが来ない環境に備える）

// ファイルのドラッグか（文字の選択のドラッグは types に Files が無い）
export function isFileDrag(event) {
  return Array.from(event.dataTransfer?.types ?? []).includes("Files");
}

// container: 枠を並べる要素。cover: 受け皿（container の中の最後）。anchor: ドロップの印の要素。
// create(): 枠の要素を作る。source(): 新しい枠の URL。title(): 枠の名前。
// call(番号, 名前, 引数の並び): 枠からの呼び出し。onKey(event): 枠の中の keydown。
// park(): 窓のページの部品にフォーカスを置く（渡したい枠がまだ読み終わっていないとき）。
export function createFrames({ container, cover, anchor, create, source, title, call, onKey, park }) {
  // {id, element, resolve, loaded, wantsFocus}。id が null の枠は、番号がまだ決まっていない最初の枠
  const records = [];
  let current = null;
  let timer = null;

  const find = (id) => records.find((record) => record.id === id) ?? null;

  function hideCover() {
    cover.hidden = true;
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  }

  function showCover() {
    cover.hidden = false;
    if (timer !== null) {
      clearTimeout(timer);
    }
    timer = setTimeout(hideCover, COVER_TIMEOUT_MS);
  }

  function onDrag(event) {
    if (isFileDrag(event)) {
      showCover();
    }
  }

  // 受け皿が出る前に枠へ落ちたファイル。枠の drop.js には渡さず、窓のページの印の要素へ送る
  function onFrameDrop(event) {
    if (event.target?.id === "drop-anchor" || !isFileDrag(event)) {
      return;
    }
    event.preventDefault();
    event.stopPropagation();
    hideCover();
    const slim = new Event("drop");
    slim.dataTransfer = { files: Array.from(event.dataTransfer.files) };
    anchor.dispatchEvent(slim);
  }

  // タブ id の枠にフォーカスを移す。まだ読み終わっていなければ、窓のページに置いて、load の後に移す
  function focus(id = current) {
    const record = find(id);
    if (record === null) {
      return;
    }
    if (!record.loaded) {
      record.wantsFocus = true;
      park();
      return;
    }
    record.element.contentWindow?.focus();
  }

  // 読み終えた今の枠にフォーカスを渡す（起動した直後から、⌘F などの枠の中のキーが効くように）。
  // 移すように頼まれていた枠（足した・閉じた後の枠）は、タブの行や「＋」にフォーカスがあっても渡す。
  // 頼まれていなければ、このページのほかの部品にフォーカスがあるときは動かさない。このページの確かめが出ている間は動かさない
  function takeFocus(record) {
    const wanted = record.wantsFocus;
    record.wantsFocus = false;
    if (current !== null && record.id !== current) {
      return;
    }
    const active = globalThis.document?.activeElement ?? null;
    const idle = active === null || active === globalThis.document?.body || active === record.element;
    const asking = Boolean(globalThis.document?.querySelector?.("dialog"));
    if (!asking && (wanted || idle)) {
      record.element.contentWindow?.focus();
    }
  }

  function wire(record) {
    const inner = record.element.contentWindow;
    if (!inner) {
      return;
    }
    // 先に keydown を受ける登録をしてから、フォーカスを受けられるようにする
    inner.addEventListener("keydown", onKey, true);
    inner.addEventListener("dragenter", onDrag, true);
    inner.addEventListener("dragover", onDrag, true);
    inner.addEventListener("drop", onFrameDrop, true);
    // 隠れた枠がフォーカスを取ったら、今の枠へ戻す
    inner.addEventListener("focus", () => {
      if (record.id !== null && current !== null && record.id !== current) {
        focus(current);
      }
    });
    inner.addEventListener(
      "wheel",
      (event) => {
        if (event.ctrlKey) {
          event.preventDefault();
        }
      },
      { passive: false },
    );
    inner.document?.addEventListener("dragstart", (event) => {
      const tag = event.target?.tagName;
      if (tag === "IMG" || tag === "A") {
        event.preventDefault();
      }
    });
    record.loaded = true;
    show(record);
    takeFocus(record);
  }

  // 今のタブの枠だけを見せる。読み終わるまでは、見せていてもフォーカスを受けない
  function show(record) {
    const visible = current === null || record.id === current;
    record.element.inert = !visible || !record.loaded;
    record.element.style.visibility = visible ? "" : "hidden";
    record.element.setAttribute("aria-hidden", String(!visible));
  }

  // 枠を 1 つ作る。番号が null なら、後で sync が番号を付ける（呼び出しは番号が付くまで待つ）
  function add(id) {
    const element = create();
    let resolve = null;
    const number = new Promise((done) => {
      resolve = done;
    });
    const record = { id: null, element, resolve, loaded: false, wantsFocus: false };
    element.inert = true; // load の後に外す（show）
    element.driftpilotLink = Object.freeze({ call: async (name, args) => call(await number, name, args) });
    element.className = "pilot-doc-frame";
    element.title = title();
    element.addEventListener("load", () => wire(record));
    element.src = source();
    records.push(record);
    container.insertBefore(element, cover);
    if (id !== null) {
      bind(record, id);
    }
    return record;
  }

  function bind(record, id) {
    record.id = id;
    record.resolve(id);
  }

  // タブの番号の並びと今のタブに合わせる
  function sync(ids, next) {
    current = next;
    const pending = records.find((record) => record.id === null);
    if (pending !== undefined && find(next) === null) {
      bind(pending, next);
    }
    for (const record of [...records]) {
      if (record.id !== null && !ids.includes(record.id)) {
        record.element.remove();
        records.splice(records.indexOf(record), 1);
      }
    }
    for (const id of ids) {
      if (find(id) === null) {
        add(id);
      }
    }
    for (const record of records) {
      show(record);
    }
  }

  function send(id, event) {
    find(id)?.element.contentWindow?.driftpilot?.receive(event);
  }

  function broadcast(event) {
    for (const record of records) {
      record.element.contentWindow?.driftpilot?.receive(event);
    }
  }

  function setTitle() {
    for (const record of records) {
      record.element.title = title();
    }
  }

  cover.addEventListener("dragover", onDrag);
  cover.addEventListener("dragleave", hideCover);
  cover.addEventListener("drop", hideCover); // 中身は js/drop.js（窓のページの document）が印の要素へ渡す

  return { add, sync, send, broadcast, focus, hideCover, setTitle };
}
