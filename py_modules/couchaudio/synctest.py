# SPDX-License-Identifier: BSD-3-Clause
# Copyright (c) 2026 8ctet
"""Son de test de synchronisation : un clic net toutes les demi-secondes.

Pourquoi des clics ? Un son bref et percussif rend un décalage audible : à
partir de ~20 ms d'écart entre deux casques, on n'entend plus « clic » mais
« clic-clic ». En réglant le curseur de correction jusqu'à n'entendre qu'un
seul clic, on aligne les casques même s'ils annoncent une latence fausse.

    0 ms          500 ms         1000 ms
    |▲▼▲▼~·______|▲▼▲▼~·______|▲▼▲▼~· …
     clic de 2 kHz, ~4 ms, qui s'éteint très vite
"""

from __future__ import annotations

import math
import struct
import wave

RATE = 48000
PERIOD_S = 0.5
DURATION_S = 15
FREQ_HZ = 2000
AMPLITUDE = 0.3        # 30 % du maximum : audible sans agresser les oreilles
DECAY_S = 0.0015       # constante d'extinction du clic


def _period_frames() -> bytes:
    """Une période (un clic puis du silence), en stéréo 16 bits."""
    n = int(RATE * PERIOD_S)
    click_len = int(RATE * DECAY_S * 6)  # au-delà de 6 constantes : inaudible
    frames = bytearray()
    for i in range(click_len):
        t = i / RATE
        v = AMPLITUDE * math.exp(-t / DECAY_S) * math.sin(2 * math.pi * FREQ_HZ * t)
        sample = int(v * 32767)
        frames += struct.pack("<hh", sample, sample)  # même son à gauche et à droite
    frames += b"\x00\x00\x00\x00" * (n - click_len)
    return bytes(frames)


def write_wav(path: str) -> None:
    """Écrit le fichier de test (15 s, 48 kHz, stéréo)."""
    period = _period_frames()
    with wave.open(path, "wb") as w:
        w.setnchannels(2)
        w.setsampwidth(2)
        w.setframerate(RATE)
        w.writeframes(period * int(DURATION_S / PERIOD_S))
