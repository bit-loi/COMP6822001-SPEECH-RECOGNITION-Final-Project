"""Streaming PCM -> energy VAD -> utterance -> model prediction.

The browser sends 16 kHz mono signed 16-bit PCM.  This module mirrors the
energy VAD used by the Go engine (``backend-go/voice/vad.go``) so the Python
model path and the Go stub path behave the same way from the UI's point of
view.  It deliberately has no learned VAD component.
"""

from __future__ import annotations

from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional

import numpy as np

from services.features import window_around

SAMPLE_RATE = 16_000
FRAME_HOP = 160  # 10 ms
ENERGY_FLOOR_DB = -100.0
START_MARGIN_DB = 12.0
END_MARGIN_DB = 6.0
MIN_LEVEL_DB = -45.0
INITIAL_NOISE_DB = -60.0
NOISE_FALL_RATE = 0.10
NOISE_RISE_RATE = 0.01
START_FRAMES = 3
HANGOVER_FRAMES = 30  # 300 ms
MIN_SPEECH_FRAMES = 10  # 100 ms
MAX_UTTERANCE_FRAMES = 200  # 2 s
PRE_ROLL_FRAMES = 10  # 100 ms
TAIL_FRAMES = 10  # 100 ms
HISTORY_FRAMES = PRE_ROLL_FRAMES + START_FRAMES

PredictFn = Callable[[np.ndarray], Dict[str, Any]]


def frame_level_db(frame: np.ndarray) -> float:
    """Mean-removed RMS level of one 10 ms frame, in dBFS."""
    if frame.size == 0:
        return ENERGY_FLOOR_DB
    values = np.asarray(frame, dtype=np.float64)
    mean = float(values.mean())
    variance = float(np.mean((values - mean) ** 2))
    if variance <= 0:
        return ENERGY_FLOOR_DB
    return max(10.0 * np.log10(variance), ENERGY_FLOOR_DB)


class EnergyVAD:
    """Streaming energy VAD with adaptive noise floor and hysteresis."""

    def __init__(self) -> None:
        self.reset()

    def reset(self) -> None:
        self.state = "idle"
        self.noise_db = INITIAL_NOISE_DB
        self.loud_run = 0
        self.quiet_run = 0
        self.total = 0
        self.last_loud = 0

    def in_speech(self) -> bool:
        return self.state == "speech"

    def _start_threshold(self) -> float:
        return max(self.noise_db + START_MARGIN_DB, MIN_LEVEL_DB)

    def _end_threshold(self) -> float:
        return max(self.noise_db + END_MARGIN_DB, MIN_LEVEL_DB)

    def _track_noise(self, level: float) -> None:
        rate = NOISE_RISE_RATE
        if level < self.noise_db:
            rate = NOISE_FALL_RATE
        self.noise_db += rate * (level - self.noise_db)

    def process(self, frame: np.ndarray) -> Optional[Dict[str, Any]]:
        level = frame_level_db(frame)
        if self.state == "speech":
            return self._in_speech(level)
        if self.state == "disarmed":
            return self._disarmed(level)
        return self._idle(level)

    def flush(self) -> Optional[Dict[str, Any]]:
        if self.state != "speech":
            return None
        return self._finish("flush")

    def _idle(self, level: float) -> Optional[Dict[str, Any]]:
        if level > self._start_threshold():
            self.loud_run += 1
            if self.loud_run < START_FRAMES:
                return None
            self.state = "speech"
            self.total = self.loud_run
            self.last_loud = self.total - 1
            self.loud_run = 0
            return {"kind": "start", "lookback": self.total - 1}
        self.loud_run = 0
        self._track_noise(level)
        return None

    def _in_speech(self, level: float) -> Optional[Dict[str, Any]]:
        self.total += 1
        if level > self._end_threshold():
            self.last_loud = self.total - 1
        silent_tail = self.total - 1 - self.last_loud
        if silent_tail >= HANGOVER_FRAMES:
            return self._finish("silence")
        if self.total >= MAX_UTTERANCE_FRAMES:
            return self._finish("max_length")
        return None

    def _disarmed(self, level: float) -> Optional[Dict[str, Any]]:
        if level > self._end_threshold():
            self.quiet_run = 0
            return None
        self._track_noise(level)
        self.quiet_run += 1
        if self.quiet_run >= HANGOVER_FRAMES:
            self.state = "idle"
            self.quiet_run = 0
        return None

    def _finish(self, reason: str) -> Dict[str, Any]:
        speech_frames = self.last_loud + 1
        event = {
            "kind": "end",
            "speech_frames": speech_frames,
            "silent_tail": self.total - 1 - self.last_loud,
            "total_frames": self.total,
            "reason": reason,
            "discarded": speech_frames < MIN_SPEECH_FRAMES,
        }
        self.total = 0
        self.last_loud = 0
        self.loud_run = 0
        self.quiet_run = 0
        self.state = "disarmed" if reason == "max_length" else "idle"
        return event


