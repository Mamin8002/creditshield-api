from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest

from creditshield.adapters.qwen import LlamaServerTokenizer, QwenRuntimeConfig
from creditshield.adapters.qwen.errors import QwenUnavailable
from creditshield.adapters.qwen.transport import LlamaServerHttpTransport


class _AcceptingGate:
    def assert_authorized(self) -> None:
        return


def _serve_tokenizer(*, token_response: Any = None):
    requests: list[tuple[str, dict[str, object]]] = []

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
            raw = self.rfile.read(int(self.headers["Content-Length"]))
            requests.append((self.path, json.loads(raw)))
            if self.path == "/apply-template":
                response: object = {"prompt": "<|im_start|>system\npolicy<|im_end|>"}
            elif self.path == "/tokenize":
                response = (
                    token_response if token_response is not None else {"tokens": [1, 2, 3, 4]}
                )
            else:
                response = {"unexpected": True}
            encoded = json.dumps(response).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    return server, thread, requests


def test_tokenizer_counts_actual_applied_chat_template_through_llama_endpoints() -> None:
    server, thread, requests = _serve_tokenizer()
    try:
        config = QwenRuntimeConfig(
            enabled=True,
            base_url=f"http://127.0.0.1:{server.server_port}",
        )
        messages = [
            {"role": "system", "content": "mandatory policy"},
            {"role": "user", "content": "/think Почему?"},
        ]
        assert LlamaServerTokenizer(config, artifact_gate=_AcceptingGate())(messages) == 4
        assert [path for path, _ in requests] == ["/apply-template", "/tokenize"]
        assert requests[0][1] == {"messages": messages}
        assert requests[1][1] == {
            "content": "<|im_start|>system\npolicy<|im_end|>",
            "add_special": False,
            "parse_special": True,
            "with_pieces": False,
        }
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


@pytest.mark.parametrize(
    "response",
    [
        {"tokens": [1, True]},
        {"tokens": [-1]},
        {"tokens": "not-an-array"},
        {"tokens": [], "extra": "forbidden"},
    ],
)
def test_tokenizer_rejects_malformed_token_ids(response: dict[str, object]) -> None:
    server, thread, _requests = _serve_tokenizer(token_response=response)
    try:
        tokenizer = LlamaServerTokenizer(
            QwenRuntimeConfig(enabled=True, base_url=f"http://127.0.0.1:{server.server_port}"),
            artifact_gate=_AcceptingGate(),
        )
        with pytest.raises(QwenUnavailable, match="tokenization result"):
            tokenizer([{"role": "user", "content": "question"}])
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)


def test_tokenizer_is_disabled_until_runtime_is_explicitly_enabled() -> None:
    with pytest.raises(QwenUnavailable, match="disabled"):
        LlamaServerTokenizer(QwenRuntimeConfig())([{"role": "user", "content": "question"}])


def test_tokenizer_fails_closed_without_trusted_artifact_gate() -> None:
    tokenizer = LlamaServerTokenizer(QwenRuntimeConfig(enabled=True))
    with pytest.raises(QwenUnavailable, match="authorization is unavailable"):
        tokenizer([{"role": "user", "content": "private prompt"}])


def test_transport_has_one_bounded_inflight_request_slot() -> None:
    request_started = threading.Event()
    release_request = threading.Event()

    class Handler(BaseHTTPRequestHandler):
        def do_POST(self) -> None:  # noqa: N802 - stdlib HTTP handler API
            self.rfile.read(int(self.headers["Content-Length"]))
            request_started.set()
            release_request.wait(timeout=2)
            encoded = b'{"tokens":[1]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(encoded)))
            self.end_headers()
            self.wfile.write(encoded)

        def log_message(self, _format: str, *_args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    base_url = f"http://127.0.0.1:{server.server_port}"
    slow = LlamaServerHttpTransport(
        QwenRuntimeConfig(enabled=True, base_url=base_url, timeout_seconds=2.0)
    )
    queued = LlamaServerHttpTransport(
        QwenRuntimeConfig(enabled=True, base_url=base_url, timeout_seconds=0.1)
    )
    results: list[dict[str, object]] = []
    errors: list[BaseException] = []

    def first_request() -> None:
        try:
            results.append(slow.post_json("/tokenize", {"content": "hello"}))
        except BaseException as exc:  # capture the background thread failure for assertion
            errors.append(exc)

    worker = threading.Thread(target=first_request)
    worker.start()
    try:
        assert request_started.wait(timeout=1)
        with pytest.raises(QwenUnavailable, match="queue is full"):
            queued.post_json("/tokenize", {"content": "second"})
    finally:
        release_request.set()
        worker.join(timeout=2)
        server.shutdown()
        server.server_close()
        thread.join(timeout=2)
    assert not errors
    assert results == [{"tokens": [1]}]
