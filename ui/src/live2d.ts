/* The Live2D runtime (vendor/live2d/, served as ./live2d/): PixiJS v8 and
 * untitled-pixi-live2d-engine as plain scripts that set window.PIXI. Loaded
 * only when a Live2D persona is shown, once per window. */

declare global {
  interface Window {
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    PIXI?: any;
  }
}

// Order matters: PixiJS, then its no-eval add-on (our CSP forbids eval),
// pixi-sound (lip sync), Cubism Core, then the engine on top.
const SCRIPTS = [
  'pixi.v8.min.js',
  'pixi-unsafe-eval.min.js',
  'pixi-sound.min.js',
  'live2dcubismcore.min.js',
  'live2d-engine.min.js',
];

let loading: Promise<void> | null = null;

function addScript(name: string): Promise<void> {
  return new Promise((resolve, reject) => {
    const el = document.createElement('script');
    el.src = `./live2d/${name}`;
    el.async = false;
    el.onload = () => resolve();
    el.onerror = () => reject(new Error(`載入 Live2D 元件失敗：${name}`));
    document.head.appendChild(el);
  });
}

export function loadLive2dRuntime(): Promise<void> {
  if (!loading) {
    loading = SCRIPTS.reduce((prev, name) => prev.then(() => addScript(name)), Promise.resolve())
      .then(() => {
        // The engine wants its render pipe registered before any renderer exists.
        const { PIXI } = window;
        if (PIXI?.live2d?.Live2DPlugin) PIXI.extensions.add(PIXI.live2d.Live2DPlugin);
        // pixi-sound suspends its audio when the window loses focus and only
        // resumes it while "auto pause" is on, but the engine switches auto
        // pause off on its first speak(). Losing focus before the first reply
        // then left every later reply silent until a restart. Replies should
        // be heard while the user looks at another window anyway.
        if (PIXI?.sound) PIXI.sound.disableAutoPause = true;
      });
    loading.catch(() => { loading = null; });
  }
  return loading;
}

/** Make sure pixi-sound's audio is running (it may have been suspended). */
export async function resumeLive2dAudio(): Promise<void> {
  const context = window.PIXI?.sound?.context;
  if (!context) return;
  if (context.paused) context.paused = false;   // pixi-sound's own flag (set on blur)
  const ctx: AudioContext | undefined = context.audioContext;
  if (ctx && ctx.state !== 'running' && ctx.state !== 'closed') {
    try { await ctx.resume(); } catch (err) { console.warn('Live2D audio resume:', err); }
  }
}

/** The model's expression for an emotion: same name, ignoring case and an "exp_" prefix. */
export function expressionFor(emotion: string, expressions: string[]): string | undefined {
  const want = emotion.toLowerCase();
  return expressions.find((name) => name.toLowerCase().replace(/^exp_/, '').replace(/\.exp3\.json$/, '') === want);
}
