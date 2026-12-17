"""Compare the desktop retrieval pipeline with and without explicit file resolution."""

import argparse
import json
import math
import re
import shutil
import statistics
import tempfile
import time
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

from localai import answers, desktop, references, retrieval, workspace

FIXTURES = Path(__file__).parent / "fixtures"
CUTOFF = 5


def prepare(root, corpus, dataset, model_cache):
    workspace.initialize(root)
    if model_cache:
        shutil.copytree(model_cache, root / "models", dirs_exist_ok=True)
    shutil.copytree(FIXTURES / "mvp", corpus)
    for relative, content in dataset["documents"].items():
        path = corpus / relative
        path.parent.mkdir(exist_ok=True)
        path.write_text(content, encoding="utf-8")
    for folder in sorted(corpus.iterdir()):
        if folder.name != "pending":
            desktop.register(root, folder)
    start = time.perf_counter()
    desktop.index_workspace(root)
    index_seconds = time.perf_counter() - start
    desktop.register(root, corpus / "pending")
    (corpus / "vendor" / "retired.txt").unlink()
    return index_seconds


def measure(root, corpus, case):
    question = case["question"]
    start = time.perf_counter()
    hits = []
    try:
        hits = retrieval.search(root, question, limit=CUTOFF)
    except workspace.WorkspaceError:
        if "diagnostic" not in case:
            raise
    search_seconds = time.perf_counter() - start
    start = time.perf_counter()
    try:
        answer = answers.ask(root, question, limit=CUTOFF)
    except workspace.WorkspaceError as error:
        if "diagnostic" not in case:
            raise
        text, citations = str(error), set()
    else:
        text = answer.text
        citations = {
            (hit.path.relative_to(corpus).as_posix(), retrieval.source_label(hit.location))
            for hit in answer.sources.values()
        }
    answer_seconds = time.perf_counter() - start
    expected = case.get("sources", {})
    observed = {hit.path.relative_to(corpus).as_posix() for hit in hits}
    diagnostic = case.get("diagnostic")
    return {
        "id": case["id"],
        "recall": len(observed & expected.keys()) / len(expected) if expected else None,
        "answer_correct": all(re.search(fact, text, re.IGNORECASE) for fact in case["facts"]) if expected else None,
        "citations_correct": citations == set(expected.items()) if expected else None,
        "diagnostic_correct": diagnostic in text if diagnostic else None,
        "search_seconds": search_seconds,
        "answer_seconds": answer_seconds,
        "text": text.replace(str(corpus) + "/", ""),
        "sources": [{"path": path, "location": location} for path, location in sorted(citations)],
    }


def latency(times):
    times = sorted(times)
    return {"median_seconds": statistics.median(times), "p95_seconds": times[math.ceil(0.95 * len(times)) - 1]}


def summarize(results):
    labeled = [result for result in results if result["recall"] is not None]
    diagnostics = [result for result in results if result["diagnostic_correct"] is not None]
    return {
        "mean_source_recall_at_5": statistics.mean(result["recall"] for result in labeled),
        "correct_answers": sum(result["answer_correct"] for result in labeled),
        "correct_citation_sets": sum(result["citations_correct"] for result in labeled),
        "labeled_questions": len(labeled),
        "correct_diagnostics": sum(result["diagnostic_correct"] for result in diagnostics),
        "diagnostic_questions": len(diagnostics),
        "search_latency": latency(result["search_seconds"] for result in labeled),
        "answer_latency": latency(result["answer_seconds"] for result in labeled),
        "cases": results,
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--model-cache", type=Path, help="Copy an existing LocalAI models directory into the temporary workspace.")
    args = parser.parse_args()
    dataset = json.loads((FIXTURES / "retrieval-cases.json").read_text(encoding="utf-8"))
    with tempfile.TemporaryDirectory(prefix="localai-retrieval-") as run:
        root = Path(run).resolve() / "workspace"
        corpus = root.with_name("corpus")
        index_seconds = prepare(root, corpus, dataset, args.model_cache)
        answers.ask(root, "Where are the lighthouse workshop supplies?", limit=CUTOFF)
        modes = {"semantic_only": patch.object(references, "explicit_names", return_value=()), "file_resolution": nullcontext()}
        measurements = {mode: [] for mode in modes}
        for case in dataset["cases"]:
            for mode, context in modes.items():
                with context:
                    measurements[mode].append(measure(root, corpus, case))
        output = {"index_seconds": index_seconds, **{mode: summarize(results) for mode, results in measurements.items()}}
        print(json.dumps(output, indent=2))


if __name__ == "__main__":
    main()
