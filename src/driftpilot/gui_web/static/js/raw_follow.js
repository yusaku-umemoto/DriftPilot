// 比較の画面の「いつも効く設定」の帯（REQ-361 / ADR-0241・ADR-0294 の 2026-12-25 の追記）。帯は 1 本だけで、文と出すボタンは Python が決める。
// - load: 「いつも効く設定を読み込む」（この窓だけの設定を直接書いていて、入れ替えなかったとき）
// - recompare: 「比べ直す」（前に出ていない間に保存されて、まだ前の設定のままのタブ）。押せるのは「比較実行」と同じとき
import { text } from "./dom.js";

export function createRawFollow({ band, message, load, recompare, onLoad, onRecompare }) {
  let canRun = false;
  let waiting = false; // 押してから返事が届くまで。続けて押しても 2 回比べない（自動送信も 1 回だけ）
  const enable = () => {
    recompare.disabled = waiting || !canRun;
  };
  load.addEventListener("click", () => onLoad());
  recompare.addEventListener("click", async () => {
    if (waiting || !canRun) {
      return;
    }
    waiting = true;
    enable();
    try {
      await onRecompare();
    } finally {
      waiting = false;
      enable();
    }
  });
  return {
    render(follow, runnable) {
      canRun = runnable;
      band.hidden = follow === null;
      text(message, follow === null ? "" : follow.text);
      load.hidden = follow === null || !follow.load;
      recompare.hidden = follow === null || follow.recompare !== true;
      enable();
    },
  };
}
