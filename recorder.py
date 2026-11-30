"""Grabador de pantalla: captura solo la ventana de Chrome como video MP4."""
import threading
import time
from pathlib import Path

import cv2
import mss
import numpy as np

RECORDINGS_DIR = Path(__file__).parent / "static" / "recordings"
RECORDINGS_DIR.mkdir(parents=True, exist_ok=True)


class ScreenRecorder(threading.Thread):
    def __init__(self, filename="recording", fps=6, bbox=None):
        super().__init__(daemon=True)
        self.fps = fps
        self.filename = filename
        self.bbox = bbox # Coordenadas exactas de la ventana de Chrome
        self.stop_flag = threading.Event()
        self.video_path = RECORDINGS_DIR / f"{self.filename}.mp4"

    def _determine_capture_bbox(self, sct):
        # Si nos pasaron las coordenadas de Chrome, usamos esas
        if self.bbox:
            return self.bbox

        # Si no, fallback al monitor primario
        monitors = sct.monitors
        for m in monitors[1:]:
            if m.get("is_primary"):
                return m
        return monitors[0]

    def _create_video_writer(self, width, height):
        try:
            writer = cv2.VideoWriter(
                str(self.video_path),
                cv2.CAP_MSMF,
                cv2.VideoWriter_fourcc(*"H264"),
                self.fps,
                (width, height)
            )
            if writer.isOpened():
                return writer
        except Exception:
            pass

        try:
            writer = cv2.VideoWriter(
                str(self.video_path),
                cv2.VideoWriter_fourcc(*"mp4v"),
                self.fps,
                (width, height)
            )
            if writer.isOpened():
                return writer
        except Exception:
            pass

        return None

    def run(self):
        interval = 1.0 / self.fps
        writer = None
        try:
            with mss.mss() as sct:
                bbox = self._determine_capture_bbox(sct)
                width = int(bbox["width"])
                height = int(bbox["height"])

                # Asegurar dimensiones pares para el codec de video
                if width % 2 != 0:
                    width -= 1
                if height % 2 != 0:
                    height -= 1

                writer = self._create_video_writer(width, height)
                if not writer:
                    return

                while not self.stop_flag.is_set():
                    start = time.monotonic()
                    try:
                        raw = sct.grab(bbox)
                        frame = np.array(raw)[:, :, :3]
                        if frame.shape[1] != width or frame.shape[0] != height:
                            frame = cv2.resize(frame, (width, height))
                        writer.write(frame)
                    except Exception:
                        pass
                    elapsed = time.monotonic() - start
                    remaining = interval - elapsed
                    if remaining > 0:
                        self.stop_flag.wait(remaining)
        except Exception:
            self.video_path = None
        finally:
            if writer is not None:
                writer.release()

    def stop(self):
        self.stop_flag.set()
        self.join(timeout=15)
        return self.video_path

    def get_video_url(self):
        if self.video_path and self.video_path.exists() and self.video_path.stat().st_size > 0:
            return f"/static/recordings/{self.video_path.name}"
        return None
