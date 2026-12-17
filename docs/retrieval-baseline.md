# M6.4 retrieval baseline

The [regression set](../tests/fixtures/retrieval-cases.json) extends the synthetic MVP corpus with two versions of a policy, a pending draft, and a file removed after indexing. Seven questions have labeled facts and source locations. Five more check duplicate names, a missing name, a deleted file, pending indexing, and failed extraction.

Both modes use the same corpus, embeddings, top-five cutoff, and Ollama model. The semantic-only control disables explicit file resolution and its associated prompt fields. Source recall counts how many labeled files appear in the top five, averaged over the seven labeled questions. An answer passes when it contains every labeled fact. A citation set passes when its file paths and reported locations match the labels. Diagnostic cases have a separate score. Latencies cover one warm pass over the seven labeled questions per mode. With seven samples, p95 is the slowest sample.

| Metric | Semantic only | Explicit file resolution |
| --- | ---: | ---: |
| Mean source recall at 5 | 100% | 100% |
| Answers with all expected facts | 4/7 | 7/7 |
| Exact citation sets | 4/7 | 7/7 |
| Correct file diagnostics | 0/5 | 5/5 |
| Search latency, median / p95 | 0.70 / 1.37 s | 0.22 / 2.41 s |
| Answer latency, median / p95 | 12.10 / 17.73 s | 10.86 / 14.24 s |

The semantic-only run retrieved the expected files for the short exact filename question, the quoted relative path question, and the question naming two files. The model returned insufficient evidence on all three. It also answered from a deleted file that was still in the vector index. Explicit resolution supplied the requested filenames with the passages, limited retrieval to those files, and detected the deleted file before generation. Both modes answered the topical filename question, the two paraphrases, and the unnamed two-file question correctly.

Measured on December 17, 2026, using Apple Silicon macOS 26.0, Python 3.13.9, embedded Qdrant via `qdrant-client` 1.20.1, Sentence Transformers 5.7.0 with the configured `all-MiniLM-L6-v2` revision, and Ollama 0.40.22 with `qwen2.5:1.5b`. Indexing the fixture workspace took 12.41 s with a populated model cache. Treat latency as a measurement of this run under its host load. The small corpus and single pass give a local baseline for future runs.

Run from the project root with the Python environment activated and local Ollama serving `qwen2.5:1.5b`. The runner creates a temporary workspace and prints per-case results and aggregate metrics as JSON. Pass `--model-cache` with an existing LocalAI models directory to reuse cached embeddings.

```sh
PYTHONPATH=src python tests/benchmark_retrieval.py --model-cache ~/.localai/models
```
