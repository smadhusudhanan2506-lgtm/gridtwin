/**
 * Industrial SCADA Electrical Alarm Buzzer
 * Uses Web Audio API to generate a continuous pulsing hazard buzzer
 * when Reverse Feed Current backflow is detected on isolated transmission towers.
 */
class ReverseFeedBuzzerService {
  private audioCtx: AudioContext | null = null;
  private intervalId: any = null;
  private isRunning = false;
  private activeOscs: OscillatorNode[] = [];
  private masterGain: GainNode | null = null;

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

  private stopActiveNodes(): void {
    for (const osc of this.activeOscs) {
      try {
        osc.stop();
        osc.disconnect();
      } catch {}
    }
    this.activeOscs = [];
    if (this.masterGain) {
      try {
        this.masterGain.disconnect();
      } catch {}
      this.masterGain = null;
    }
  }

  public start(): void {
    if (this.isRunning) return;
    this.isRunning = true;
    this.getContext();

    const playEmergencySiren = () => {
      if (!this.isRunning) return;
      const c = this.getContext();
      if (!c) return;

      try {
        this.stopActiveNodes();
        const now = c.currentTime;
        const cycleSec = 0.9;

        const filter = c.createBiquadFilter();
        filter.type = 'lowpass';
        filter.frequency.setValueAtTime(2200, now);

        const gain = c.createGain();
        gain.gain.setValueAtTime(0.001, now);
        gain.gain.linearRampToValueAtTime(0.28, now + 0.04);
        gain.gain.setValueAtTime(0.28, now + cycleSec - 0.05);
        gain.gain.exponentialRampToValueAtTime(0.001, now + cycleSec);

        // Dual detuned sawtooth + square oscillators for an unmistakable emergency alarm siren
        const osc1 = c.createOscillator();
        osc1.type = 'sawtooth';
        osc1.frequency.setValueAtTime(550, now);
        osc1.frequency.linearRampToValueAtTime(1350, now + 0.45);
        osc1.frequency.linearRampToValueAtTime(550, now + cycleSec);

        const osc2 = c.createOscillator();
        osc2.type = 'square';
        osc2.frequency.setValueAtTime(554, now);
        osc2.frequency.linearRampToValueAtTime(1358, now + 0.45);
        osc2.frequency.linearRampToValueAtTime(554, now + cycleSec);

        osc1.connect(filter);
        osc2.connect(filter);
        filter.connect(gain);
        gain.connect(c.destination);

        osc1.start(now);
        osc2.start(now);
        osc1.stop(now + cycleSec);
        osc2.stop(now + cycleSec);

        this.activeOscs = [osc1, osc2];
        this.masterGain = gain;
      } catch (err) {
        console.warn('[Buzzer] Web Audio error:', err);
      }
    };

    // Play emergency siren immediately and loop seamlessly every 900ms
    playEmergencySiren();
    this.intervalId = setInterval(playEmergencySiren, 900);
  }

  public stop(): void {
    this.isRunning = false;
    if (this.intervalId) {
      clearInterval(this.intervalId);
      this.intervalId = null;
    }
    this.stopActiveNodes();
  }

  public isActive(): boolean {
    return this.isRunning;
  }
}

export const reverseFeedBuzzer = new ReverseFeedBuzzerService();
