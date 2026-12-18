import { useEffect, useState } from 'react';
import { getPersona, personaImageUrl, type ImageSlot, type Persona } from '../api';
import Live2DView from './Live2DView';

/** How long an emotion picture stays before going back to the 「平常」 one. */
const EMOTION_MS = 15_000;

interface Props {
  personaId: string;
  /** Latest emotion from a reply's voice block, with when it arrived. */
  mood: { emotion: string; at: number } | null;
  petOpen: boolean;
  onCollapse: () => void;
  /** Tells the parent whether there is anything to show (appearance not "none"). */
  onAvailable: (available: boolean) => void;
}

/** The character box in the main window's top-right corner (docs/plan-phase4-persona-voice.md). */
export default function PersonaPanel({ personaId, mood, petOpen, onCollapse, onAvailable }: Props) {
  const [card, setCard] = useState<Persona | null>(null);
  const [urls, setUrls] = useState<Partial<Record<ImageSlot, string>>>({});
  const [now, setNow] = useState(Date.now());

  // Load the active card and all of its pictures (at most 7) up front, so
  // switching emotion is instant. Object URLs are released on change.
  useEffect(() => {
    let alive = true;
    const made: string[] = [];
    getPersona(personaId).then(async (p) => {
      if (!alive) return;
      setCard(p);
      onAvailable(p.appearance.kind !== 'none');
      const slots = Object.keys(p.appearance.images ?? {}) as ImageSlot[];
      const loaded: Partial<Record<ImageSlot, string>> = {};
      await Promise.all(slots.map(async (slot) => {
        try {
          const u = await personaImageUrl(p.id, slot);
          made.push(u);
          loaded[slot] = u;
        } catch { /* a missing picture just falls back to 平常 */ }
      }));
      if (alive) setUrls(loaded);
    }).catch(() => { if (alive) { setCard(null); onAvailable(false); } });
    return () => { alive = false; made.forEach((u) => URL.revokeObjectURL(u)); setUrls({}); };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [personaId]);

  // Go back to the 「平常」 picture a while after the last emotion.
  useEffect(() => {
    if (!mood) return;
    setNow(Date.now());
    const t = window.setTimeout(() => setNow(Date.now()), EMOTION_MS + 50);
    return () => window.clearTimeout(t);
  }, [mood]);

  if (!card || card.appearance.kind === 'none') return null;

  const emotion = mood && now - mood.at < EMOTION_MS ? (mood.emotion as ImageSlot) : null;
  const src = (emotion && urls[emotion]) || urls.default;
  const model = card.appearance.kind === 'live2d' ? card.appearance.live2d : undefined;

  return (
    <aside className="persona-panel" aria-label={`角色：${card.name}`}>
      <div className={`persona-panel-box${model ? ' live2d' : ''}`}>
        {card.appearance.kind === 'image' && src && <img src={src} alt={card.name} />}
        {card.appearance.kind === 'image' && !src && <span className="note">到設定 → 角色上傳圖片</span>}
        {model && <Live2DView personaId={card.id} settingsName={model} emotion={emotion} />}
        {card.appearance.kind === 'live2d' && !model && <span className="note">到設定 → 角色上傳 Live2D 模型</span>}
      </div>
      <div className="persona-panel-bar">
        <span className="persona-panel-name" title={card.name}>{card.name}</span>
        {window.butler && (
          <button className="icon-btn" title={petOpen ? '關閉桌面上的角色視窗' : '彈出到桌面（Live2D、語音）'}
            onClick={() => (petOpen ? window.butler!.closePet() : window.butler!.openPet())}>{petOpen ? '⇲' : '⇱'}</button>
        )}
        <button className="icon-btn" title="收起" onClick={onCollapse}>—</button>
      </div>
    </aside>
  );
}
