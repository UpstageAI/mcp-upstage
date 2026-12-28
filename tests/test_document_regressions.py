"""Run with UPSTAGE_API_KEY=dummy python -m pytest -q test_upstage_mcp.py
Requires the mcp-upstage checkout installed with its dev extras. No API calls.
"""
import asyncio
import json
import os
import subprocess
import sys
from datetime import datetime
from pathlib import Path
from unittest.mock import AsyncMock, Mock, patch

import pytest


@pytest.fixture
def modules(tmp_path, monkeypatch):
    monkeypatch.setenv("UPSTAGE_API_KEY", "dummy")
    monkeypatch.setenv("HOME", str(tmp_path))
    from upstage_mcp import document_parser, info_extractor, server
    monkeypatch.setattr(document_parser, "DOCUMENT_PARSING_DIR", tmp_path)
    monkeypatch.setattr(info_extractor, "INFO_EXTRACTION_DIR", tmp_path)
    monkeypatch.setattr(info_extractor, "SCHEMAS_DIR", tmp_path)
    for module in (document_parser, info_extractor):
        frozen = Mock()
        frozen.now.return_value = datetime(2026, 12, 27, 10, 11, 12)
        monkeypatch.setattr(module, "datetime", frozen)
    return document_parser, info_extractor, server


@pytest.mark.asyncio
async def test_parse_preserves_both_outputs(modules):
    parser, _, _ = modules
    paths = [await parser._save_document_parsing_result({"n": n}, "invoice.pdf")
             for n in (1, 2)]
    assert [json.loads(p.read_text())["n"] for p in paths] == [1, 2]


@pytest.mark.asyncio
@pytest.mark.parametrize("key", ["schema_used", "result_saved_to"])
async def test_extract_preserves_both_outputs(modules, tmp_path, key):
    _, extractor, _ = modules
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    with patch.object(extractor, "_generate_schema", AsyncMock(side_effect=[{"n": 1}, {"n": 2}])), \
         patch.object(extractor, "_extract_with_schema", AsyncMock(side_effect=[{"n": 1}, {"n": 2}])):
        results = [json.loads(await extractor.extract_information_from_file(str(pdf), "dummy"))
                   for _ in range(2)]
    paths = [r["metadata"][key] for r in results]
    assert [json.loads(Path(p).read_text())["n"] for p in paths] == [1, 2]


@pytest.mark.asyncio
async def test_inline_schema_through_mcp(modules):
    _, extractor, server = modules
    schema = {"type": "object", "properties": {"total": {"type": "number"}}}
    with patch.object(extractor, "extract_information_from_file", AsyncMock(return_value="ok")) as call:
        await server.mcp.call_tool("extract_information", {
            "file_path": "invoice.pdf", "schema_json": json.dumps(schema)
        })
    received = call.await_args.kwargs["schema_json"]
    assert (json.loads(received) if isinstance(received, str) else received) == schema


@pytest.mark.asyncio
@pytest.mark.parametrize("unbuffered", [False, True])
async def test_first_stdio_line_is_initialize_response(tmp_path, unbuffered):
    env = dict(os.environ, HOME=str(tmp_path), UPSTAGE_API_KEY="dummy")
    env.pop("PYTHONUNBUFFERED", None)
    if unbuffered:
        env["PYTHONUNBUFFERED"] = "1"
    proc = await asyncio.create_subprocess_exec(
        sys.executable, "-c", "from upstage_mcp import main; main()",
        env=env, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
    )
    try:
        request = {
            "jsonrpc": "2.0", "id": 1, "method": "initialize",
            "params": {"protocolVersion": "2024-11-05", "capabilities": {},
                       "clientInfo": {"name": "offline", "version": "1"}},
        }
        proc.stdin.write((json.dumps(request) + "\n").encode())
        await proc.stdin.drain()
        first = await asyncio.wait_for(proc.stdout.readline(), timeout=10)
        assert first.startswith(b"{"), first
        reply = json.loads(first)
        assert reply["id"] == 1 and "result" in reply
    finally:
        if proc.returncode is None:
            proc.terminate()
        await proc.communicate()


@pytest.mark.asyncio
async def test_concurrent_saves_preserve_existing_file(modules, tmp_path):
    from upstage_mcp.utils import async_json_dump

    path = tmp_path / "invoice.json"
    path.write_text("original")
    paths = await asyncio.gather(*(async_json_dump(i, path) for i in range(8)))
    assert path.read_text() == "original"
    assert [json.loads(p.read_text()) for p in paths] == list(range(8))


@pytest.mark.asyncio
@pytest.mark.parametrize("encoded", [True, False])
async def test_inline_schema_reaches_extraction(modules, tmp_path, encoded):
    _, extractor, _ = modules
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    schema = {"type": "object", "properties": {"total": {"type": "number"}}}
    with patch.object(extractor, "_extract_with_schema", AsyncMock(return_value={"total": 5})) as call:
        result = await extractor.extract_information_from_file(
            str(pdf), "dummy", schema_path="unused.json",
            schema_json=json.dumps(schema) if encoded else schema,
        )
    assert call.await_args.args[2] == schema
    assert json.loads(result)["metadata"]["schema_used"] is None


@pytest.mark.asyncio
@pytest.mark.parametrize("invalid", ["{", "[]", {}])
async def test_invalid_schema_skips_api_calls(modules, tmp_path, invalid):
    _, extractor, _ = modules
    pdf = tmp_path / "invoice.pdf"
    pdf.write_bytes(b"%PDF-1.4\n%%EOF")
    with patch.object(extractor, "_generate_schema") as generate, \
         patch.object(extractor, "_extract_with_schema") as extract:
        result = await extractor.extract_information_from_file(str(pdf), "dummy", schema_json=invalid)
    assert result.startswith("Error:")
    generate.assert_not_called()
    extract.assert_not_called()
