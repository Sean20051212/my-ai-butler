import { useEffect, useRef, useState } from 'react';

interface Props {
  busy: boolean;
  disabled?: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
}

export default function Composer({ busy, disabled, onSend, onStop }: Props) {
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
        {busy ? (
          <button className="send-btn stop" onClick={onStop} title="停止生成">■ 停止</button>
        ) : (
          <button className="send-btn" onClick={submit} disabled={!text.trim() || disabled}>送出</button>
        )}
      </div>
      <div className="composer-hint">Enter 送出，Shift + Enter 換行。AI 可能會出錯，重要資訊請再確認。</div>
    </div>
  );
}
