"""2026-12-10 owner: "distinct whine in the background" - the VoiceStudio narrator's 4.8 kHz vocoder tone is notched out."""
import subprocess
import numpy as np
from studio import tts, media, beat_smoke


def _tone(p, hz):
    raw = subprocess.run([media._bin("ffmpeg"), "-v", "error", "-i", str(p), "-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, np.float32); X = np.abs(np.fft.rfft(x * np.hanning(len(x)))); f = np.fft.rfftfreq(len(x), 1 / 48000)
    return X[(f > hz - 10) & (f < hz + 10)].max() / np.median(X[(f > hz - 800) & (f < hz + 800)])


def _band(p, hz):
    raw = subprocess.run([media._bin("ffmpeg"), "-v", "error", "-i", str(p), "-ac", "1", "-ar", "48000", "-f", "f32le", "-"],
                         capture_output=True).stdout
    x = np.frombuffer(raw, np.float32); X = np.abs(np.fft.rfft(x)); f = np.fft.rfftfreq(len(x), 1 / 48000)
    return float(np.sqrt((X[(f > hz - 300) & (f < hz + 300)] ** 2).mean()))


def test_dewhine_removes_the_tone_and_keeps_speech_band(tmp_path):
    w = tmp_path / "part.wav"
    subprocess.run([media._bin("ffmpeg"), "-v", "error", "-f", "lavfi", "-i", "anoisesrc=d=3:c=pink:a=0.2:r=48000", "-f", "lavfi",
                    "-i", "sine=f=4800:d=3:r=48000", "-filter_complex", "[1]volume=0.05[s];[0][s]amix=2:normalize=0", str(w)], check=True)
    assert _tone(w, 4800) > 8
    before = _band(w, 3000)
    assert tts.dewhine(w) == 1
    assert _tone(w, 4800) < 4
    assert 0.9 < _band(w, 3000) / before < 1.1 and w.stat().st_size > 1000   # the speech band is untouched
    assert "voice-whine" in beat_smoke.CATALOG
