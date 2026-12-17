"""Measure three warm, identical Ollama requests from either runtime."""

import json
import statistics
from http.client import HTTPConnection


def request(method, route, payload=None):
    connection = HTTPConnection("127.0.0.1", 11434, timeout=180)
    try:
        if payload is None:
            connection.request(method, route)
        else:
            connection.request(method, route, json.dumps(payload), {"Content-Type": "application/json"})
        response = connection.getresponse()
        data = json.loads(response.read())
        if response.status != 200:
            raise RuntimeError(data)
        return data
    finally:
        connection.close()


def main():
    model = "qwen2.5:1.5b"
    payload = {
        "model": model, "stream": False, "keep_alive": "5m",
        "messages": [
            {"role": "system", "content": "Answer briefly using only the supplied policy."},
            {"role": "user", "content": "Policy: Submit reimbursement within 14 days via Orchid. What is the deadline and which portal should I use?"},
        ],
        "options": {"temperature": 0, "num_ctx": 12288, "num_predict": 128},
    }
    request("POST", "/api/chat", payload)
    results = [request("POST", "/api/chat", payload) for _ in range(3)]
    assert all("14" in result["message"]["content"] and "Orchid" in result["message"]["content"] for result in results)
    tag = next(item for item in request("GET", "/api/tags")["models"] if item["name"] == model)
    loaded = next(item for item in request("GET", "/api/ps")["models"] if item["name"] == model)
    print(json.dumps({
        "version": request("GET", "/api/version")["version"], "digest": tag["digest"],
        "size_vram": loaded["size_vram"], "tokens": [result["eval_count"] for result in results],
        "sample_seconds": [result["total_duration"] / 1e9 for result in results],
        "median_seconds": statistics.median(result["total_duration"] / 1e9 for result in results),
        "median_tokens_per_second": statistics.median(result["eval_count"] * 1e9 / result["eval_duration"] for result in results),
    }, indent=2))


if __name__ == "__main__":
    main()
