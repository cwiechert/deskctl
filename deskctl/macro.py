"""Record a person's clicks and key presses, and replay them.

A recording is a CSV file with one row per event (click or key), so it can
be inspected or edited by hand.  Replays repeat the exact positions and the
original timing.
"""

import csv
import logging
import threading
import time
from dataclasses import dataclass
from typing import List, Optional, Tuple, Union

from pynput import keyboard, mouse

from . import _sendinput as _si

__all__ = ["MacroEvent", "Recorder"]

logger = logging.getLogger(__name__)


@dataclass
class MacroEvent:
    """One recorded event: a mouse click or a key press."""

    timestamp: float
    x: int
    y: int
    button: str                # "left" | "right" | "middle" | "" (keys)
    event_type: str = "click"  # "click" | "key"
    key: str = ""              # key name for key events
    duration: float = 0.0      # seconds a key was held; 0 = unknown


class Recorder:
    """Records and replays sequences of clicks and key presses.

    Args:
        record: ``True`` to record; ``False`` to load *filename* for replay.
        filename: CSV file to save to / load from.
        stop_key: Key that ends a recording.

    Examples::

        Recorder(record=True, filename="task.csv").record_and_save(record_keys=True)
        Recorder(record=False, filename="task.csv").reproduce(iterations=3)
    """

    _CSV_FIELDS = ("timestamps", "x_axis", "y_axis", "button", "event_type", "key", "duration")

    # pynput's left / right variants → the name stored in the recording.
    _KEY_ALIASES: dict = {
        "ctrl_l": "ctrl", "ctrl_r": "ctrl",
        "shift_l": "shift", "shift_r": "shift", "shift": "shift",
        "alt_l": "alt", "alt_r": "alt", "alt": "alt",
    }

    _BUTTONS = {mouse.Button.left: "left", mouse.Button.right: "right", mouse.Button.middle: "middle"}

    def __init__(
        self,
        record: bool = False,
        filename: str = "macro.csv",
        stop_key: Union[keyboard.Key, str] = keyboard.Key.esc,
    ):
        self.record = record
        self.filename = filename
        self.stop_key = stop_key
        self.events: List[MacroEvent] = []
        self._held: dict = {}           # keys held while recording → their event
        self._warned_keys: set = set()  # unsupported keys already warned about
        if not self.record:
            self._load_recording()

    # ── Persistence ──────────────────────────────────────────────────────
    def _load_recording(self) -> None:
        """Loads the events of ``self.filename`` into ``self.events``."""
        try:
            with open(self.filename, "r", newline="") as fh:
                reader = csv.DictReader(fh)
                fieldnames = set(reader.fieldnames or [])
                required = {"timestamps", "x_axis", "y_axis", "button"}
                if not required.issubset(fieldnames):
                    raise ValueError(f"CSV missing required columns: {required - fieldnames}")
                has_keys = "event_type" in fieldnames
                self.events = [
                    MacroEvent(
                        timestamp=float(row["timestamps"]),
                        x=int(row["x_axis"]),
                        y=int(row["y_axis"]),
                        button=row["button"],
                        event_type=row.get("event_type", "click") if has_keys else "click",
                        key=row.get("key", "") if has_keys else "",
                        duration=float(row.get("duration") or 0.0),
                    )
                    for row in reader
                ]
                self.events.sort(key=lambda ev: ev.timestamp)
        except FileNotFoundError:
            raise FileNotFoundError(f"Recording file '{self.filename}' not found.")
        except (ValueError, KeyError) as exc:
            raise ValueError(f"Malformed CSV - {exc}") from exc

    def _save_to_csv(self) -> None:
        """Writes ``self.events`` to ``self.filename``."""
        if not self.events:
            logger.warning("No events recorded - CSV not written.")
            return
        with open(self.filename, "w", newline="") as fh:
            writer = csv.DictWriter(fh, fieldnames=self._CSV_FIELDS)
            writer.writeheader()
            for ev in self.events:
                writer.writerow({
                    "timestamps": ev.timestamp,
                    "x_axis": ev.x,
                    "y_axis": ev.y,
                    "button": ev.button,
                    "event_type": ev.event_type,
                    "key": ev.key,
                    "duration": ev.duration,
                })

    def _key_matches(self, key) -> bool:
        """``True`` when *key* is the configured stop key."""
        if isinstance(self.stop_key, keyboard.Key):
            return key == self.stop_key
        try:
            return key.char == self.stop_key
        except AttributeError:
            return key.name == self.stop_key

    # ── Recording ────────────────────────────────────────────────────────
    def _on_click(self, x: int, y: int, button, pressed: bool) -> None:
        """Mouse listener callback: records button presses."""
        name = self._BUTTONS.get(button)
        if pressed and name:
            self.events.append(MacroEvent(timestamp=time.perf_counter(), x=x, y=y, button=name))

    def _on_press(self, key) -> Optional[bool]:
        """Keyboard listener callback (clicks only): ``False`` stops."""
        if self._key_matches(key):
            return False
        return None

    @classmethod
    def _key_name(cls, key) -> Optional[str]:
        """Maps a pynput key to a key name."""
        vk = getattr(key, "vk", None)
        if vk is not None and (0x30 <= vk <= 0x39 or 0x41 <= vk <= 0x5A):
            # The physical key, not .char: Shift/Ctrl turn "a" into "A" or
            # "\x01" and "1" into "!".
            return chr(vk).lower()
        try:
            return key.char  # other printable keys
        except AttributeError:
            raw = key.name   # special keys (shift, ctrl, arrows, ...)
            return cls._KEY_ALIASES.get(raw, raw)

    @staticmethod
    def _key_id(key):
        """Stable identity to pair a press with its release."""
        vk = getattr(key, "vk", None)
        return vk if vk is not None else key

    def _on_press_record(self, key) -> Optional[bool]:
        """Keyboard listener callback: records key presses, stops on stop_key."""
        if self._key_matches(key):
            return False
        key_id = self._key_id(key)
        if key_id in self._held:
            return None  # auto-repeat while the key is held - not a new press
        key_name = self._key_name(key)
        if not key_name:
            return None
        key_name = key_name.lower()
        try:
            key_name = _si.canonical_key(key_name)
        except ValueError:
            # It would make the whole recording unplayable - skip it.
            if key_name not in self._warned_keys:
                self._warned_keys.add(key_name)
                logger.warning("Key %r cannot be replayed (not in the scan-code table) - not recorded.",
                               key_name)
            return None
        ev = MacroEvent(timestamp=time.perf_counter(), x=0, y=0, button="", event_type="key", key=key_name)
        self.events.append(ev)
        self._held[key_id] = ev
        return None

    def _on_release_record(self, key) -> None:
        """Keyboard listener callback: stores how long a key was held."""
        ev = self._held.pop(self._key_id(key), None)
        if ev is not None:
            ev.duration = time.perf_counter() - ev.timestamp

    def record_and_save(self, record_keys: bool = False) -> None:
        """Records clicks (and key presses) until ``stop_key`` is pressed, then
        saves them to ``self.filename``, replacing earlier events.

        Args:
            record_keys: Also record key presses, with how long each key was
                held.  Keys that cannot be replayed are skipped with a warning.

        Raises:
            RuntimeError: If the recorder was created with ``record=False``.
        """
        if not self.record:
            raise RuntimeError("Not in recording mode. Create the Recorder with record=True.")

        what = "clicks and key presses" if record_keys else "clicks"
        logger.info("Recording %s... Press '%s' to stop.", what, self.stop_key)
        on_press = self._on_press_record if record_keys else self._on_press
        on_release = self._on_release_record if record_keys else None
        self.events = []
        self._held.clear()
        self._warned_keys.clear()

        mouse_listener = mouse.Listener(on_click=self._on_click)
        keyboard_listener = keyboard.Listener(on_press=on_press, on_release=on_release)
        mouse_listener.start()
        keyboard_listener.start()
        try:
            keyboard_listener.join()
        finally:
            # Also on Ctrl+C / errors: don't leave the listeners recording.
            keyboard_listener.stop()
            mouse_listener.stop()

        # Keys still held when the stop key was pressed: held until the stop.
        stop_time = time.perf_counter()
        for ev in self._held.values():
            ev.duration = stop_time - ev.timestamp
        self._held.clear()

        # Mouse and keyboard events come from different threads.
        self.events.sort(key=lambda ev: ev.timestamp)
        self._save_to_csv()
        logger.info("Recording stopped. Saved %d event(s) to '%s'.", len(self.events), self.filename)

    def print_events(self) -> None:
        """Prints the recording as readable events and pauses."""
        if not self.events:
            logger.warning("No events to display.")
            return
        for i, ev in enumerate(self.events):
            if ev.event_type == "key":
                held = f", held {ev.duration:.2f}s" if ev.duration > 0 else ""
                print(f"key({ev.key}{held})")
            else:
                print(f"click({ev.x}, {ev.y}, {ev.button})")
            if i < len(self.events) - 1:
                print(f"sleep({self.events[i + 1].timestamp - ev.timestamp:.2f})")

    # ── Playback ─────────────────────────────────────────────────────────
    def reproduce(
        self,
        iterations: int = 1,
        move_fraction: float = 0.6,
        strict_timing: bool = True,
        verbose: bool = True,
    ) -> None:
        """Replays the recording at its original timing and positions.

        The gap before each click is split into moving and waiting:
        *move_fraction* 0.6 spends 60 % of it moving the cursor there.

        Keys play on their own timeline in the background: each key is
        pressed at its recorded time and held for its recorded duration
        (with auto-repeat, like a physical keyboard).  So the cursor travels
        to the next click while a key in between is pending, and clicks made
        while a key was held (e.g. Shift+click) happen while it is held.

        Args:
            iterations: How many times to replay the whole recording.
            move_fraction: Share of each gap before a click used to move the
                cursor (0-1].
            strict_timing: When a movement runs late, shorten the next ones
                to get back on schedule.
            verbose: Log the duration of each iteration.

        Raises:
            ValueError: On invalid arguments, or if the recording has a key
                that is not in the scan-code table.
        """
        if not self.events:
            logger.warning("No recording data to reproduce.")
            return
        if iterations < 1:
            raise ValueError("iterations must be >= 1.")
        if not 0.0 < move_fraction <= 1.0:
            raise ValueError("move_fraction must be in (0.0, 1.0].")

        # Resolve every key first: fail before sending any input (an error
        # inside a hold thread would go unnoticed).
        key_codes = {ev.key: _si.resolve_key(ev.key) for ev in self.events if ev.event_type == "key"}

        base_time = self.events[0].timestamp
        relative_times = [ev.timestamp - base_time for ev in self.events]
        # The original length includes holds that outlast the last event.
        original_duration = max(rel + ev.duration for rel, ev in zip(relative_times, self.events))

        # Background threads: each iteration's key timeline, then the holds it
        # starts.  Setting `cancel` stops them and releases every held key.
        cancel = threading.Event()
        workers: List[threading.Thread] = []
        if verbose:
            logger.info("Starting playback (%d iteration(s))...", iterations)

        try:
            for q in range(iterations):
                iter_start = time.perf_counter()
                target_times = [iter_start + rel for rel in relative_times]

                key_events = [(t, ev) for t, ev in zip(target_times, self.events) if ev.event_type == "key"]
                key_timeline = threading.Thread(
                    target=self._play_keys, args=(key_events, key_codes, cancel, workers), daemon=True
                )
                workers.append(key_timeline)
                key_timeline.start()

                # The cursor travels during the whole gap since the previous
                # click (or the start), whatever key events lie in between.
                prev_click_time = iter_start
                for i, (target_time, ev) in enumerate(zip(target_times, self.events)):
                    if ev.event_type == "key":
                        continue
                    if i == 0:
                        _si.move_to(ev.x, ev.y, duration=0.3)  # first event: get there
                    else:
                        budget = max(target_time - prev_click_time, 0.0) * move_fraction
                        if strict_timing:
                            remaining = target_time - time.perf_counter()
                            budget = min(budget, max(remaining * move_fraction, 0))
                        _si.move_to(ev.x, ev.y, duration=budget)
                        _si.sleep_until(target_time)
                    _si.click_button(ev.button)
                    prev_click_time = target_time

                # Let the key timeline and every key still held finish before
                # the next iteration.  The timeline comes first in the list, so
                # all its holds are in the list once it has ended.
                for worker in workers:
                    worker.join()
                workers.clear()

                if verbose:
                    logger.info("Iteration %d/%d: %.2fs (recording %.2fs)",
                                q + 1, iterations, time.perf_counter() - iter_start, original_duration)
        finally:
            # On Ctrl+C or an error, stop the key timeline and release every
            # held key so none stays stuck.
            cancel.set()
            for worker in workers:
                worker.join()

    @staticmethod
    def _play_keys(
        key_events: List[Tuple[float, MacroEvent]],
        key_codes: dict,
        cancel: threading.Event,
        holds: List[threading.Thread],
    ) -> None:
        """Presses each key event at its target time (runs in a thread).

        Every key is held in its own thread (added to *holds*), so keys that
        overlapped in the recording overlap in the replay too.
        """
        for target_time, ev in key_events:
            if not _si.sleep_until(target_time, cancel):
                return
            scan, extended = key_codes[ev.key]
            duration = ev.duration if ev.duration > 0 else _si.TAP_TIME
            hold = threading.Thread(target=_si.hold_scan, args=(scan, extended, duration, cancel), daemon=True)
            hold.start()
            holds.append(hold)
