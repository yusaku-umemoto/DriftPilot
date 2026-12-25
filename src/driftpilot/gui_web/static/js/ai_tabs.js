// AI の別ウィンドウが、比較の窓の今のタブについていく部分（ADR-0294 決定11 / REQ-447 §5-1）。js/ai_pane.js が使う。
//
// - 呼び出しには、今この窓に見えているタブの番号を付ける（ai_pane_api.py の tab_call）。Python は送る瞬間に今のタブで決め直さない
// - 知らせはタブの番号を見て、見えているタブと違う物は渡さない
// - タブを替えるのは、確認（<dialog>）が出ていなくて、呼び出しの返事を待っていないときだけ。終わったら今のタブに合わせる
// - 確認の対象のタブが閉じられたら、安全な側の答え（「送信しない」）で閉じる
// - 打ちかけの文などはタブごとに画面の中だけに控える（控える中身は js/ai_view.js の switchAiDraft）
// - タブに分かれていない（tabs が null）ときは、今までと同じに呼ぶ

const RETRY_MS = 100;
// タブによらないメソッド
const UNBOUND = new Set(["app_info", "messages", "close"]);

// bridge: {call, on}（js/bridge.js）。options:
// - switchTarget(next): 画面の状態を控えて返し、next（前に返した値。無ければ null）を戻す
// - reload(): 状態を読み直す
// - heading(文字か null): 上に出すタブの名前（タブが 2 つ以上のときだけ）
// - dialogs(): 出ている確認の並び
export function createAiTabs(bridge, options) {
  let current = null; // この窓に見えているタブの番号（タブに分かれていなければ null）
  let latest = null; // 最後に受けたタブの一覧
  let waiting = 0; // 返事を待っている呼び出しの数
  let timer = null;
  const drafts = new Map(); // 番号 → 控え
  const handlers = new Map(); // 知らせの種類 → 受ける関数の並び

  async function call(name, ...args) {
    waiting += 1;
    try {
      if (current === null || UNBOUND.has(name)) {
        return await bridge.call(name, ...args);
      }
      return await bridge.call("tab_call", current, name, args);
    } finally {
      waiting -= 1;
    }
  }

  function on(type, handler) {
    if (!handlers.has(type)) {
      handlers.set(type, []);
    }
    handlers.get(type).push(handler);
    bridge.on(type, handler); // タブの番号の無い知らせ（音声入力の状態など）はそのまま受ける
  }

  function showHeading() {
    const entry = latest.tabs.find((tab) => tab.id === current);
    options.heading(latest.tabs.length > 1 && entry !== undefined ? entry.heading : null);
  }

  function follow() {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
    const ids = latest.tabs.map((tab) => tab.id);
    for (const id of drafts.keys()) {
      if (!ids.includes(id)) {
        drafts.delete(id);
      }
    }
    if (latest.current === current) {
      showHeading();
      return;
    }
    const open = Array.from(options.dialogs());
    if (waiting > 0 || open.length > 0) {
      if (!ids.includes(current)) {
        for (const dialog of open) {
          dialog.close(); // 閉じたタブの確認は、安全な側の答えで閉じる
        }
      }
      timer = setTimeout(follow, RETRY_MS);
      return;
    }
    const previous = current;
    current = latest.current;
    const saved = options.switchTarget(drafts.get(current) ?? null);
    if (ids.includes(previous)) {
      drafts.set(previous, saved);
    }
    showHeading();
    options.reload();
  }

  function apply(state) {
    if (latest !== null && state.revision < latest.revision) {
      return;
    }
    latest = state;
    follow();
  }

  // 最初の 1 回。タブの一覧を取る
  async function start() {
    const result = await bridge.call("tabs");
    if (!result.ok || !Array.isArray(result.tabs)) {
      return;
    }
    if (latest === null || result.revision >= latest.revision) {
      latest = result;
    }
    current = latest.current;
    showHeading();
  }

  bridge.on("tabs.changed", (event) => {
    if (current === null) {
      latest = event; // 最初の一覧を取る前に届いた知らせは控えるだけ
      return;
    }
    apply(event);
  });
  bridge.on("tab.event", (event) => {
    if (event.tab !== current) {
      return;
    }
    for (const handler of handlers.get(event.event.type) || []) {
      handler(event.event);
    }
  });

  return { call, on, start };
}
