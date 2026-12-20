/**
 * Industrial SCADA Electrical Alarm Buzzer
 * Uses Web Audio API to generate a continuous pulsing hazard buzzer
 * when Reverse Feed Current backflow is detected on isolated transmission towers.
 */
class ReverseFeedBuzzerService {
  private audioCtx: AudioContext | null = null;
  private intervalId: any = null;
  private isRunning = false;

  private getContext(): AudioContext | null {
    if (typeof window === 'undefined') return null;
    if (!this.audioCtx) {
      const AudioContextClass = window.AudioContext || (window as any).webkitAudioContext;
      if (AudioContextClass) {
        this.audioCtx = new AudioContextClass();
      }
    }
    if (this.audioCtx && this.audioCtx.state === 'suspended') {
      this.audioCtx.resume().catch(() => {});
    }
    return this.audioCtx;
  }

  public start(): void {
    if (this.isRunning) return;
    this.isRunning = true;
    this.getContext();

    let step = 0;

    const playAlarmCycle = () => {
      if (!this.isRunning) return;
      const c = this.getContext();
      if (!c) return;

      try {
        const now = c.currentTime;

        // Industrial Dual-Tone Emergency Alert Alarm (alternating Hi-Lo / rising siren chirps)
        const triggerTone = (startOffset: number, dur: number, startFreq: number, endFreq: number) => {
          const oscMain = c.createOscillator();
          const oscHarmonic = c.createOscillator();
          const gain = c.createGain();

          oscMain.type = 'triangle';
          oscMain.frequency.setValueAtTime(startFreq, now + startOffset);
          oscMain.frequency.linearRampToValueAtTime(endFreq, now + startOffset + dur);

          oscHarmonic.type = 'sine';
          oscHarmonic.frequency.setValueAtTime(startFreq * 1.5, now + startOffset);
          oscHarmonic.frequency.linearRampToValueAtTime(endFreq * 1.5, now + startOffset + dur);

          gain.gain.setValueAtTime(0.001, now + startOffset);
          gain.gain.linearRampToValueAtTime(0.24, now + startOffset + 0.02);
          gain.gain.setValueAtTime(0.22, now + startOffset + dur - 0.04);
          gain.gain.exponentialRampToValueAtTime(0.001, now + startOffset + dur);

          oscMain.connect(gain);
          oscHarmonic.connect(gain);
          gain.connect(c.destination);

          oscMain.start(now + startOffset);
          oscHarmonic.start(now + startOffset);
          oscMain.stop(now + startOffset + dur);
          oscHarmonic.stop(now + startOffset + dur);
        };

        if (step % 2 === 0) {
          // Urgent double rising alert chirp (WEE-WEE)
          triggerTone(0.0, 0.16, 840, 1220);
          triggerTone(0.20, 0.16, 920, 1320);
        } else {
          // Deep warning alert tone (WOO)
          triggerTone(0.0, 0.30, 1080, 680);
        }
        step += 1;
      } catch (err) {
        console.warn('[Buzzer] Web Audio error:', err);
      }
    };

    // Play first alert alarm burst immediately, then repeat urgent Hi-Lo alarm cadence
    playAlarmCycle();
    this.intervalId = setInterval(playAlarmCycle, 440);
  }

  public stop(): void {
    this.isRunning = false;
    if (this.intervalId) {
      clearInterval(this.intervalId);
      this.intervalId = null;
    }
  }

  public isActive(): boolean {
    return this.isRunning;
  }
}

export const reverseFeedBuzzer = new ReverseFeedBuzzerService();
