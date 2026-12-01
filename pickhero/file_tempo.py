"""A player's own file at a tempo of their choosing.

Some files are written at a tempo nobody can practise at: a part typed in at
240 BPM, a MIDI file that crawls. The practice control goes from 25 % to
100 % of the written tempo, so it could not make a crawling file faster, and
the preview of a racing one could not be slowed at all.

The library therefore lets the player choose the tempo of the file itself --
what 100 % means. It is kept per score as a factor of the written tempo, and
the score is stretched to it before anything plays, the preview and the
piece alike. Bars and notes stay as written; only time is rescaled.
"""
from __future__ import annotations

import math
from dataclasses import replace

from pickhero.config import log_error

STEP_BPM = 5
MIN_BPM = 20
MAX_BPM = 300


def stepped_bpm(bpm: float, direction: int) -> float:
    """The next multiple of STEP_BPM up or down, kept within MIN_BPM..MAX_BPM.

    A file outside that range can be brought into it, never pushed further out.
    """
    if direction > 0:
        target = max(MIN_BPM, min(MAX_BPM, (math.floor(bpm / STEP_BPM) + 1) * STEP_BPM))
        return max(bpm, target)
    target = min(MAX_BPM, max(MIN_BPM, (math.ceil(bpm / STEP_BPM) - 1) * STEP_BPM))
    return min(bpm, target)


def at_scale(timeline, backing, scale: float):
    """The score and its backing at `scale` times the written tempo.

    Should the stretched score break a limit, it plays as written and the
    log says why; a preview or a piece that will not start helps nobody.
    """
    if scale == 1:
        return timeline, backing
    try:
        timeline = timeline.scaled(scale)
    except ValueError as exc:
        log_error(f"Tempo of this file not applied: {exc}")
        return timeline, backing
    if backing is not None:
        from pickhero.audio.midi_playback import BackingTrack
        backing = BackingTrack([replace(event, timestamp_ms=event.timestamp_ms / scale)
                                if event.timestamp_ms > 0 else event for event in backing.events])
    return timeline, backing
