import { useEffect, useRef, useState } from 'react';
import { fetchLive2dModel } from '../api';
import { expressionFor, loadLive2dRuntime, resumeLive2dAudio } from '../live2d';
import { setSpeaker, type Speaker } from '../speech';

/** Upper-body framing, as in the pet window: zoom relative to "whole model fits",
 *  and where the model's centre sits in the box (0..1). */
const CAMERA = { zoom: 2.5, x: 0.5, y: 1.0 };

interface Props {
  personaId: string;
  settingsName: string;
  /** Emotion to show, or null for the model's normal face. */
  emotion: string | null;
}

/** A Live2D model drawn into the character box (docs/plan-phase4-persona-voice.md, step 5). */
export default function Live2DView({ personaId, settingsName, emotion }: Props) {
  const hostRef = useRef<HTMLDivElement>(null);
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  const modelRef = useRef<{ model: any; expressions: string[] } | null>(null);
  const [status, setStatus] = useState<'loading' | 'ready' | string>('loading');

  useEffect(() => {
    const host = hostRef.current;
    if (!host) return;
    let cancelled = false;
    // eslint-disable-next-line @typescript-eslint/no-explicit-any
    let app: any = null;
    let urls: string[] = [];
    let textures: string[] = [];
    let observer: ResizeObserver | null = null;
    let speaker: Speaker | null = null;
    setStatus('loading');

    (async () => {
      await loadLive2dRuntime();
      const PIXI = window.PIXI;
      const Live2DModel = PIXI?.live2d?.Live2DModel;
      if (!Live2DModel) throw new Error('Live2D 引擎沒有載入');
      const loaded = await fetchLive2dModel(personaId, settingsName);
      urls = loaded.urls;
      if (cancelled) return;

      app = new PIXI.Application();
      await app.init({ resizeTo: host, backgroundAlpha: 0, antialias: true,
        autoDensity: true, resolution: window.devicePixelRatio || 1 });
      if (cancelled) return;
      host.appendChild(app.canvas);

      // Texture workers would be started from blob: scripts, which the CSP blocks.
      if (PIXI.loadTextures?.config) PIXI.loadTextures.config.preferWorkers = false;
      // PixiJS picks a loader by file extension, and object URLs have none.
      textures = loaded.textures;
      for (const url of textures) PIXI.Assets.add({ alias: url, src: url, parser: 'texture' });
      const model = await Live2DModel.from(loaded.settings, { autoHitTest: false, autoFocus: false });
      if (cancelled) { model.destroy(); return; }
      model.eventMode = 'none';
      app.stage.addChild(model);

      const frame = () => {
        const w = host.clientWidth, h = host.clientHeight;
        if (!w || !h) return;
        model.anchor.set(0.5, 0.5);
        model.scale.set(1);
        const fit = Math.min(w / model.width, h / model.height) * 0.95;
        model.scale.set(fit * CAMERA.zoom);
        model.position.set(w * CAMERA.x, h * CAMERA.y);
      };
      frame();
      observer = new ResizeObserver(frame);
      observer.observe(host);
      modelRef.current = { model, expressions: loaded.expressions };
      // Replies read aloud play through the model, so its mouth moves (lip sync).
      speaker = {
        // resetExpression: false keeps the reply's emotion on the face while talking.
        play: (url) => {
          void resumeLive2dAudio()
            .then(() => model.speak(url, { volume: 1, resetExpression: false }))
            .catch((err: Error) => console.warn('Live2D speak:', err));
        },
        stop: () => { try { model.stopSpeaking(); } catch { /* not speaking */ } },
      };
      setSpeaker(speaker);
      setStatus('ready');
    })().catch((err: Error) => {
      if (!cancelled) {
        console.error('Live2D:', err);
        setStatus(err.message || 'Live2D 模型載入失敗');
      }
    });

    return () => {
      cancelled = true;
      modelRef.current = null;
      if (speaker) {
        speaker.stop();
        setSpeaker(null);           // later sentences play without the model
      }
      observer?.disconnect();
      try { app?.destroy({ removeView: true }, { children: true, texture: true, textureSource: true }); } catch { /* half-initialised */ }
      for (const url of textures) {
        try { window.PIXI?.Assets.unload(url); } catch { /* never loaded */ }
      }
      urls.forEach((u) => URL.revokeObjectURL(u));
    };
  }, [personaId, settingsName]);

  // Emotion → the model's expression of the same name; otherwise its normal face.
  useEffect(() => {
    const current = modelRef.current;
    if (!current || status !== 'ready') return;
    const manager = current.model.internalModel?.motionManager?.expressionManager;
    if (!manager) return;
    const name = emotion ? expressionFor(emotion, current.expressions) : undefined;
    try {
      if (name) current.model.expression(name);
      else manager.resetExpression();
    } catch (err) {
      console.warn('Live2D expression:', err);
    }
  }, [emotion, status]);

  return (
    <div className="live2d-view" ref={hostRef}>
      {status === 'loading' && <span className="note">Live2D 載入中…</span>}
      {status !== 'loading' && status !== 'ready' && <span className="note error">{status}</span>}
    </div>
  );
}
