"""Eyetracker Tobii ET5 przez LSL (strumień z aplikacji TobiiStreamEngine)."""

from __future__ import annotations

import csv
import threading
import time
from pathlib import Path

from pylsl import StreamInfo, StreamInlet, StreamOutlet, local_clock, resolve_byprop

from src.sensors.base import EyetrackerModule


class LSLEyetrackerModule(EyetrackerModule):
    """
    Odbiera gaze z LSL, zapisuje go do CSV w katalogu sesji i wysyła markery
    jako strumień LSL (dla LabRecordera). Wszystkie czasy są w zegarze LSL.
    """

    def __init__(
        self,
        gaze_stream_name: str = "TobiiStreamEngine_gaze",
        marker_stream_name: str = "NEAT_markers",
    ) -> None:
        self.gaze_stream_name = gaze_stream_name
        self._inlet: StreamInlet | None = None
        # Outlet powstaje od razu, żeby LabRecorder widział go przed startem badania
        info = StreamInfo(marker_stream_name, "Markers", 1, 0, "string", "neat-app-markers")
        self._outlet = StreamOutlet(info)

        self._thread: threading.Thread | None = None
        self._stop = threading.Event()
        self._marker_file = None
        self._marker_writer = None

    def connect(self) -> bool:
        if self._inlet is not None:
            return True
        streams = resolve_byprop("name", self.gaze_stream_name, timeout=5)
        if not streams:
            return False
        self._inlet = StreamInlet(streams[0])
        return True

    def start_recording(self, session_dir: Path | str) -> None:
        self.stop_recording()
        if not self.connect():
            print(f"[EYETRACKER] BRAK strumienia {self.gaze_stream_name}, gaze nie jest zapisywany!")
            return

        session_dir = Path(session_dir)
        session_dir.mkdir(parents=True, exist_ok=True)
        stamp = time.strftime("%Y%m%d_%H%M%S")  # nie nadpisujemy poprzednich sesji

        self._marker_file = open(
            session_dir / f"markers_{stamp}.csv", "w", newline="", encoding="utf-8", buffering=1
        )
        self._marker_writer = csv.writer(self._marker_file)
        self._marker_writer.writerow(["lsl_time", "event"])

        self._inlet.flush()  # wyrzuć próbki sprzed startu
        self._stop.clear()
        self._thread = threading.Thread(
            target=self._record_gaze, args=(session_dir / f"gaze_{stamp}.csv",), daemon=True
        )
        self._thread.start()

    def _record_gaze(self, path: Path) -> None:
        total = valid = 0
        with open(path, "w", newline="", encoding="utf-8", buffering=1) as f:
            writer = csv.writer(f)
            writer.writerow(["lsl_time", "x", "y"])
            while not self._stop.is_set():
                sample, ts = self._inlet.pull_sample(timeout=0.2)
                if sample is None:
                    continue
                x, y = sample
                writer.writerow([f"{ts:.6f}", x, y])
                total += 1
                valid += x == x and y == y  # NaN != NaN
        share = valid / total if total else 0.0
        print(f"[EYETRACKER] próbki: {total}, poprawne: {share:.0%} -> {path}")

    def stop_recording(self) -> None:
        if self._thread is not None:
            self._stop.set()
            self._thread.join(timeout=2)
            self._thread = None
        if self._marker_file is not None:
            self._marker_file.close()
            self._marker_file = None
            self._marker_writer = None

    def send_marker(self, event_name: str, timestamp: float | None = None) -> None:
        # Kontroler podaje czas z time.perf_counter(): przeliczamy go na zegar LSL
        age = 0.0 if timestamp is None else time.perf_counter() - timestamp
        lsl_time = local_clock() - age
        self._outlet.push_sample([event_name], lsl_time)
        if self._marker_writer is not None:
            self._marker_writer.writerow([f"{lsl_time:.6f}", event_name])
