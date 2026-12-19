#!/usr/bin/env python3
"""Kokoro, an open text-to-speech model, as a Voice Companion engine.

This module runs only inside the engine's own Python environment, which
`vc setup kokoro` builds: it needs numpy, onnxruntime and the misaki
pronunciation library. Everything it imports from them is imported late, so
merely naming this module costs nothing.

The model takes phonemes, a voice and a speed, and returns sound at 24 kHz.
"""
import json
import os
import re
import shutil
import tempfile

SAMPLE_RATE = 24000
# The model reads at most 510 phoneme tokens at once; the first and the last
# are padding.
MAX_TOKENS = 508
# espeak-ng keeps the path to its data in a buffer of 160 characters and
# quietly falls back to a path that does not exist when ours is longer.
MAX_DATA_PATH = 140
ESPEAK_LANGUAGES = {"e": "es", "f": "fr-fr", "h": "hi", "i": "it", "p": "pt-br"}
SILENCE = 0.004
LEAD_SECONDS = 0.03
TAIL_SECONDS = 0.12
FADE_SECONDS = 0.005


def split_long(text):
    """Cut a phrase in two near its middle, at a comma if there is one."""
    middle = len(text) // 2
    cuts = [match.end() for match in re.finditer(r"[,;:]\s+", text)]
    if not cuts:
        cuts = [match.end() for match in re.finditer(r"\s+", text)]
    if not cuts:
        return [text[:middle], text[middle:]]
    cut = min(cuts, key=lambda position: abs(position - middle))
    return [text[:cut].strip(), text[cut:].strip()]


class Kokoro:
    sample_rate = SAMPLE_RATE
    # The heaviest engine: the sentence is cut sooner, so the first words are heard.
    phrase_chars = 220

    def __init__(self, home):
        self.home = home
        self.model_dir = os.path.join(home, "model")
        self.session = None
        self.vocabulary = {}
        self.phonemizers = {}
        self.styles = {}
        self.np = None

    # --- loading -----------------------------------------------------------------
    def load(self):
        import numpy
        import onnxruntime
        self.np = numpy
        with open(os.path.join(self.model_dir, "tokenizer.json"), "r", encoding="utf-8") as handle:
            self.vocabulary = json.load(handle)["model"]["vocab"]
        self.session = onnxruntime.InferenceSession(
            os.path.join(self.model_dir, "model.onnx"),
            providers=["CPUExecutionProvider"],
        )
        # English is what nearly every reading needs; have it ready.
        self._phonemizer("b")

    def _espeak_data(self):
        """A path to espeak-ng's data that is short enough for it to use."""
        path = os.path.join(self.home, "espeak-ng-data")
        if len(path) <= MAX_DATA_PATH:
            return path
        if hasattr(os, "getuid"):
            owner = str(os.getuid())
        else:
            # Windows has no numeric process owner here; its temporary folder is already per
            # account. Keep a plain name so a domain account or a space cannot break the path.
            owner = re.sub(r"[^A-Za-z0-9_.-]", "_", os.environ.get("USERNAME") or "user")
        short = os.path.join(tempfile.gettempdir(), "vc-espeak-" + owner, "espeak-ng-data")
        if not os.path.isdir(short):
            os.makedirs(os.path.dirname(short), mode=0o700, exist_ok=True)
            shutil.copytree(path, short)
        return short

    def _phonemizer(self, code):
        """The text-to-phoneme function for a voice's language letter."""
        if code in self.phonemizers:
            return self.phonemizers[code]
        from misaki import espeak
        from phonemizer.backend.espeak.wrapper import EspeakWrapper
        EspeakWrapper.set_data_path(self._espeak_data())
        if code in ("a", "b"):
            from misaki import en
            british = code == "b"
            made = en.G2P(trf=False, british=british, fallback=espeak.EspeakFallback(british=british))
        elif code in ESPEAK_LANGUAGES:
            made = espeak.EspeakG2P(language=ESPEAK_LANGUAGES[code])
        else:
            raise ValueError("Kokoro has no pronunciation data for voices starting with %r" % code)
        self.phonemizers[code] = made
        return made

    def _style(self, voice):
        if voice not in self.styles:
            path = os.path.join(self.model_dir, "voices", voice + ".bin")
            if not re.fullmatch(r"[a-z]{2}_[a-z]+", voice) or not os.path.exists(path):
                raise ValueError("Kokoro has no voice named %r" % voice)
            self.styles[voice] = self.np.fromfile(path, dtype=self.np.float32).reshape(-1, 1, 256)
        return self.styles[voice]

    # --- speaking ------------------------------------------------------------------
    def _tokens(self, text, voice):
        phonemes = self._phonemizer(voice[:1])(text)[0] or ""
        return [self.vocabulary[symbol] for symbol in phonemes if symbol in self.vocabulary]

    def _run(self, tokens, voice, speed):
        np = self.np
        style = self._style(voice)
        sound = self.session.run(None, {
            "input_ids": np.array([[0] + tokens + [0]], dtype=np.int64),
            "style": style[min(len(tokens), len(style) - 1)],
            "speed": np.array([speed], dtype=np.float32),
        })[0]
        return np.asarray(sound, dtype=np.float32).reshape(-1)

    def _trim(self, sound):
        """Cut the silence the model puts around a phrase down to a short, even
        amount, so that our own pauses decide the rhythm."""
        np = self.np
        loud = np.flatnonzero(np.abs(sound) > SILENCE)
        if loud.size == 0:
            return sound[:0]
        start = max(0, int(loud[0]) - int(SAMPLE_RATE * LEAD_SECONDS))
        end = min(len(sound), int(loud[-1]) + int(SAMPLE_RATE * TAIL_SECONDS))
        cut = sound[start:end].copy()
        fade = min(int(SAMPLE_RATE * FADE_SECONDS), len(cut) // 2)
        if fade:
            ramp = np.linspace(0.0, 1.0, fade, dtype=np.float32)
            cut[:fade] *= ramp
            cut[-fade:] *= ramp[::-1]
        return cut

    def _pieces(self, text, voice, depth=0):
        tokens = self._tokens(text, voice)
        if len(tokens) <= MAX_TOKENS:
            return [tokens]
        if depth >= 6 or len(text) < 2:
            # Nothing left to cut by: read it in as many runs as it takes.
            return [tokens[start:start + MAX_TOKENS] for start in range(0, len(tokens), MAX_TOKENS)]
        pieces = []
        for part in split_long(text):
            if part:
                pieces.extend(self._pieces(part, voice, depth + 1))
        return pieces

    def synthesize(self, text, voice, speed, language):
        np = self.np
        sounds = [self._trim(self._run(tokens, voice, speed))
                  for tokens in self._pieces(text, voice) if tokens]
        if not sounds:
            return b""
        sound = sounds[0] if len(sounds) == 1 else np.concatenate(sounds)
        return np.clip(sound, -1.0, 1.0).astype("<f4").tobytes()
