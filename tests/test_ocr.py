import base64
import io

import pymupdf
from PIL import Image

from localai import desktop, extraction, indexing, retrieval, scanner, workspace
from test_semantic_search import FixtureEmbedder


def test_ocr_search_and_preview(tmp_path, monkeypatch):
    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    monkeypatch.setattr(indexing, "Embedder", FixtureEmbedder)
    monkeypatch.setattr(retrieval, "Embedder", FixtureEmbedder)

    with pymupdf.open() as document:
        page = document.new_page(width=440, height=120)
        page.insert_text((25, 70), "Refund deadline", fontsize=34)
        raster = page.get_pixmap(matrix=pymupdf.Matrix(3, 3)).tobytes("png")
    images = [docs / f"receipt.{ext}" for ext in ("PNG", "jpg", "jpeg", "webp")]
    with Image.open(io.BytesIO(raster)) as image:
        for path in images:
            image.save(path)
    with pymupdf.open() as document:
        document.new_page().insert_text((45, 70), "Garden notes")
        page = document.new_page(width=440, height=120)
        page.insert_image(page.rect, stream=raster)
        document.new_page()
        document.save(docs / "mixed.pdf")

    assert not desktop.index_workspace(root)
    hits = retrieval.search(root, "refund", limit=10)
    assert {hit.path for hit in hits if "Refund deadline" in hit.text} == set(images + [docs / "mixed.pdf"])
    assert [(hit.text, hit.location) for hit in hits if hit.path.suffix == ".pdf"] == [
        ("Refund deadline", {"page": 2}), ("Garden notes", {"page": 1}),
    ]
    assert [h.path for h in retrieval.search(root, "refund", file_type="png")] == images[:1]
    assert {h.path for h in retrieval.search(root, "refund", file_type="jpg")} == set(images[1:3])
    for path in images:
        preview = desktop.dispatch(root, {"action": "preview", "path": str(path), "label": ""})
        assert preview["kind"] == "image"
        assert base64.b64decode(preview["image"]).startswith(b"\x89PNG")
    assert retrieval.search(root, 'refund in "receipt.PNG"')[0].path == images[0]

    # Upgrading a workspace schedules previously processed PDFs for OCR once.
    with workspace.connect(root) as db:
        db.execute("PRAGMA user_version = 5")
    results = list(extraction.extract_pending(root))
    assert [(r.path.name, r.blocks) for r in results] == [("mixed.pdf", 2)]
    assert not list(extraction.extract_pending(root))
    assert [r.path.name for r in indexing.index_pending(root)] == ["mixed.pdf"]


def test_invalid_image_isolated_from_blank_images(tmp_path):
    root = tmp_path.resolve() / "workspace"
    docs = root.parent / "docs"
    docs.mkdir()
    workspace.initialize(root)
    workspace.register_folder(root, docs)
    Image.new("RGBA", (320, 160), (0, 0, 0, 0)).save(docs / "blank.png")
    (docs / "broken.jpg").write_bytes(b"not an image")
    scanner.reconcile(root, docs, ())
    results = {result.path.name: result for result in extraction.extract_pending(root)}
    assert not results["blank.png"].error and results["blank.png"].blocks == 0
    assert "decode JPEG" in results["broken.jpg"].error
