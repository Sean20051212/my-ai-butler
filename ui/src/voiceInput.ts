/* Voice input for the main window (docs/plan-phase4-persona-voice.md, step 7).
 *
 * The microphone is read as raw samples; a small energy detector (the same
 * idea as the pet window's) finds where speech starts and ends. Each finished
 * utterance becomes a WAV file for POST /stt. A little audio from just before
 * the start is kept, so the first syllable isn't cut off.
 *
 *  - "once": the 🎤 button. Listens for one utterance, then turns off.
 *  - hands-free: keeps listening after each utterance until switched off.
 *
 * While a reply is being read aloud the detector is deaf (the speakers would
 * trigger it), unless barge-in is on (meant for headphones): then talking
 * over the reply needs a longer stretch of sound. */

export type MicState = 'off' | 'listening' | 'speaking';

export interface MicCallbacks {
  onState: (state: MicState) => void;
  /** The user started talking (the caller stops the reply being read). */
  onSpeechStart: () => void;
  onUtterance: (wav: Blob) => void;
  /** Nothing was said in "once" mode, or the microphone failed. */
  onNotice: (message: string) => void;
}

export interface MicOptions {
  handsFree: boolean;
  bargeIn: boolean;
  /** Whether a reply is being read aloud right now. */
  isPlaying: () => boolean;
}

const CFG = {
  threshold: 0.006,     // RMS that counts as sound (same as the pet window)
  startMs: 60,          // this much sound starts an utterance…
  bargeStartMs: 160,    // …or this much while a reply is being read (barge-in)
  endMs: 800,           // this much quiet ends it
  prerollMs: 300,       // audio kept from before the start
  graceMs: 400,         // still "playing" this long after the reply's sound stops
  minVoicedMs: 250,     // shorter than this is noise, not speech
  maxMs: 60_000,        // one utterance at most
  onceTimeoutMs: 8_000, // "once" mode gives up when nothing is said
};

export function micSupported(): boolean {
  return !!navigator.mediaDevices?.getUserMedia && typeof AudioContext !== 'undefined';
}

export class Mic {
  private stream: MediaStream | null = null;
  private ctx: AudioContext | null = null;
  private proc: ScriptProcessorNode | null = null;
  private state: MicState = 'off';
  private ring: Float32Array[] = [];
  private ringMs = 0;
  private captured: Float32Array[] = [];
  private loudMs = 0;
  private quietMs = 0;
  private voicedMs = 0;
  private capturedMs = 0;
  private playingUntil = 0;
  private startedAt = 0;
  private opts: MicOptions | null = null;

  constructor(private cb: MicCallbacks) {}

  get active() {
    return this.state !== 'off';
  }

  setOptions(opts: Partial<MicOptions>) {
    if (this.opts) this.opts = { ...this.opts, ...opts };
  }

