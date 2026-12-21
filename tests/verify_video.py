"""Exercise the recording pipeline offline with two reference photos and a spoken WAV."""

import argparse
import json
import shutil
import subprocess
import tempfile
from pathlib import Path

import numpy as np
from PIL import Image
from sklearn.datasets import load_sample_image

from localai import desktop, embeddings, media, retrieval, vision, workspace
from test_media import recording


def verify(base, caches, speech, engine=None):
    root, docs = base / "workspace", base / "videos"
    workspace.initialize(root)
    for repo in (media.MODEL, embeddings.DEFAULT_MODEL, vision.CLIP[0], vision.CAPTION[0]):
        name = "models--" + repo.replace("/", "--")
        source = next((base / name for base in caches if (base / name).is_dir()), None)
        if source is None:
            raise FileNotFoundError(f"Missing cached model {repo}")
        shutil.copytree(source, root / "models" / name)
    docs.mkdir()
    workspace.register_folder(root, docs)
    samples = np.concatenate([frame for _, frame in media.audio_frames(speech)])
    assert 8 * media.RATE < samples.size <= 10 * media.RATE
    building, flower = [
        np.asarray(Image.fromarray(load_sample_image(name)).resize((480, 320)))
        for name in ("china.jpg", "flower.jpg")
    ]
    path = docs / "session.mp4"
    recording(path, samples, scenes=[building] * 4 + [flower] * 6)
    silent = docs / "silent.mov"
    recording(silent, samples, silent_video=True, scenes=[flower] * 4 + [building] * 6)

    def request(**kwargs):
        if not engine:
            return desktop.dispatch(root, kwargs)
        process = subprocess.run([str(engine), "--workspace", str(root)], input=json.dumps(kwargs),
                                 text=True, capture_output=True, timeout=240, check=True)
        response = json.loads(process.stdout)
        assert "error" not in response, response
        return response

    media.setup(root)
    vision.setup(root, video=True)
    status = request(action="index")["status"]
    assert status["indexed"] == 2 and not status["failed"], status
    scene = request(action="ask", question="Find scenes of a pink flower")
    assert {(s["path"], s["coordinates"]["frame_ms"]) for s in scene["sources"]} == {
        (str(path), 4000), (str(silent), 0)
    }, scene
    print(scene["text"])
    for source in scene["sources"]:
        preview = request(action="preview", path=source["path"], coordinates=source["coordinates"])
        assert preview["kind"] == "frame"
    spoken = retrieval.search(root, "submit receipts for reimbursement", limit=1)[0]
    print(spoken.path, spoken.text, retrieval.source_label(spoken.location))
    assert spoken.path == path and 5500 < spoken.location["timestamp_start"] < 7900
    preview = request(action="preview", path=str(path), coordinates=spoken.location)
    assert len(preview["segments"]) == 2
    assert any(s["focus"] and "reimbursement" in s["text"].lower() for s in preview["segments"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("speech", type=Path, help="WAV with 4s silence, deadline sentence and reimbursement sentence at ~7s")
    parser.add_argument("caches", type=Path, nargs="+", help="Workspace model cache directories")
    parser.add_argument("--engine", type=Path)
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        verify(Path(directory).resolve(), args.caches, args.speech, args.engine)
