"""Grabador de pantalla: captura solo la ventana de Chrome como video MP4."""
import os
import subprocess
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
        monitors = sct.monitors
        screen = monitors[0]  # pantalla completa (virtual)
        clipped_bbox = None

        # Si nos pasaron las coordenadas de Chrome, las recortamos a la pantalla
        if self.bbox:
            left = max(self.bbox["left"], screen["left"])
            top = max(self.bbox["top"], screen["top"])
            right = min(self.bbox["left"] + self.bbox["width"], screen["left"] + screen["width"])
            bottom = min(self.bbox["top"] + self.bbox["height"], screen["top"] + screen["height"])
            if right > left and bottom > top:
                clipped_bbox = {
                    "left": left, "top": top,
                    "width": right - left, "height": bottom - top,
                }

        final_bbox = clipped_bbox
        if final_bbox is None:
            # Si no, fallback al monitor primario
            for monitor in monitors[1:]:
                if monitor.get("is_primary"):
                    final_bbox = monitor
                    break
            if final_bbox is None:
                final_bbox = screen

        print(
            "ScreenRecorder "
            f"bbox_recibido={self.bbox!r} "
            f"monitor_virtual={screen!r} "
            f"bbox_recortado={clipped_bbox!r} "
            f"bbox_final={final_bbox!r}",
            flush=True,
        )
        return final_bbox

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

    def _convert_to_h264(self):
        if not self.video_path:
            return

        temporary_path = self.video_path.with_name(
            f"{self.video_path.stem}_h264.tmp.mp4"
        )

        try:
            subprocess.run(
                [
                    "ffmpeg", "-y", "-i", str(self.video_path),
                    "-c:v", "libx264",
                    "-preset", "veryfast",
                    "-crf", "23",
                    "-pix_fmt", "yuv420p",
                    "-movflags", "+faststart",
                    str(temporary_path),
                ],
                check=True,
                timeout=180,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )

            if not temporary_path.exists() or temporary_path.stat().st_size == 0:
                raise RuntimeError(
                    "ffmpeg did not create a valid output file"
                )

            os.replace(temporary_path, self.video_path)

        except Exception as exc:
            print(
                f"ScreenRecorder: error de conversión H.264 ({type(exc).__name__})",
                flush=True,
            )

            try:
                temporary_path.unlink(missing_ok=True)
            except OSError:
                pass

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
                self._convert_to_h264()

    def stop(self):
        self.stop_flag.set()
        self.join()
        return self.video_path

    def get_video_url(self):
        if self.video_path and self.video_path.exists() and self.video_path.stat().st_size > 0:
            return f"/static/recordings/{self.video_path.name}"
        return None