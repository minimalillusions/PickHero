"""A player's own file at the tempo chosen for it in the library.

A file can be written far too fast or too slow to practise, and the practice
control only goes from 25 % to 100 % of what is written. So the library sets
the file's own tempo -- what 100 % means -- and the preview and the piece
both play at it. What the progress keeps in milliseconds moves along, so a
resume point or a saved passage still covers the same bars.
"""
import shutil
from pathlib import Path

import pygame
import pytest

from pickhero import library
from pickhero.audio.midi_playback import NOTE_ON, PROGRAM_CHANGE, BackingTrack, MidiEvent
from pickhero.config import Config
from pickhero.file_tempo import MAX_BPM, MIN_BPM, at_scale, stepped_bpm
from pickhero.instruments import BASS_UKULELE
from pickhero.progress import ProgressTracker, song_key
from pickhero.tabs.timeline import MeasureInfo, NoteEvent, SongMetadata, Timeline
from pickhero.ui.app import App
from pickhero.ui.colors import set_look
from pickhero.ui.scrolling import PlayingScreen
from tests.test_library_catalogue import browser, click, key  # noqa: F401 -- the fixture
from tests.test_language_and_preview import FakeJob, FakePlayer, own_file  # noqa: F401
from tests.test_practice_persistence import context, session, stats

FIXTURES = Path(__file__).parent / "fixtures"
KEY = "song-v3|bass_ukulele|1|" + "a" * 64


def score():
    notes = [NoteEvent(0, 500, 40, 4, 0, 0), NoteEvent(1000, 250, 45, 3, 0, 0),
             NoteEvent(2500, 500, 43, 4, 3, 1)]
    measures = [MeasureInfo(0, 0, 2000), MeasureInfo(1, 2000, 4000)]
    return Timeline(notes, SongMetadata(title="Riff", tempo=120), measures,
                    tempo_changes=[(2000, 90)])


def test_a_score_at_another_tempo_keeps_its_bars_and_notes():
    written = score()
    fast = written.scaled(2)
    assert ([(n.midi_note, n.string, n.fret, n.measure) for n in fast.notes]
            == [(n.midi_note, n.string, n.fret, n.measure) for n in written.notes])
    assert [n.timestamp_ms for n in fast.notes] == [0, 500, 1250]
    assert [n.duration_ms for n in fast.notes] == [250, 125, 250]
    assert [(m.start_ms, m.end_ms) for m in fast.measures] == [(0, 1000), (1000, 2000)]
    # The tempo change moves with its bar and keeps its proportion.
    assert fast.metadata.tempo == 240
    assert fast.beat_duration_at(500) == 250
    assert fast.beat_duration_at(1500) == pytest.approx(60_000 / 180)
    assert (len(fast.beats_in_range(0, fast.duration_ms))
            == len(written.beats_in_range(0, written.duration_ms)))
    assert written.scaled(1) is written


def test_a_tempo_the_limits_refuse_leaves_the_score_as_written():
    written = score()
    assert at_scale(written, None, 1000) == (written, None)
    with pytest.raises(ValueError):
        written.scaled(0)


def test_the_backing_moves_with_the_score_and_keeps_its_instruments():
    backing = BackingTrack([MidiEvent(-1.0, 9, PROGRAM_CHANGE, 0),
                            MidiEvent(0.0, 9, NOTE_ON, 36, 90),
                            MidiEvent(1000.0, 9, NOTE_ON, 38, 90)])
    slow = at_scale(score(), backing, .5)[1]
    assert [event.timestamp_ms for event in slow.events] == [-1.0, 0.0, 2000.0]


@pytest.mark.parametrize("bpm,direction,expected", [
    (96, 1, 100), (96, -1, 95), (95, -1, 90), (95, 1, 100),
    (400, -1, MAX_BPM), (400, 1, 400), (10, 1, MIN_BPM), (10, -1, 10),
    (MAX_BPM, 1, MAX_BPM), (MIN_BPM, -1, MIN_BPM)])
def test_steps_land_on_round_tempos_and_never_push_a_file_further_out(bpm, direction, expected):
    assert stepped_bpm(bpm, direction) == expected


def test_choosing_a_tempo_moves_everything_kept_in_milliseconds():
    tracker = ProgressTracker()
    tracker.save_session(KEY, session())
    tracker.save_passage(KEY, "Refrain", session())
    tracker.record_section_result(KEY, stats(), context(start_ms=1000, end_ms=4000))
    assert tracker.set_tempo_scale(KEY, 2)

    def kept(tracker):
        state = tracker.get_session(KEY)
        passage = tracker.saved_passages(KEY)[0]["state"]
        section = tracker.get_best(KEY).section_attempts[0]
        return ((state["position_ms"], state["loop_start_ms"], state["loop_end_ms"]),
                (passage["loop_start_ms"], passage["loop_end_ms"]),
                (section["start_ms"], section["end_ms"]))

    # Twice the tempo: every moment comes at half the milliseconds.
    assert kept(tracker) == ((1250, 500, 2000), (500, 2000), (500, 2000))
    reloaded = ProgressTracker()
    assert reloaded.tempo_scale(KEY) == 2 and kept(reloaded) == kept(tracker)
    # Back to the written tempo, back to the written times.
    assert reloaded.set_tempo_scale(KEY, 1.0)
    assert kept(reloaded) == ((2500, 1000, 4000), (1000, 4000), (1000, 4000))


