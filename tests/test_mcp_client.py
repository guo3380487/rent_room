from app.mcp.client import MCPClientManager


class FakeText:
    def __init__(self, text):
        self.text = text


class FakeResult:
    def __init__(self):
        self.isError = False
        self.content = [FakeText('{"result":{"query":"上海","results":[]}}')]
        self.structuredContent = {"result": {"query": "上海", "results": []}}


def test_unwraps_fastmcp_result_envelope():
    decoded = MCPClientManager._decode_result(FakeResult())
    assert decoded == {"query": "上海", "results": []}
