import asyncio

from app.middleware.body_limit import RequestBodyLimitMiddleware


async def _run_request(messages, headers=(), limit=10):
    sent = []
    received = iter(messages)

    async def receive():
        return next(received)

    async def send(message):
        sent.append(message)

    async def downstream(scope, receive, send):
        while True:
            message = await receive()
            if not message.get("more_body", False):
                break
        await send({"type": "http.response.start", "status": 204, "headers": []})
        await send({"type": "http.response.body", "body": b""})

    middleware = RequestBodyLimitMiddleware(
        downstream,
        max_body_size=limit,
        paths={("POST", "/detections")},
    )
    await middleware(
        {
            "type": "http",
            "method": "POST",
            "path": "/detections",
            "headers": list(headers),
        },
        receive,
        send,
    )
    return sent


def test_streamed_body_limit_rejects_without_content_length():
    sent = asyncio.run(
        _run_request(
            [
                {"type": "http.request", "body": b"123456", "more_body": True},
                {"type": "http.request", "body": b"789012", "more_body": False},
            ]
        )
    )

    assert sent[0]["status"] == 413
    assert sent[1]["body"] == b'{"detail":"Request body too large"}'


def test_streamed_body_limit_uses_bytes_not_dishonest_content_length():
    sent = asyncio.run(
        _run_request(
            [
                {"type": "http.request", "body": b"12345678", "more_body": True},
                {"type": "http.request", "body": b"9012", "more_body": False},
            ],
            headers=((b"content-length", b"5"),),
        )
    )

    assert sent[0]["status"] == 413


def test_content_length_can_reject_before_receiving_body():
    sent = asyncio.run(
        _run_request(
            [],
            headers=((b"content-length", b"11"),),
        )
    )

    assert sent[0]["status"] == 413


def test_body_within_limit_reaches_endpoint_unchanged():
    sent = asyncio.run(
        _run_request(
            [{"type": "http.request", "body": b"1234567890", "more_body": False}],
            headers=((b"content-length", b"10"),),
        )
    )

    assert sent[0]["status"] == 204
