"""Pinned, local image captioning and cross-modal retrieval models."""

import json
from functools import lru_cache
from pathlib import Path

import numpy as np

from localai import jobs, media, ocr
from localai.workspace import WorkspaceError, connect

CLIP = ("Xenova/clip-vit-base-patch32", "6b7c523703ae26e39be4b03774966f8571c7f523")
CAPTION = ("Xenova/vit-gpt2-image-captioning", "077550ae0729f9af280c9d885ea9b0380fc8e815")
MODEL_ID = f"{CLIP[1]}-{CAPTION[1]}"


def model_files(root: Path, model, *, download=False):
    from huggingface_hub import hf_hub_download

    parts = ("text_model", "vision_model") if model == CLIP else ("encoder_model", "decoder_model")
    files = {"tokenizer": "tokenizer.json", "preprocessor": "preprocessor_config.json", "config": "config.json"}
    files.update({part: f"onnx/{part}_quantized.onnx" for part in parts})
    try:
        return {
            key: hf_hub_download(model[0], filename, revision=model[1], cache_dir=root / "models",
                                token=False, local_files_only=not download)
            for key, filename in files.items()
        }
    except Exception as error:
        raise WorkspaceError(f"Could not load {model[0]}. Run localai setup-vision. {error}") from error


def setup(root: Path, *, video=False):
    with connect(root):
        pass
    for model in (CLIP, CAPTION):
        model_files(root, model, download=True)
    with jobs.worker_lock(root), connect(root) as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("INSERT OR REPLACE INTO vision_settings VALUES (1, ?)", (MODEL_ID,))
        if video and not db.execute("SELECT 1 FROM video_settings WHERE model=?", (MODEL_ID,)).fetchone():
            db.execute("INSERT OR REPLACE INTO video_settings VALUES (1, ?)", (MODEL_ID,))
            media.requeue_videos(db)
        rows = db.execute(
            """SELECT f.id, f.path, f.revision FROM files f
               LEFT JOIN image_features i ON i.file_id=f.id AND i.revision=f.revision AND i.model=?
               WHERE f.present=1 AND f.extracted_revision=f.revision AND i.file_id IS NULL""",
            (MODEL_ID,),
        ).fetchall()
        for row in rows:
            if Path(row["path"]).suffix.lower() in ocr.IMAGE_TYPES:
                db.execute("UPDATE files SET revision=revision+1, indexed_at=NULL WHERE id=?", (row["id"],))
                jobs.enqueue(db, row["id"], row["revision"] + 1, "process")


def enabled(root):
    with connect(root) as db:
        row = db.execute("SELECT model FROM vision_settings").fetchone()
        if row and row["model"] != MODEL_ID:
            raise WorkspaceError("Run localai setup-vision to update the visual models.")
        return row is not None


def session(path):
    import onnxruntime as ort

    ort.disable_telemetry_events()
    options = ort.SessionOptions()
    options.intra_op_num_threads = 2
    return ort.InferenceSession(path, options, providers=["CPUExecutionProvider"])


def unit(vector):
    return vector / max(float(np.linalg.norm(vector)), 1e-12)


def pixels(image, config):
    from PIL import ImageOps

    size = (224, 224)
    if config.get("do_center_crop"):
        image = ImageOps.fit(image, size, method=config["resample"])
    else:
        image = image.resize(size, config["resample"])
    values = np.asarray(image, dtype=np.float32) * config["rescale_factor"]
    values = (values - np.array(config["image_mean"], dtype=np.float32)) / np.array(config["image_std"], dtype=np.float32)
    return values.transpose(2, 0, 1)[None]


@lru_cache(maxsize=1)
def text_encoder(root):
    from tokenizers import Tokenizer

    files = model_files(root, CLIP)
    tokenizer = Tokenizer.from_file(files["tokenizer"])
    tokenizer.enable_truncation(max_length=77)
    return tokenizer, session(files["text_model"])


def query_vector(root, query):
    tokenizer, encoder = text_encoder(root)
    ids = np.array([tokenizer.encode(query).ids], dtype=np.int64)
    return unit(encoder.run(["text_embeds"], {"input_ids": ids})[0][0])


@lru_cache(maxsize=1)
def image_models(root):
    from tokenizers import Tokenizer

    clip = model_files(root, CLIP)
    caption = model_files(root, CAPTION)
    return (
        session(clip["vision_model"]), session(caption["encoder_model"]), session(caption["decoder_model"]),
        Tokenizer.from_file(caption["tokenizer"]), json.loads(Path(clip["preprocessor"]).read_text()),
        json.loads(Path(caption["preprocessor"]).read_text()),
    )


def describe(root, path):
    return describe_image(root, ocr.read_image(path, path.suffix.lower(), 1024))


def describe_image(root, image):
    clip, encoder, decoder, tokenizer, clip_config, caption_config = image_models(root)
    vector = clip.run(["image_embeds"], {"pixel_values": pixels(image, clip_config)})[0][0]
    states = encoder.run(["last_hidden_state"], {"pixel_values": pixels(image, caption_config)})[0]
    # The pinned GPT-2 decoder uses the same start and end token.
    tokens = [50256]
    for _ in range(24):
        logits = decoder.run(["logits"], {
            "input_ids": np.array([tokens], dtype=np.int64), "encoder_hidden_states": states,
        })[0]
        token = int(logits[0, -1].argmax())
        if token == 50256:
            break
        tokens.append(token)
    caption = tokenizer.decode(tokens[1:]).strip() or "Uncaptioned image"
    return caption, unit(vector).astype("<f4").tobytes()
