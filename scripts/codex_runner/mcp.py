"""Minimal synchronous stdio MCP server for the pinned CLI."""
import json
import os
import sys


def serve(tools, start):
    # Launched via env -i. Allow only startup metadata from Python and macOS.
    if os.environ.keys() - {"LC_CTYPE", "__CF_USER_TEXT_ENCODING", "SDKROOT", "CPATH", "LIBRARY_PATH", "MANPATH"}:
        sys.exit(1)
    call = start()
    for line in sys.stdin:
        request = json.loads(line)
        if "id" not in request:
            continue
        method, params = request["method"], request.get("params", {})
        name = params.get("name")
        args = params.get("arguments", {})
        if method == "initialize":
            result = dict(protocolVersion=params["protocolVersion"], capabilities={"tools": {}},
                          serverInfo={"name": "device", "version": "1"})
        elif method == "tools/list":
            result = {"tools": tools}
        elif method == "tools/call":
            result = call(name, args)
        else:
            result = {"isError": True, "content": [{"type": "text", "text": "Denied"}]}
        print(json.dumps(dict(jsonrpc="2.0", id=request["id"], result=result)), flush=True)
