from types import SimpleNamespace

import av
import numpy as np
import pytest
from typer.testing import CliRunner

from localai import desktop, indexing, media, retrieval, workspace
from localai.cli import app
from test_semantic_search import FixtureEmbedder


def recording(path, samples, *, silent_video=False, scenes=None):
    """Mux a mono waveform and a blank video track for the video formats."""
    with av.open(str(path), "w") as output:
        video = audio = None
        if path.suffix in (".mp4", ".mov", ".mkv"):
            video = output.add_stream("mpeg4", rate=1)
            video.codec_context.width, video.codec_context.height = scenes[0].shape[1::-1] if scenes else (64, 64)
        if not silent_video:
            codec = {".mp3": "mp3", ".wav": "pcm_s16le"}.get(path.suffix, "aac")
            audio = output.add_stream(codec, rate=media.RATE)
            audio.codec_context.layout = "mono"
        for start in range(0, len(samples), media.RATE):
            if video:
                pixels = scenes[start // media.RATE] if scenes else np.zeros((64, 64, 3), dtype=np.uint8)
                frame = av.VideoFrame.from_ndarray(pixels, format="rgb24")
                frame.pts = start // media.RATE
                for packet in video.encode(frame):
                    output.mux(packet)
            if audio:
                chunk = samples[start:start + media.RATE]
                frame = av.AudioFrame.from_ndarray(chunk[None], format="fltp", layout="mono")
                frame.sample_rate = media.RATE
                frame.pts = start
                for packet in audio.encode(frame):
                    output.mux(packet)
        for stream in (audio, video):
            if stream:
                for packet in stream.encode():
                    output.mux(packet)


def test_transcript_search_and_citation_preview(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    samples = (0.3 * np.sin(np.arange(media.RATE * 2) * 0.1)).astype(np.float32)
    for suffix in media.FORMATS:
        recording(docs / ("session" + suffix), samples)
    recording(docs / "silent.mp4", samples, silent_video=True)
    assert not desktop.index_workspace(root)
    with workspace.connect(root) as db:
        assert not db.execute("SELECT 1 FROM files").fetchone()

    def transcribe(audio, **kwargs):
        assert audio.dtype == np.float32 and audio.ndim == 1
        return [
            SimpleNamespace(start=0, end=0.5, text="Garden"),
            SimpleNamespace(start=1.25, end=1.75, text="Refund receipts"),
        ], None

    monkeypatch.setattr(media, "model_path", lambda *args, **kwargs: tmp_path)
    monkeypatch.setattr(media, "recognizer", lambda root: SimpleNamespace(transcribe=transcribe))
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)
    runner = CliRunner()
    args = ["--workspace", str(root)]
    assert runner.invoke(app, [*args, "setup-speech"]).exit_code == 0
    assert not desktop.index_workspace(root)
    for suffix in media.FORMATS:
        hit = retrieval.search(root, "refund", file_type=suffix, limit=1)[0]
        assert hit.path == docs / ("session" + suffix)
        assert hit.location == {"timestamp_start": 1250, "timestamp_end": 1750, "segment": 2}
        assert retrieval.source_label(hit.location) == "00:00:01.250–00:00:01.750"
        preview = desktop.dispatch(root, {"action": "preview", "path": str(hit.path), "coordinates": hit.location})
        assert preview["segments"][1] == {"text": "Refund receipts", "time": "00:00:01.250", "focus": True}
    result = runner.invoke(app, [*args, "search", "refund", "--type", "mp4"])
    assert "session.mp4 (00:00:01.250–00:00:01.750)" in result.stdout


def test_window_boundaries_preserve_samples_and_track_offsets():
    samples = np.arange(2 * media.WINDOW + 500, dtype=np.float32)
    frames = [(32000, samples[:500]), (32500, samples[500:])]
    offset = 32000
    for start, chunk in media.windows(frames):
        assert start == offset and 0 < len(chunk) <= media.WINDOW
        assert np.array_equal(chunk, samples[start - 32000:start - 32000 + len(chunk)])
        offset += len(chunk)
    assert offset == 32000 + len(samples)
    assert [s for s, _ in media.windows([(0, samples[:300]), (40000, samples[:200])])] == [0, 40000]
    assert media.timestamp(3_661_123) == "01:01:01.123"


def test_video_scene_lifecycle(tmp_path, monkeypatch):
    from localai import answers, vision

    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    red = np.full((64, 64, 3), (255, 0, 0), dtype=np.uint8)
    blue = np.full_like(red, (0, 0, 255))
    samples = np.ones(6 * media.RATE, dtype=np.float32) * 0.3
    for suffix in media.VIDEO_TYPES:
        recording(docs / ("sample" + suffix), samples, silent_video=True, scenes=[red]*4 + [blue]*2)
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(vision, "model_files", lambda *a, **k: {})
    monkeypatch.setattr(vision, "query_vector", lambda root, query: np.array([0, 1] if "blue" in query else [1, 0]))

    def describe(root, image):
        r, _, b = image.getpixel((0, 0))
        return "a picture", np.array([r > b, b > r], dtype="<f4").tobytes()

    monkeypatch.setattr(vision, "describe_image", describe)
    result = CliRunner().invoke(app, ["--workspace", str(root), "setup-vision", "--video"])
    assert result.exit_code == 0, result.output
    assert not desktop.index_workspace(root)
    with workspace.connect(root) as db:
        assert db.execute("SELECT count(*) FROM video_frames").fetchone()[0] == 6
    for color, expected in (("red", 0), ("blue", 4000)):
        query = f"Find scenes of {color} garden"
        for suffix in media.VIDEO_TYPES:
            answer = answers.ask(root, query, file_type=suffix)
            hit = answer.sources[1]
            assert hit.path == docs / ("sample" + suffix)
            assert hit.location["frame_ms"] == expected
            assert media.timestamp(expected) in answer.text
            preview = desktop.dispatch(root, {"action": "preview", "path": str(hit.path), "coordinates": hit.location})
            assert preview["kind"] == "frame" and preview["time"] == media.timestamp(expected)
    assert not retrieval.search(root, "find photos of blue garden")
    (docs / "sample.mkv").unlink()
    assert not desktop.index_workspace(root)
    with workspace.connect(root) as db:
        assert db.execute("SELECT count(*) FROM video_frames").fetchone()[0] == 4


@pytest.mark.parametrize("speech_first", [False, True])
def test_video_enabling_second_mode_reindexes_once(tmp_path, monkeypatch, speech_first):
    from localai import vision

    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    path = docs / "both.mp4"
    recording(path, np.ones(media.RATE, dtype=np.float32) * 0.1)
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(vision, "model_files", lambda *a, **k: {})
    monkeypatch.setattr(vision, "describe_image", lambda *a: ("A building", bytes(2048)))
    monkeypatch.setattr(media, "model_path", lambda *a, **k: tmp_path)
    monkeypatch.setattr(media, "transcribe", lambda *a: [("Opening remarks", 0, 500)])
    enable = [media.setup, lambda root: vision.setup(root, video=True)]
    if not speech_first:
        enable.reverse()
    for step, setup in enumerate(enable + enable):
        setup(root)
        assert not desktop.index_workspace(root)
        with workspace.connect(root) as db:
            revision = db.execute("SELECT revision FROM files").fetchone()[0]
            assert revision == min(step + 1, 2)
            assert db.execute("SELECT COUNT(*) FROM extracted_blocks").fetchone()[0] == revision
    transcript = desktop.dispatch(root, {"action": "preview", "path": str(path), "coordinates": {"segment": 1}})
    assert [segment["text"] for segment in transcript["segments"]] == ["Opening remarks"]
    with workspace.connect(root) as db:
        assert db.execute("SELECT COUNT(*) FROM video_frames").fetchone()[0] == 1
