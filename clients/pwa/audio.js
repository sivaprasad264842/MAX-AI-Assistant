// One shared AudioContext for mic capture and speech playback (keeps iOS happy).
let ctx = null;

export function audioCtx() {
  if (!ctx) {
    const AC = window.AudioContext || window.webkitAudioContext;
    ctx = new AC({ latencyHint: "interactive" });
  }
  if (ctx.state === "suspended") ctx.resume().catch(() => {});
  return ctx;
}

export class Player {
  constructor(rate = 24000) {
    this.rate = rate;
    this.next = 0;
    this.sources = new Set();
  }
  play(buf) {
    const c = audioCtx();
    const pcm = new Int16Array(buf);
    if (!pcm.length) return;
    const ab = c.createBuffer(1, pcm.length, this.rate);
    const data = ab.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) data[i] = pcm[i] / 32768;
    const src = c.createBufferSource();
    src.buffer = ab;
    src.connect(c.destination);
    const t = Math.max(c.currentTime + 0.04, this.next);
    src.start(t);
    this.next = t + ab.duration;
    this.sources.add(src);
    src.onended = () => this.sources.delete(src);
  }
  stop() {
    for (const s of this.sources) { try { s.stop(); } catch (_) { /* already stopped */ } }
    this.sources.clear();
    this.next = 0;
  }
  get playing() { return this.sources.size > 0; }
}

export class Mic {
  constructor() { this.stream = null; this.node = null; this.src = null; this.sink = null; }
  get active() { return !!this.stream; }
  async start(onChunk) {
    if (this.stream) return;
    if (!navigator.mediaDevices || !navigator.mediaDevices.getUserMedia) {
      throw new Error("Microphone needs HTTPS (use the Tailscale https:// link) or localhost.");
    }
    const c = audioCtx();
    const stream = await navigator.mediaDevices.getUserMedia({
      audio: { echoCancellation: true, noiseSuppression: true, autoGainControl: true, channelCount: 1 },
    });
    if (!this._loaded) { await c.audioWorklet.addModule("mic-worklet.js"); this._loaded = true; }
    this.stream = stream;
    this.src = c.createMediaStreamSource(stream);
    this.node = new AudioWorkletNode(c, "pcm16");
    this.node.port.onmessage = (e) => onChunk(e.data);
    this.sink = c.createGain();
    this.sink.gain.value = 0; // keep the graph pulling without echoing the mic
    this.src.connect(this.node);
    this.node.connect(this.sink);
    this.sink.connect(c.destination);
  }
  stop() {
    if (!this.stream) return;
    this.stream.getTracks().forEach((t) => t.stop());
    try { this.src.disconnect(); this.node.disconnect(); this.sink.disconnect(); } catch (_) { /* ignore */ }
    this.stream = this.node = this.src = this.sink = null;
  }
}

// Flashlight (Android Chrome): keep a camera track alive with torch on.
let torchTrack = null;
export async function setTorch(on) {
  if (!on) { if (torchTrack) { torchTrack.stop(); torchTrack = null; } return true; }
  const s = await navigator.mediaDevices.getUserMedia({ video: { facingMode: "environment" } });
  const track = s.getVideoTracks()[0];
  const caps = track.getCapabilities ? track.getCapabilities() : {};
  if (!caps.torch) { track.stop(); throw new Error("This browser can't control the flashlight."); }
  await track.applyConstraints({ advanced: [{ torch: true }] });
  torchTrack = track;
  return true;
}
