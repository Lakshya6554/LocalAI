"""Local FFmpeg decoding and bounded Whisper transcription."""

from functools import lru_cache
from pathlib import Path

import numpy as np

from localai import jobs
from localai.workspace import WorkspaceError, connect

FORMATS = {".wav": "wav", ".mp3": "mp3", ".m4a": "mov", ".mp4": "mov", ".mov": "mov", ".mkv": "matroska"}
VIDEO_TYPES = {".mp4", ".mov", ".mkv"}
MODEL = "Systran/faster-whisper-base"
REVISION = "ebe41f70d5b6dfa9166e2c581c45c9c0cfc57b66"
FILES = ("config.json", "model.bin", "tokenizer.json", "vocabulary.txt")
RATE = 16000
WINDOW = 30 * RATE


def model_path(root, *, download=False):
    from huggingface_hub import snapshot_download

    try:
        folder = Path(snapshot_download(
            MODEL, revision=REVISION, cache_dir=root / "models", token=False,
            allow_patterns=list(FILES), local_files_only=not download,
        ))
        if not all((folder / name).is_file() for name in FILES):
            raise ValueError("Incomplete model cache")
        return folder
    except Exception as error:
        raise WorkspaceError(f"Could not load Whisper. Run localai setup-speech. {error}") from error


def setup(root):
    with connect(root):
        pass
    model_path(root, download=True)
    with jobs.worker_lock(root), connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        if not db.execute("SELECT 1 FROM speech_settings WHERE revision=?", (REVISION,)).fetchone():
            db.execute("INSERT OR REPLACE INTO speech_settings VALUES (1, ?)", (REVISION,))
            requeue_videos(db)


def requeue_videos(db):
    rows = db.execute("SELECT id, path, revision FROM files WHERE present=1 AND extracted_revision=revision")
    for row in rows.fetchall():
        if Path(row["path"]).suffix.lower() in VIDEO_TYPES:
            db.execute("UPDATE files SET revision=revision+1, indexed_at=NULL WHERE id=?", (row["id"],))
            jobs.enqueue(db, row["id"], row["revision"] + 1, "process")


def modes(root):
    with connect(root) as db:
        speech, video = db.execute(
            "SELECT EXISTS(SELECT 1 FROM speech_settings), EXISTS(SELECT 1 FROM video_settings)"
        ).fetchone()
        return bool(speech), bool(video)



@lru_cache(maxsize=1)
def recognizer(root):
    from faster_whisper import WhisperModel

    return WhisperModel(str(model_path(root)), device="cpu", compute_type="int8", cpu_threads=4,
                        local_files_only=True)


def audio_frames(path):
    import av

    # Restrict probing to supported containers. Never follow external media URLs.
    with path.open("rb") as source, av.open(
        source, format=FORMATS[path.suffix.lower()], options={"protocol_whitelist": "pipe"}
    ) as container:
        if not container.streams.audio:
            if path.suffix.lower() in VIDEO_TYPES:
                return
            raise ValueError("No audio track found.")
        stream = container.streams.audio[0]
        origin = (container.start_time or 0) / av.time_base
        resampler = av.AudioResampler(format="fltp", layout="mono", rate=RATE)
        cursor = 0
        for frame in container.decode(stream):
            for output in resampler.resample(frame):
                if output.pts is not None:
                    cursor = round((float(output.pts * output.time_base) - origin) * RATE)
                yield cursor, output.to_ndarray()[0]
                cursor += output.samples
        for output in resampler.resample(None):
            yield cursor, output.to_ndarray()[0]
            cursor += output.samples


def windows(frames):
    """Keep at most 30 seconds, splitting near a quiet point or a timestamp gap."""
    buffer = np.empty(WINDOW, dtype=np.float32)
    start = used = 0
    for position, samples in frames:
        if used and abs(position - start - used) > RATE // 10:
            yield start, buffer[:used].copy()
            used = 0
        if not used:
            start = position
        while len(samples):
            size = min(len(samples), WINDOW - used)
            buffer[used:used + size] = samples[:size]
            used += size
            samples = samples[size:]
            if used == WINDOW:
                tail = buffer[-5 * RATE:].reshape(-1, RATE // 20)
                quiet = int(np.argmin(np.mean(tail ** 2, axis=1)))
                cut = WINDOW - 5 * RATE + quiet * (RATE // 20) + RATE // 40
                yield start, buffer[:cut].copy()
                used -= cut
                buffer[:used] = buffer[cut:]
                start += cut
    if used:
        yield start, buffer[:used].copy()


def transcribe(root, path, check_lease):
    for offset, samples in windows(audio_frames(path)):
        check_lease()
        if np.max(np.abs(samples)) < 0.001:
            continue
        segments, _ = recognizer(root).transcribe(
            samples, beam_size=3, word_timestamps=True, condition_on_previous_text=False,
            vad_filter=True, vad_parameters={"min_silence_duration_ms": 500},
        )
        for segment in segments:
            text = segment.text.strip()
            start = max(0, round((offset / RATE + segment.start) * 1000))
            end = round((offset / RATE + min(segment.end, len(samples) / RATE)) * 1000)
            if text and end > start:
                yield text, start, end


def timestamp(milliseconds):
    seconds, ms = divmod(milliseconds, 1000)
    minutes, seconds = divmod(seconds, 60)
    hours, minutes = divmod(minutes, 60)
    return f"{hours:02}:{minutes:02}:{seconds:02}.{ms:03}"


def sample_frames(path, check_lease):
    """Probe at most once per second and keep distinct scenes at their presentation times."""
    import av

    with path.open("rb") as source, av.open(
        source, format=FORMATS[path.suffix.lower()], options={"protocol_whitelist": "pipe"}
    ) as container:
        stream = next((s for s in container.streams.video if not (s.disposition & av.stream.Disposition.attached_pic)), None)
        if stream is None:
            return
        origin = (container.start_time or 0) / av.time_base
        duration = (container.duration or 0) / av.time_base
        # Space out expensive inference on long recordings, but cover the entire timeline.
        interval = max(1.0, duration / 240)
        next_probe = 0
        previous = None
        last = 0
        for frame in container.decode(stream):
            if frame.pts is None:
                continue
            seconds = max(0, float(frame.pts * frame.time_base) - origin)
            if seconds + 0.001 < next_probe:
                continue
            check_lease()
            next_probe = seconds + interval
            probe = frame.reformat(width=32, height=18, format="rgb24").to_ndarray().astype(np.float32)
            if previous is not None:
                difference = np.mean(np.abs(probe - previous))
                if difference < 6 or (difference < 32 and seconds - last < 15):
                    continue
            previous, last = probe, seconds
            scale = min(1, 1024 / max(frame.width, frame.height))
            image = frame.reformat(width=max(1, round(frame.width * scale)),
                                   height=max(1, round(frame.height * scale)), format="rgb24").to_image()
            yield round(seconds * 1000), image
