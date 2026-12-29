// Clipmint: exact video frames for export, decoded in order with WebCodecs (no per-frame seeking).
// Seeking a <video> for every frame costs 100–400 ms each; decoding forward costs a few ms.
// Works for MP4/MOV with a codec the browser can decode; returns null otherwise (the exporter then seeks instead).
(() => {
  const txt = (b, o, n) => String.fromCharCode(...b.subarray(o, o + n));

  async function topBoxes(file) {
    const boxes = []; let off = 0;
    while (off + 8 <= file.size && boxes.length < 200000) {
      const h = new Uint8Array(await file.slice(off, off + 16).arrayBuffer());
      const dv = new DataView(h.buffer);
      let size = dv.getUint32(0); const type = txt(h, 4, 4);
      if (size === 1) size = Number(dv.getBigUint64(8)); else if (size === 0) size = file.size - off;
      if (size < 8 || !/^[\x20-\x7e]{4}$/.test(type)) break;
      boxes.push({ type, off, size }); off += size;
    }
    return boxes;
  }
  function describe(entry) {
    const box = entry.avcC || entry.hvcC || entry.vpcC || entry.av1C;
    if (!box) return undefined;
    const DS = window.DataStream || (window.MP4Box && MP4Box.DataStream);
    const st = new DS(undefined, 0, DS.BIG_ENDIAN);
    box.write(st);
    return new Uint8Array(st.buffer, 8); // drop the box header
  }

  async function open(file) {
    if (!window.MP4Box || !window.VideoDecoder) return null;
    const head = new Uint8Array(await file.slice(0, 12).arrayBuffer());
    if (!['ftyp', 'moov', 'mdat', 'free', 'wide'].includes(txt(head, 4, 4))) return null;
    const boxes = await topBoxes(file), moov = boxes.find((b) => b.type === 'moov');
    if (!moov) return null;
    const mp4 = MP4Box.createFile(); let info = null; mp4.onReady = (i) => { info = i; };
    const ftyp = boxes.find((b) => b.type === 'ftyp');
    if (ftyp) { const ab = await file.slice(ftyp.off, ftyp.off + ftyp.size).arrayBuffer(); ab.fileStart = ftyp.off; mp4.appendBuffer(ab); }
    const mb = await file.slice(moov.off, moov.off + moov.size).arrayBuffer(); mb.fileStart = moov.off; mp4.appendBuffer(mb); mp4.flush();
    const track = info && info.videoTracks && info.videoTracks[0];
    if (!track) return null;
    const m = track.matrix || [];
    if (m.length >= 5 && (m[1] !== 0 || m[3] !== 0 || m[0] < 0 || m[4] < 0)) return null; // rotated phone video: let the player handle rotation
    const trak = mp4.getTrackById(track.id), entry = trak.mdia.minf.stbl.stsd.entries[0];
    const samples = trak.samples || [];
    if (!samples.length) return null;
    const cfg = { codec: track.codec.startsWith('vp08') ? 'vp8' : track.codec, codedWidth: track.video.width, codedHeight: track.video.height, description: describe(entry), hardwareAcceleration: 'no-preference' };
    try { if (!(await VideoDecoder.isConfigSupported(cfg)).supported) return null; } catch { return null; }
    return new Reader(file, cfg, samples, trak.mdia.mdhd.timescale);
  }

  class Reader {
    constructor(file, cfg, samples, ts) {
      this.file = file; this.cfg = cfg; this.samples = samples; this.ts = ts;
      this.frames = []; this.err = null; this.next = 0; this.dec = null; this.lastT = -1; this.flushed = false;
      this.keyIdx = samples.map((s, i) => (s.is_sync ? i : -1)).filter((i) => i >= 0);
    }
    reset(t) {
      for (const f of this.frames) f.close(); this.frames = [];
      if (this.dec) try { this.dec.close(); } catch {}
      this.dec = new VideoDecoder({ output: (f) => this.frames.push(f), error: (e) => { this.err = e; } });
      this.dec.configure(this.cfg);
      const want = t * this.ts;
      let k = this.keyIdx[0] || 0;
      for (const i of this.keyIdx) { if (this.samples[i].cts <= want) k = i; else break; }
      this.next = k; this.flushed = false;
    }
    async feed() { // decode the next run of samples (contiguous bytes, up to 4 MB)
      const S = this.samples; if (this.next >= S.length) { if (!this.flushed) { this.flushed = true; await this.dec.flush(); } return false; }
      let j = this.next, end = S[j].offset + S[j].size;
      while (j + 1 < S.length && j - this.next < 30 && S[j + 1].offset >= end && S[j + 1].offset - end < (1 << 20) && S[j + 1].offset + S[j + 1].size - S[this.next].offset < (4 << 20)) { j++; end = S[j].offset + S[j].size; }
      const base = S[this.next].offset, buf = new Uint8Array(await this.file.slice(base, end).arrayBuffer());
      for (let k = this.next; k <= j; k++) {
        const s = S[k];
        this.dec.decode(new EncodedVideoChunk({ type: s.is_sync ? 'key' : 'delta', timestamp: Math.round((s.cts / this.ts) * 1e6), duration: Math.round((s.duration / this.ts) * 1e6), data: buf.subarray(s.offset - base, s.offset - base + s.size) }));
      }
      this.next = j + 1;
      return true;
    }
    // the frame on screen at time t (seconds). Valid until the next call.
    async frameAt(t) {
      if (this.err) throw this.err;
      const us = t * 1e6;
      if (!this.dec || t < this.lastT - 1e-4 || (this.frames.length && us < this.frames[0].timestamp - 1)) this.reset(t);
      else if (t - this.lastT > 4) this.reset(t); // big jump forward (a cut): restart at the nearest keyframe
      this.lastT = t;
      for (let guard = 0; guard < 4000; guard++) {
        if (this.err) throw this.err;
        this.frames.sort((a, b) => a.timestamp - b.timestamp);
        const after = this.frames.findIndex((f) => f.timestamp > us + 500);
        if (after > 0 || (after === -1 && this.flushed && this.dec.decodeQueueSize === 0 && this.frames.length)) {
          const idx = after > 0 ? after - 1 : this.frames.length - 1;
          for (let i = 0; i < idx; i++) this.frames[i].close();
          this.frames.splice(0, idx);
          return this.frames[0];
        }
        if (after === 0 && this.frames.length) { // decoder is ahead of t (first frame after a keyframe): use it
          return this.frames[0];
        }
        if (this.dec.decodeQueueSize < 8) { const more = await this.feed(); if (!more && this.flushed && !this.frames.length) return null; }
        else await new Promise((r) => setTimeout(r, 1));
        if (this.frames.length > 12) { const keep = this.frames.length - 6; for (let i = 0; i < keep; i++) if (this.frames[i].timestamp < us - 1e5) this.frames[i].close(); this.frames = this.frames.filter((f) => { try { return f.format !== null; } catch { return false; } }); }
        await new Promise((r) => setTimeout(r, 0));
      }
      throw new Error('frame reader stalled');
    }
    close() { for (const f of this.frames) try { f.close(); } catch {} this.frames = []; try { this.dec && this.dec.close(); } catch {} }
  }
  window.FrameReader = { open };
})();