@pytest.mark.parametrize("scale", [0, -1, 1e6, float("nan"), "2"])
def test_a_tempo_that_is_not_one_is_refused(scale):
    tracker = ProgressTracker()
    assert not tracker.set_tempo_scale(KEY, scale)
    assert not tracker.set_tempo_scale("", 2)
    assert tracker.tempo_scale(KEY) == 1.0


def test_a_file_plays_at_the_tempo_chosen_for_it(tmp_path, monkeypatch):
    monkeypatch.setattr(PlayingScreen, "_init_midi_player", lambda self, track: None)
    monkeypatch.setattr(PlayingScreen, "_start_capture_only", lambda self: None)
    path = tmp_path / "riff.gp5"
    shutil.copy(FIXTURES / "notes.gp5", path)
    app = App(Config(instrument="guitar", songs_dir=str(tmp_path)))
    app._load_song(path, track_index=0)
    written = app._playing_screen._timeline
    key = song_key(path, "guitar", 0, content_id=library.content_identity(path))
    assert app._progress.set_tempo_scale(key, .5)
    app._load_song(path, track_index=0)
    slow = app._playing_screen._timeline
    assert slow.metadata.tempo == pytest.approx(written.metadata.tempo / 2)
    assert ([n.timestamp_ms for n in slow.notes]
            == pytest.approx([n.timestamp_ms * 2 for n in written.notes]))
    assert [n.midi_note for n in slow.notes] == [n.midi_note for n in written.notes]


def test_the_library_sets_a_files_tempo_and_the_preview_follows(browser, monkeypatch):  # noqa: F811
    FakeJob.started = []
    monkeypatch.setattr("pickhero.import_jobs.ImportJob", FakeJob)
    menu = browser
    key(menu, pygame.K_3)
    song = menu._sync_catalogue()
    written = song.bpm
    assert menu._file_tempo(song) == (written, written)
    menu.catalogue.detail_open = True
    surface = pygame.Surface((1280, 720))
    click(menu, surface, "tempo.down")
    slower = stepped_bpm(written, -1)
    assert menu._file_tempo(song) == (slower, written)
    menu.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_PLUS, unicode="+", mod=0))
    menu.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_PLUS, unicode="+", mod=0))
    faster = stepped_bpm(stepped_bpm(slower, 1), 1)
    assert menu._file_tempo(song) == (faster, written)
    assert menu._progress.tempo_scale(menu._key_for(song)) == faster / written
    # The preview loads at that tempo.
    key(menu, pygame.K_SPACE)
    assert menu.catalogue._job_scale == faster / written


def test_only_own_files_offer_a_tempo(browser):  # noqa: F811
    menu = browser
    menu.catalogue.detail_open = True
    surface = pygame.Surface((1280, 720))
    for category in (pygame.K_1, pygame.K_2):
        key(menu, category)
        menu.render(surface)
        assert menu._file_tempo(menu._sync_catalogue()) is None
        assert "tempo.up" not in menu._button_rects
        menu.handle_event(pygame.event.Event(pygame.KEYDOWN, key=pygame.K_PLUS, unicode="+", mod=0))
        assert not any(record.tempo_scale != 1 for record in menu._progress._data.values())


@pytest.mark.parametrize("look", ["studio", "stage", "hifi"])
@pytest.mark.parametrize("size", [(1280, 720), (640, 480), (320, 240)])
def test_the_tempo_row_fits_every_look_and_size(browser, look, size):  # noqa: F811
    menu = browser
    set_look(look)
    key(menu, pygame.K_3)
    menu.catalogue.detail_open = True
    surface = pygame.Surface(size)
    # Small windows scroll everything below the title; the row is reached
    # the same way as the rest of the details.
    for _ in range(60):
        menu.render(surface)
        if menu._button_rects.get("tempo.down"):
            break
        menu._catalogue_action("details.down")
    down, up = menu._button_rects["tempo.down"][0], menu._button_rects["tempo.up"][0]
    bounds = surface.get_rect()
    assert bounds.contains(down) and bounds.contains(up) and not down.colliderect(up)
    assert down.width >= 28 and up.width >= 28


def test_a_preview_at_another_tempo_needs_no_second_load(own_file):  # noqa: F811
    catalogue, song = own_file
    catalogue.toggle_preview(song, BASS_UKULELE)
    catalogue._job.done = True
    catalogue.update()
    written = catalogue._demo
    catalogue.toggle_preview(song, BASS_UKULELE)               # stop
    catalogue.toggle_preview(song, BASS_UKULELE, 2.0)          # twice as fast
    fast = catalogue._demo
    assert len(FakeJob.started) == 1 and catalogue.status == "playing"
    notes = [e.timestamp_ms - written.count_in_ms for e in written.track.events
             if e.event_type == NOTE_ON and e.channel == 0]
    quick = [e.timestamp_ms - fast.count_in_ms for e in fast.track.events
             if e.event_type == NOTE_ON and e.channel == 0]
    assert quick == pytest.approx([ms / 2 for ms in notes[:len(quick)]])
