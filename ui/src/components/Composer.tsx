import { useEffect, useRef, useState } from 'react';
import type { MicState } from '../voiceInput';

export interface VoiceControls {
  state: MicState;
  mode: 'once' | 'handsFree' | null;
  transcribing: boolean;
  note: string;
  onMic: () => void;
  onHandsFree: () => void;
}

interface Props {
  busy: boolean;
  disabled?: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  /** Microphone buttons (absent when the browser has no microphone support). */
  voice?: VoiceControls;
}

function voiceHint(v: VoiceControls): string | null {
  if (v.note) return v.note;
  if (v.transcribing && v.state !== 'speaking') return '辨識中…';
  if (v.state === 'speaking') return v.mode === 'handsFree' ? '正在聽…' : '正在聽…講完停一下就會送出（再按 🎤 立刻送出）';
  if (v.state === 'listening') return v.mode === 'handsFree' ? '免持對話中：直接說話就好，按 🎧 結束' : '請說話…';
  return null;
}

export default function Composer({ busy, disabled, onSend, onStop, voice }: Props) {
  const [text, setText] = useState('');
  const ref = useRef<HTMLTextAreaElement>(null);

  // Grow with the content up to the CSS max-height.
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${el.scrollHeight}px`;
  }, [text]);

  useEffect(() => {
    if (!busy) ref.current?.focus();
  }, [busy]);

  const submit = () => {
    const value = text.trim();
    if (!value || busy || disabled) return;
    onSend(value);
    setText('');
  };

  return (
    <div className="composer">
      <div className="composer-box">
        <textarea
          ref={ref}
          rows={1}
          value={text}
          placeholder="輸入訊息…"
          aria-label="訊息"
          onChange={(e) => setText(e.target.value)}
          onKeyDown={(e) => {
            // Enter while an IME (e.g. 注音) is composing picks a candidate; never send then.
            if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
              e.preventDefault();
              submit();
            }
          }}
        />
        {voice && (
          <>
            <button className={`mic-btn${voice.mode === 'once' ? ' on' : ''}${voice.state === 'speaking' && voice.mode === 'once' ? ' hearing' : ''}`}
              aria-label="語音輸入" aria-pressed={voice.mode === 'once'} onClick={voice.onMic}
              title={voice.mode === 'once' ? '停止收音（已講的會送出）' : '語音輸入：按一下開始說話，講完自動送出'}>🎤</button>
            <button className={`mic-btn${voice.mode === 'handsFree' ? ' on' : ''}${voice.state === 'speaking' && voice.mode === 'handsFree' ? ' hearing' : ''}`}
              aria-label="免持對話" aria-pressed={voice.mode === 'handsFree'} onClick={voice.onHandsFree}
              title={voice.mode === 'handsFree' ? '結束免持對話' : '免持對話：一直聽，說完一句就送出'}>🎧</button>
          </>
        )}
        {busy ? (
          <button className="send-btn stop" onClick={onStop} title="停止生成">■ 停止</button>
        ) : (
          <button className="send-btn" onClick={submit} disabled={!text.trim() || disabled}>送出</button>
        )}
      </div>
      {voice && voiceHint(voice)
        ? <div className="composer-hint voice" role="status">{voiceHint(voice)}</div>
        : <div className="composer-hint">Enter 送出，Shift + Enter 換行。AI 可能會出錯，重要資訊請再確認。</div>}
    </div>
  );
}
