/* Reading replies aloud in the main window (docs/plan-phase4-persona-voice.md, step 6).
 *
 * The reply's spoken summary is split into sentences; each one is synthesised
 * by the backend (POST /tts) while the one before it plays. A Live2D character
 * box registers itself as the "speaker" so it can lip-sync (model.speak);
 * otherwise a plain <audio> element plays the sound. A new reply, a new
 * message or switching conversations stops whatever is playing. */

import { synthesizeSpeech } from './api';

/** Starts one sound file with lip sync, and stops it. */
export type Speaker = { play: (url: string) => void; stop: () => void };

let speaker: Speaker | null = null;
let run = 0;                                    // bumps on every stop: stale work gives up
let controller: AbortController | null = null;
let stopCurrent: (() => void) | null = null;
let audioCtx: AudioContext | null = null;
let sounding = false;                           // a sentence is playing right now

/** Whether a reply is audible right now (voice input stays deaf to it). */
export function isSpeaking(): boolean {
  return sounding;
}

export function setSpeaker(next: Speaker | null) {
  speaker = next;
}

export function stopSpeech() {
  run++;
  controller?.abort();
  controller = null;
  stopCurrent?.();
  stopCurrent = null;
}

/** Sentences to synthesise one by one. Very short pieces are joined to the
 *  next one: the voice model turns a lone 「嗨」 into a breath. */
export function splitSentences(text: string): string[] {
  const pieces = text.replace(/\s+/g, ' ').trim().split(/(?<=[。！？!?；;…])/);
  const out: string[] = [];
  let carry = '';
  for (const piece of pieces) {
    const joined = carry + piece.trim();
    if (!joined) continue;
    if (joined.length < 6) { carry = joined; continue; }
    out.push(joined);
    carry = '';
  }
  if (carry) {
    if (out.length) out[out.length - 1] += carry;
    else out.push(carry);
  }
  return out;
}

async function durationMs(blob: Blob): Promise<number | null> {
  try {
    audioCtx ??= new AudioContext();
    const buffer = await audioCtx.decodeAudioData(await blob.arrayBuffer());
    return buffer.duration * 1000;
  } catch {
    return null;
  }
}

/** Play one sound; resolves when it has finished (or was stopped). */
async function play(blob: Blob, myRun: number): Promise<void> {
  const url = URL.createObjectURL(blob);
  sounding = true;
  try {
    if (speaker) {
      // The engine's own "finished" callback fires too early at times, so the
      // length of the sound decides when the next sentence may start.
      const ms = (await durationMs(blob)) ?? Math.max(1200, blob.size / 44.1);
      if (myRun !== run) return;
      const current = speaker;
      await new Promise<void>((resolve) => {
        const timer = window.setTimeout(resolve, ms + 300);
        stopCurrent = () => { window.clearTimeout(timer); current.stop(); resolve(); };
        try {
          current.play(url);
        } catch (err) {
          console.warn('Live2D speak:', err);
          window.clearTimeout(timer);
          resolve();
        }
      });
    } else {
      const audio = new Audio(url);
      await new Promise<void>((resolve) => {
        audio.onended = () => resolve();
        audio.onerror = () => resolve();
        stopCurrent = () => { audio.pause(); resolve(); };
        audio.play().catch(() => resolve());
      });
    }
  } finally {
    sounding = false;
    stopCurrent = null;
    URL.revokeObjectURL(url);
  }
}

/** Read *text* aloud, replacing anything already playing. Errors go to *onError*. */
export async function speak(text: string, onError: (message: string) => void): Promise<void> {
  stopSpeech();
  const myRun = run;
  const ctl = new AbortController();
  controller = ctl;
  const sentences = splitSentences(text);
  if (!sentences.length) return;

  const fetchOne = (s: string) => synthesizeSpeech(s, ctl.signal);
  let next = fetchOne(sentences[0]);
  for (let i = 0; i < sentences.length; i++) {
    let blob: Blob | null;
    try {
      blob = await next;
    } catch (err) {
      if (myRun === run && (err as Error).name !== 'AbortError') onError((err as Error).message);
      return;
    }
    if (myRun !== run) return;
    if (i + 1 < sentences.length) {
      next = fetchOne(sentences[i + 1]);
      next.catch(() => {});                       // handled when awaited above
    }
    if (blob) await play(blob, myRun);
    if (myRun !== run) return;
  }
  if (controller === ctl) controller = null;
}
