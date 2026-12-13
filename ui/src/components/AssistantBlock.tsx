import type { ReactNode } from 'react';
import type { MemoryNote as Note } from '../api';
import { prettyArgs, toolHint, toolLabel } from '../toolLabels';
import Markdown from './Markdown';
import MemoryNote from './MemoryNote';

export interface ConfirmState {
  reason: 'changes' | 'outbound';
  description: string;
  state: 'pending' | 'sending' | 'approved' | 'denied' | 'expired';
}

export type Part =
  | { kind: 'text'; text: string }
  | { kind: 'thinking'; text: string }
  | {
      kind: 'tool';
      id: string;
      name: string;
      server: string | null;
      tool: string;
      args: unknown;
      result?: { ok: boolean; summary: string };
      confirm?: ConfirmState;
    };

interface Props {
  parts: Part[];
  streaming?: boolean;
  error?: string;
  onConfirm?: (id: string, approve: boolean) => void;
  /** What this turn remembered (meta.memory of the reply). */
  memory?: Note;
  onOpenMemory?: () => void;
}

const REASON_TEXT: Record<ConfirmState['reason'], string> = {
  changes: '助理想執行會改變內容的動作，需要你同意。',
  outbound: '這段對話裡有你的私人資料（檔案、信件、行程或記憶），也有別人寫的內容（網頁、信件等），裡面可能藏著惡意指令。助理想把它自己組出的內容送到外部網路，資料可能因此外流。確定要繼續嗎？',
};

function ConfirmCard({ part, onConfirm }: { part: Extract<Part, { kind: 'tool' }>; onConfirm?: Props['onConfirm'] }) {
  const c = part.confirm!;
  const args = (part.args && typeof part.args === 'object' ? part.args : {}) as Record<string, unknown>;
  const isWrite = part.name === 'files__write_text_file';
  let body: ReactNode;
  if (isWrite) {
    body = (
      <>
        <div className="confirm-field"><span>檔案</span><code>{String(args.path ?? '')}</code></div>
        {args.overwrite === true && <div className="confirm-warn">⚠ 會覆蓋已經存在的檔案</div>}
        <pre className="confirm-preview">{String(args.content ?? '')}</pre>
      </>
    );
  } else {
    body = <pre className="confirm-preview">{prettyArgs(part.args)}</pre>;
  }
  return (
    <div className={`confirm-card ${c.reason}`} role="alertdialog" aria-label="需要你確認">
      <div className="confirm-title">需要你確認：{toolLabel(part.name, part.server, part.tool)}</div>
      <p className="confirm-reason">{REASON_TEXT[c.reason]}</p>
      {body}
      {c.state === 'pending' || c.state === 'sending' ? (
        <div className="btn-row">
          <button className="btn-secondary" disabled={c.state === 'sending'} onClick={() => onConfirm?.(part.id, false)}>拒絕</button>
          <button className="send-btn" disabled={c.state === 'sending'} onClick={() => onConfirm?.(part.id, true)}>允許</button>
        </div>
      ) : (
        <div className={`confirm-done ${c.state}`}>
          {c.state === 'approved' ? '✓ 已允許' : c.state === 'denied' ? '✕ 已拒絕' : '這個確認已經失效'}
        </div>
      )}
    </div>
  );
}

function ToolStep({ part, onConfirm }: { part: Extract<Part, { kind: 'tool' }>; onConfirm?: Props['onConfirm'] }) {
  const hint = toolHint(part.args);
  const status = part.result ? (part.result.ok ? '✓' : '✕') : part.confirm?.state === 'pending' ? '?' : '…';
  const cls = part.result ? (part.result.ok ? 'ok' : 'fail') : 'running';
  return (
    <div className="tool-step-wrap">
      <details className={`tool-step ${cls}`}>
        <summary>
          <span className="tool-status">{status}</span>
          <span className="tool-name">{toolLabel(part.name, part.server, part.tool)}</span>
          {hint && <span className="tool-hint">{hint}</span>}
        </summary>
        <div className="tool-body">
          <div className="tool-label">參數</div>
          <pre>{prettyArgs(part.args)}</pre>
          {part.result && (
            <>
              <div className="tool-label">{part.result.ok ? '結果' : '錯誤'}</div>
              <pre>{part.result.summary}</pre>
            </>
          )}
        </div>
      </details>
      {part.confirm && <ConfirmCard part={part} onConfirm={onConfirm} />}
    </div>
  );
}

export default function AssistantBlock({ parts, streaming, error, onConfirm, memory, onOpenMemory }: Props) {
  const last = parts[parts.length - 1];
  const waiting = streaming && (!last || last.kind === 'tool' && !!last.result);
  return (
    <div className="msg assistant">
      <div className="bubble">
        {parts.map((p, i) => {
          if (p.kind === 'text') {
            const live = streaming && i === parts.length - 1;
            return <div key={i} className={live ? 'cursor' : ''}><Markdown text={p.text} /></div>;
          }
          if (p.kind === 'thinking') {
            const live = streaming && i === parts.length - 1;
            return (
              <details key={i} className="thinking-block" open={live}>
                <summary>{live ? '思考中…' : '思考過程'}</summary>
                <div className="thinking-text">{p.text}</div>
              </details>
            );
          }
          return <ToolStep key={p.id} part={p} onConfirm={onConfirm} />;
        })}
        {waiting && <span className="thinking cursor">{last ? '繼續處理中' : '思考中'}</span>}
        {error && <div className="msg-error">⚠ {error}</div>}
        <MemoryNote note={memory} onOpenMemory={onOpenMemory} />
      </div>
    </div>
  );
}