  async start(opts: MicOptions): Promise<void> {
    this.stop();
    this.opts = opts;
    try {
      this.stream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true },
      });
    } catch (err) {
      this.opts = null;
      const name = (err as Error).name;
      this.cb.onNotice(name === 'NotAllowedError' ? '沒有麥克風權限，請到系統設定允許這個程式使用麥克風'
        : name === 'NotFoundError' ? '找不到麥克風' : `麥克風打不開：${(err as Error).message}`);
      return;
    }
    if (!this.opts) { this.releaseStream(); return; }        // stopped while asking
    this.ctx = new AudioContext();
    const source = this.ctx.createMediaStreamSource(this.stream);
    // ScriptProcessor is old but needs no extra script file (an AudioWorklet
    // module would need its own file under our CSP); 2048 samples ≈ 43 ms.
    this.proc = this.ctx.createScriptProcessor(2048, 1, 1);
    const mute = this.ctx.createGain();
    mute.gain.value = 0;
    source.connect(this.proc);
    this.proc.connect(mute);
    mute.connect(this.ctx.destination);
    this.proc.onaudioprocess = (e) => this.onFrame(e.inputBuffer.getChannelData(0));
    this.startedAt = performance.now();
    this.resetUtterance();
    this.setState('listening');
  }

  /** Stop listening. In the middle of an utterance, *send* keeps what was said so far. */
  stop(send = false) {
    if (send && this.state === 'speaking') this.finish();
    if (this.proc) this.proc.onaudioprocess = null;
    this.proc?.disconnect();
    this.proc = null;
    this.ctx?.close().catch(() => {});
    this.ctx = null;
    this.releaseStream();
    this.opts = null;
    this.setState('off');
  }

  private releaseStream() {
    this.stream?.getTracks().forEach((t) => t.stop());
    this.stream = null;
  }

  private setState(next: MicState) {
    if (next === this.state) return;
    this.state = next;
    this.cb.onState(next);
  }

  private resetUtterance() {
    this.ring = [];
    this.ringMs = 0;
    this.captured = [];
    this.loudMs = 0;
    this.quietMs = 0;
    this.voicedMs = 0;
    this.capturedMs = 0;
  }

  private onFrame(input: Float32Array) {
    const opts = this.opts;
    if (!opts || !this.ctx) return;
    const frame = new Float32Array(input);              // the buffer is reused by the browser
    const ms = (frame.length / this.ctx.sampleRate) * 1000;
    let sum = 0;
    for (let i = 0; i < frame.length; i++) sum += frame[i] * frame[i];
    const loud = Math.sqrt(sum / frame.length) >= CFG.threshold;
    const now = performance.now();

    if (this.state === 'listening') {
      if (opts.isPlaying()) this.playingUntil = now + CFG.graceMs;
      const audible = now < this.playingUntil;
      // Keep a short look-back so the start of the word is included.
      this.ring.push(frame);
      this.ringMs += ms;
      while (this.ringMs > CFG.prerollMs && this.ring.length > 1) this.ringMs -= (this.ring.shift()!.length / this.ctx.sampleRate) * 1000;

      if (audible && !opts.bargeIn) { this.loudMs = 0; return; }
      this.loudMs = loud ? this.loudMs + ms : 0;
      if (this.loudMs >= (audible ? CFG.bargeStartMs : CFG.startMs)) {
        this.captured = this.ring;
        this.capturedMs = this.ringMs;
        this.ring = [];
        this.ringMs = 0;
        this.voicedMs = this.loudMs;
        this.quietMs = 0;
        this.setState('speaking');
        this.cb.onSpeechStart();
        return;
      }
      if (!opts.handsFree && now - this.startedAt > CFG.onceTimeoutMs) {
        this.cb.onNotice('沒有聽到聲音');
        this.stop();
      }
      return;
    }

    if (this.state === 'speaking') {
      this.captured.push(frame);
      this.capturedMs += ms;
      if (loud) { this.voicedMs += ms; this.quietMs = 0; } else this.quietMs += ms;
      if (this.quietMs >= CFG.endMs || this.capturedMs >= CFG.maxMs) this.finish();
    }
  }

  /** An utterance ended: hand it over, then keep listening (hands-free) or turn off. */
  private finish() {
    const sampleRate = this.ctx?.sampleRate ?? 48000;
    const chunks = this.captured;
    const voiced = this.voicedMs;
    const handsFree = this.opts?.handsFree ?? false;
    this.resetUtterance();
    if (voiced >= CFG.minVoicedMs) this.cb.onUtterance(encodeWav(chunks, sampleRate));
    else if (!handsFree) this.cb.onNotice('太短了，沒聽清楚');
    if (handsFree && this.opts) {
      this.startedAt = performance.now();
      this.setState('listening');
    } else {
      this.stop();
    }
  }
}

/** 16-bit mono WAV; 48/32 kHz is averaged down to 16 kHz (what whisper uses) to keep uploads small. */
export function encodeWav(chunks: Float32Array[], sampleRate: number): Blob {
  let total = 0;
  for (const c of chunks) total += c.length;
  const factor = sampleRate > 16000 && sampleRate % 16000 === 0 ? sampleRate / 16000 : 1;
  const rate = sampleRate / factor;
  const n = Math.floor(total / factor);
  const buf = new ArrayBuffer(44 + n * 2);
  const view = new DataView(buf);
  const text = (o: number, s: string) => { for (let i = 0; i < s.length; i++) view.setUint8(o + i, s.charCodeAt(i)); };
  text(0, 'RIFF'); view.setUint32(4, 36 + n * 2, true); text(8, 'WAVE');
  text(12, 'fmt '); view.setUint32(16, 16, true); view.setUint16(20, 1, true); view.setUint16(22, 1, true);
  view.setUint32(24, rate, true); view.setUint32(28, rate * 2, true); view.setUint16(32, 2, true); view.setUint16(34, 16, true);
  text(36, 'data'); view.setUint32(40, n * 2, true);

  let out = 44, acc = 0, count = 0;
  for (const c of chunks) {
    for (let i = 0; i < c.length; i++) {
      acc += c[i];
      if (++count === factor) {
        const s = Math.max(-1, Math.min(1, acc / factor));
        view.setInt16(out, s < 0 ? s * 0x8000 : s * 0x7fff, true);
        out += 2;
        acc = 0;
        count = 0;
        if (out >= 44 + n * 2) return new Blob([buf], { type: 'audio/wav' });
      }
    }
  }
  return new Blob([buf], { type: 'audio/wav' });
}
