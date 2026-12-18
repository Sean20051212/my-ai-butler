# Live2D 執行環境（瀏覽器端，全域變數版）

主視窗（`ui/`，Vite 的 `publicDir`）和舊的桌寵視窗（`index.html`）共用這些檔案，依下面的順序載入。

| 檔案 | 內容 | 授權 |
|---|---|---|
| `pixi.v8.min.js` | PixiJS 8.19.0 | MIT |
| `pixi-unsafe-eval.min.js` | PixiJS 8.19.0 官方附加檔，讓 PixiJS 在不允許 `eval` 的 CSP 下運作（主視窗用；桌寵視窗不需要） | MIT |
| `pixi-sound.min.js` | @pixi/sound 6.0.1（`model.speak` 對嘴要用） | MIT |
| `live2dcubismcore.min.js` | Live2D Cubism Core | Live2D Proprietary Software License（Redistributable Code）——**商業發行前要查證條款與營收門檻** |
| `live2d-engine.min.js` | untitled-pixi-live2d-engine（Cubism 5，支援 20 個以上的裁切遮罩） | **待查證** |

不要換成 guansss 的 `pixi-live2d-display`（遮罩上限 16，芙寧娜模型會崩潰，見 CLAUDE.md）。
