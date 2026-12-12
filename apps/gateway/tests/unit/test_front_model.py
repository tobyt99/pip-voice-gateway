import json

import httpx
import pytest

from pip_gateway.adapters.front_model import FrontDone, FrontModelError, OpenRouterFrontModel, TextChunk, ToolCall


def sse(*chunks):
    return "".join(f"data: {json.dumps(c)}\n\n" for c in chunks) + "data: [DONE]\n\n"


def model_for(handler):
    return OpenRouterFrontModel(api_key="k", http=httpx.AsyncClient(transport=httpx.MockTransport(handler)))


async def collect(model):
    return [e async for e in model.stream([{"role": "user", "content": "hi"}], [])]


async def test_text_and_a_tool_call_split_across_chunks_are_put_back_together():
    body = sse(
        {"provider": "Amazon Bedrock", "choices": [{"delta": {"content": "Let me "}}]},
        {"choices": [{"delta": {"content": "check."}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "id": "t1", "function": {"name": "ask_pip",
                                                                                     "arguments": '{"requ'}}]}}]},
        {"choices": [{"delta": {"tool_calls": [{"index": 0, "function": {"arguments": 'est": "Calendar"}'}}]}}]},
        {"choices": [], "usage": {"cost": 0.0002}},
    )
    sent = {}

    def handler(request):
        sent.update(json.loads(request.content))
        assert request.headers["authorization"] == "Bearer k"
        return httpx.Response(200, text=body)

    events = await collect(model_for(handler))
    assert events == [TextChunk("Let me "), TextChunk("check."),
                      ToolCall(call_id="t1", name="ask_pip", arguments={"request": "Calendar"}),
                      FrontDone(cost_usd=0.0002, served_by="Amazon Bedrock")]
    assert sent["stream"] is True and sent["reasoning"] == {"enabled": False}


async def test_an_http_error_is_a_front_model_error():
    with pytest.raises(FrontModelError, match="http_429"):
        await collect(model_for(lambda request: httpx.Response(429, text="slow down")))