class LiveRecognizer:
    """Per-connection PCM buffer and VAD that emits ready-to-send messages."""

    def __init__(self, predict: PredictFn):
        self._predict = predict
        self.vad = EnergyVAD()
        self.pending = np.zeros(0, dtype=np.float32)
        self.byte_carry = b""
        self.history: Deque[np.ndarray] = deque(maxlen=HISTORY_FRAMES)
        self.utterance: List[np.ndarray] = []
        self.pre_roll = 0

    def push_pcm(self, data: bytes) -> List[Dict[str, Any]]:
        if not data:
            return []
        if self.byte_carry:
            data = self.byte_carry + data
            self.byte_carry = b""
        if len(data) % 2:
            self.byte_carry = data[-1:]
            data = data[:-1]
        if not data:
            return []
        samples = np.frombuffer(data, dtype="<i2").astype(np.float32) / 32768.0
        return self.push_samples(samples)

    def push_samples(self, samples: np.ndarray) -> List[Dict[str, Any]]:
        if samples.size:
            self.pending = np.concatenate([self.pending, samples.astype(np.float32)])

        events: List[Dict[str, Any]] = []
        consumed = 0
        while self.pending.size - consumed >= FRAME_HOP:
            frame = self.pending[consumed : consumed + FRAME_HOP].copy()
            consumed += FRAME_HOP
            events.extend(self._process_frame(frame))

        if consumed:
            self.pending = self.pending[consumed:]
        return events

    def flush(self) -> List[Dict[str, Any]]:
        """Finish the current utterance (if any) and settle the connection.

        The browser always sends ``flush`` when the user releases the mic.  If
        the VAD has no active speech (for example because it already produced
        an automatic result), the caller still needs a reply so the UI does not
        stay stuck in a "processing" state.
        """

        self.pending = np.zeros(0, dtype=np.float32)
        self.byte_carry = b""
        self.history.clear()
        event = self.vad.flush()
        if event is None:
            return [
                {
                    "type": "no_speech",
                    "message": "No speech detected. Try again and say one command.",
                }
            ]
        result = self._finish_utterance(event)
        if result is not None:
            return [result]
        return [
            {
                "type": "no_speech",
                "message": "That was too short. Try again and say one command.",
            }
        ]

    def _process_frame(self, frame: np.ndarray) -> List[Dict[str, Any]]:
        self.history.append(frame)

        was_in_speech = self.vad.in_speech()
        if was_in_speech:
            self.utterance.append(frame)

        event = self.vad.process(frame)
        if event is None:
            return []

        if event["kind"] == "start":
            take = PRE_ROLL_FRAMES + int(event["lookback"]) + 1
            take = min(take, len(self.history))
            self.utterance = list(self.history)[-take:]
            self.pre_roll = take - (int(event["lookback"]) + 1)
            return [{"type": "speech_start"}]

        if event["kind"] == "end":
            result = self._finish_utterance(event)
            return [result] if result else []
        return []

    def _finish_utterance(self, event: Dict[str, Any]) -> Optional[Dict[str, Any]]:
        utterance = self.utterance
        pre_roll = self.pre_roll
        self.utterance = []
        self.pre_roll = 0

        if event.get("discarded") or not utterance:
            return None

        keep = len(utterance)
        if event.get("reason") != "max_length":
            keep = pre_roll + int(event["speech_frames"]) + TAIL_FRAMES
            keep = min(keep, len(utterance))

        samples = np.concatenate(utterance[:keep]) if keep else np.zeros(0, dtype=np.float32)
        if samples.size == 0:
            return None

        # Streaming contract: cut a 1 s window centred on the VAD segment
        # (the notebook's window_around), then run the same preprocessing
        # including word centring inside predict().
        speech_start = pre_roll * FRAME_HOP
        speech_end = speech_start + int(event.get("speech_frames", 0)) * FRAME_HOP
        samples = window_around(samples, speech_start, speech_end)

        result = self._predict(samples)
        return {"type": "result", **result}
