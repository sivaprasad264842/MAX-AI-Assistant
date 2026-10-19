// Captures mic audio, low-passes, resamples to 16 kHz mono int16 and posts ~64 ms chunks.
class PCM16Processor extends AudioWorkletProcessor {
  constructor() {
    super();
    this.ratio = sampleRate / 16000;
    this.alpha = 1 - Math.exp((-2 * Math.PI * 7000) / sampleRate); // one-pole low-pass ~7 kHz
    this.lp = 0;
    this.prev = 0;
    this.t = 0;
    this.out = new Int16Array(1024);
    this.n = 0;
  }
  process(inputs) {
    const ch = inputs[0] && inputs[0][0];
    if (!ch) return true;
    for (let k = 0; k < ch.length; k++) {
      this.lp += this.alpha * (ch[k] - this.lp);
      const cur = this.lp;
      // emit every output sample whose position falls between prev and cur
      while (this.t <= 1) {
        const s = this.prev + (cur - this.prev) * this.t;
        const v = Math.max(-1, Math.min(1, s));
        this.out[this.n++] = v < 0 ? v * 0x8000 : v * 0x7fff;
        if (this.n === this.out.length) {
          this.port.postMessage(this.out.buffer, [this.out.buffer]);
          this.out = new Int16Array(1024);
          this.n = 0;
        }
        this.t += this.ratio;
      }
      this.t -= 1;
      this.prev = cur;
    }
    return true;
  }
}
registerProcessor("pcm16", PCM16Processor);
