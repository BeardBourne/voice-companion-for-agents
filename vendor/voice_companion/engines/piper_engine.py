#!/usr/bin/env python3
"""Piper, an open text-to-speech engine, as a Voice Companion engine.

This module runs only inside the engine's own Python environment, which
`vc setup piper` builds: it needs numpy and onnxruntime through the piper-tts
wheel. Everything from them is imported late, so merely naming this module
costs nothing.

The model of a voice is read once and kept in memory by the server. The server
opens one sound output for every voice it plays, at 22050 Hz, the rate of the
medium and high voices; a low or extra-low voice of the catalogue speaks at
16000 Hz, and its sound is brought to 22050 Hz (linear interpolation, which
speech of that bandwidth does not suffer from) rather than played at the wrong
speed.
"""
import os
import re

SAMPLE_RATE = 22050
_VOICE = re.compile(r"^[A-Za-z0-9_.-]+$")
# Piper raises every sentence it makes to full scale by itself. A reading is
# made of many fragments, and each one would jump to the top of the scale on
# its own: short ones 8 to 18 dB louder than they were read, with the noise
# that brings, and nothing left for the sound output to use as headroom. One
# gain for the voice keeps one level through a reading and leaves headroom.
# Measured on the voices this copy pins and on Lessac and Claude, in dB, with
# scripts/dev/piper_level.py (any other voice of the catalogue plays at the
# level it is made at):
# the level of the frames that carry speech, over a dozen sentences, without the
# normalization, is Lessac -19.8 dBFS, Alba -25.1, Cori -22.8,
# Davefx -16.8 and Claude -19.9. Each is brought near Lessac's; Cori lands between Lessac and
# Alba as they are heard, with its peak at -1.3 dBFS, since she often follows
# Alba as the voice of other sessions. Davefx starts 3.0 dB above Lessac and
# keeps its peak below full scale; Claude needs no change, its speech already at
# Lessac's level, with its peak at -3.6.
VOICE_GAIN_DB = {"en_GB-alba-medium": 6.0, "en_US-lessac-medium": 0.0, "en_GB-cori-medium": 3.5,
                 "es_ES-davefx-medium": -3.0, "es_MX-claude-high": 0.0}


class Piper:
    sample_rate = SAMPLE_RATE
    # It makes speech faster than it plays, so a longer part is still quick: fewer
    # cuts, fewer audible joins.
    phrase_chars = 400

    def __init__(self, home):
        self.home = home
        self.voices = {}

    def load(self):
        """Read a voice now, so that a broken install is found at setup: the default English voice where it is here,
        else the first voice that is. An engine with no voice (the user removed the last) reads none."""
        from voice_companion import engines
        chosen = engines.PIPER_DEFAULTS.get("en")
        try:
            here = sorted(name[:-len(".onnx")] for name in os.listdir(os.path.join(self.home, "voices"))
                          if name.endswith(".onnx"))
        except OSError:
            here = []
        if chosen not in here:
            chosen = here[0] if here else None
        if chosen:
            self._voice(chosen)

    def _voice(self, voice):
        model = self.voices.get(voice)
        if model is not None:
            return model
        if not _VOICE.match(voice or ""):
            raise ValueError("Piper has no voice named %r" % voice)
        path = os.path.join(self.home, "voices", voice + ".onnx")
        if not os.path.exists(path):
            raise ValueError("Piper has no voice named %r" % voice)
        from piper import PiperVoice
        model = PiperVoice.load(path, config_path=path + ".json")
        rate = model.config.sample_rate
        if not isinstance(rate, int) or not 8000 <= rate <= 48000:
            raise ValueError("Piper voice %s says its rate is %r Hz; it cannot be played." % (voice, rate))
        self.voices[voice] = model
        return model

    def synthesize(self, text, voice, speed, language):
        model = self._voice(voice)  # a bad voice is refused before the model library is needed
        import numpy
        from piper import SynthesisConfig
        # level is set below, once for the voice: Piper's own per-sentence
        # normalization is what makes fragments jump in level and noise
        config = SynthesisConfig(length_scale=float(speed), normalize_audio=False)
        chunks = [chunk.audio_float_array for chunk in model.synthesize(text, syn_config=config)]
        if not chunks:
            return b""
        sound = chunks[0] if len(chunks) == 1 else numpy.concatenate(chunks)
        sound = resampled(sound, model.config.sample_rate, numpy)
        gain = 10.0 ** (VOICE_GAIN_DB.get(voice, 0.0) / 20.0)
        sound = numpy.clip(numpy.multiply(sound, gain), -1.0, 1.0)
        return numpy.ascontiguousarray(sound, dtype="<f4").tobytes()


def resampled(sound, rate, numpy):
    """The samples of a voice of another rate (`rate`, Hz) at SAMPLE_RATE, by linear interpolation; as they are at it."""
    if rate == SAMPLE_RATE or len(sound) < 2:
        return sound
    count = max(1, int(round(len(sound) * SAMPLE_RATE / float(rate))))
    return numpy.interp(numpy.linspace(0.0, len(sound) - 1.0, count), numpy.arange(len(sound)), sound)
