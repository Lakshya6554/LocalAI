"""Verify offline OCR and visual retrieval using already downloaded model caches."""

import argparse
import shutil
import tempfile
from pathlib import Path

import pymupdf
from sklearn.datasets import load_sample_image
from PIL import Image

from localai import answers, desktop, embeddings, retrieval, vision, workspace


def verify(root, photos, caches):
    workspace.initialize(root)
    for repo in (vision.CLIP[0], vision.CAPTION[0], embeddings.DEFAULT_MODEL):
        name = "models--" + repo.replace("/", "--")
        source = next((base / name for base in caches if (base / name).is_dir()), None)
        if source is None:
            raise FileNotFoundError(f"Missing cached model {repo}")
        shutil.copytree(source, root / "models" / name)
    photos.mkdir()
    workspace.register_folder(root, photos)
    for number, name in enumerate(("china.jpg", "flower.jpg")):
        Image.fromarray(load_sample_image(name)).save(photos / f"{number}.png")

    with pymupdf.open() as document:
        page = document.new_page(width=440, height=120)
        page.insert_text((25, 70), "Refund deadline", fontsize=34)
        image = page.get_pixmap(matrix=pymupdf.Matrix(3, 3))
        image.save(photos / "receipt.png")
    with pymupdf.open() as document:
        document.new_page().insert_text((70, 70), "Garden notes")
        page = document.new_page(width=440, height=120)
        page.insert_image(page.rect, filename=str(photos / "receipt.png"))
        document.save(photos / "policy.pdf")

    vision.setup(root)
    warnings = desktop.index_workspace(root)
    assert not warnings, warnings
    for query, filename in (("Chinese architecture", "0.png"), ("a pink flower", "1.png")):
        answer = answers.ask(root, f"Find photos of {query}")
        assert answer.sources[1].path == photos / filename, answer
        print(query, answer.sources[1].path)
    hits = retrieval.search(root, "Refund deadline", limit=2)
    assert {(hit.path, hit.location.get("page")) for hit in hits} == {
        (photos / "receipt.png", None), (photos / "policy.pdf", 2),
    }, hits
    print("OCR image and PDF page references passed")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("caches", type=Path, nargs="+", help="Workspace models directories")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory() as directory:
        base = Path(directory).resolve()
        verify(base / "workspace", base / "photos", args.caches)
