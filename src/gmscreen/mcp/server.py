"""The MCP protocol over stdin / stdout: newline-delimited JSON-RPC 2.0, Python standard library only.

Answers both kinds of client:
  * clients that open with "initialize" (MCP 2025-11-25 and earlier: Claude Desktop and Claude Code today), and
  * clients that send the protocol version with every request (MCP 2026-07-28: "server/discover", no handshake).

stdout carries only protocol messages. Everything else the pipeline prints (log lines, Blender / Unreal output from
programs it starts) goes to stderr, which Claude keeps as the server's log: run() moves the real stdout to a private
file descriptor first and points fd 1 (and Windows' standard output handle) at stderr, so programs started later
can't write into the protocol either.
"""
import json
import os
import sys
import threading
import traceback

from .. import APP_NAME, APP_VERSION
from . import SERVER_NAME

MODERN_VERSIONS = ["2026-07-28"]
LEGACY_VERSIONS = ["2025-11-25", "2025-06-18", "2025-03-26", "2024-11-05"]
META_VERSION = "io.modelcontextprotocol/protocolVersion"
META_SERVER = "io.modelcontextprotocol/serverInfo"
LIST_TTL_MS = 3600000

# JSON-RPC errors
PARSE_ERROR, INVALID_REQUEST, METHOD_NOT_FOUND, INVALID_PARAMS, INTERNAL_ERROR = -32700, -32600, -32601, -32602, -32603
UNSUPPORTED_VERSION = -32022


class RpcError(Exception):
    def __init__(self, code, message, data=None):
        super().__init__(message)
        self.code, self.message, self.data = code, message, data


def server_info():
    return {"name": SERVER_NAME, "title": APP_NAME, "version": APP_VERSION}


class Server:
    """One MCP server. toolbox: an object with instructions (str), definitions() -> [tool dict] and
    call(name, arguments) -> (text, structured, is_error). write(bytes) sends one message line."""

    def __init__(self, toolbox, write):
        self.toolbox = toolbox
        self._write = write
        self._lock = threading.Lock()
        self._running = set()

    # --- sending
    def send(self, msg):
        data = (json.dumps(msg, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")
        with self._lock:
            self._write(data)

    def _reply(self, rid, result=None, error=None):
        msg = {"jsonrpc": "2.0", "id": rid}
        if error is not None:
            msg["error"] = error
        else:
            msg["result"] = result
        self.send(msg)

    # --- receiving
    def handle_line(self, line, threaded=True):
        """One line from the client. Requests run on their own thread (a long tool call doesn't hold up the
        others); notifications and responses need no answer."""
        line = line.strip()
        if not line:
            return
        try:
            msg = json.loads(line)
        except ValueError:
            self._reply(None, error={"code": PARSE_ERROR, "message": "Parse error"})
            return
        for m in (msg if isinstance(msg, list) else [msg]):
            if not isinstance(m, dict) or m.get("jsonrpc") != "2.0":
                self._reply(m.get("id") if isinstance(m, dict) else None,
                            error={"code": INVALID_REQUEST, "message": "Invalid request"})
                continue
            if "method" not in m or "id" not in m:
                continue            # a notification (initialized, cancelled, ...) or a response: nothing to answer
            if threaded:
                t = threading.Thread(target=self._handle_request, args=(m,), daemon=True,
                                     name=f"mcp-{m.get('method')}")
                self._running.add(t)
                t.start()
            else:
                self._handle_request(m)

    def wait(self, timeout=None):
        """Wait for the requests still being answered (the client closed stdin after sending them)."""
        for t in list(self._running):
            t.join(timeout)

    def _handle_request(self, m):
        try:
            self._answer(m)
        finally:
            self._running.discard(threading.current_thread())

    def _answer(self, m):
        rid = m.get("id")
        try:
            result = self.dispatch(m["method"], m.get("params") or {})
        except RpcError as e:
            err = {"code": e.code, "message": e.message}
            if e.data is not None:
                err["data"] = e.data
            self._reply(rid, error=err)
        except Exception as e:  # noqa: BLE001  (one broken request must not stop the server)
            traceback.print_exc()
            self._reply(rid, error={"code": INTERNAL_ERROR, "message": f"{type(e).__name__}: {e}"})
        else:
            self._reply(rid, result=result)

    def dispatch(self, method, params):
        if not isinstance(params, dict):
            raise RpcError(INVALID_PARAMS, "params must be an object")
        meta = params.get("_meta") if isinstance(params.get("_meta"), dict) else {}
        modern = META_VERSION in meta
        if modern and meta[META_VERSION] not in MODERN_VERSIONS + LEGACY_VERSIONS:
            raise RpcError(UNSUPPORTED_VERSION, "Unsupported protocol version",
                           {"supported": MODERN_VERSIONS + LEGACY_VERSIONS, "requested": meta[META_VERSION]})
        if method == "initialize":
            want = params.get("protocolVersion")
            return {"protocolVersion": want if want in LEGACY_VERSIONS else LEGACY_VERSIONS[0],
                    "capabilities": {"tools": {"listChanged": False}},
                    "serverInfo": server_info(),
                    "instructions": self.toolbox.instructions}
        if method == "server/discover":
            return {"resultType": "complete", "supportedVersions": MODERN_VERSIONS + LEGACY_VERSIONS,
                    "capabilities": {"tools": {}}, "_meta": {META_SERVER: server_info()},
                    "instructions": self.toolbox.instructions, "ttlMs": LIST_TTL_MS, "cacheScope": "private"}
        if method == "ping":
            return {}
        if method == "tools/list":
            out = {"tools": self.toolbox.definitions()}
            if modern:
                out.update(resultType="complete", ttlMs=LIST_TTL_MS, cacheScope="private",
                           _meta={META_SERVER: server_info()})
            return out
        if method == "tools/call":
            name = params.get("name")
            args = params.get("arguments") or {}
            if not isinstance(name, str) or not isinstance(args, dict):
                raise RpcError(INVALID_PARAMS, "tools/call needs a tool name and an arguments object")
            if name not in {t["name"] for t in self.toolbox.definitions()}:
                raise RpcError(INVALID_PARAMS, f"Unknown tool: {name}")
            text, structured, is_error = self.toolbox.call(name, args)
            out = {"content": [{"type": "text", "text": text}], "isError": bool(is_error)}
            if structured is not None:
                out["structuredContent"] = structured
            if modern:
                out.update(resultType="complete", _meta={META_SERVER: server_info()})
            return out
        if method in ("resources/list", "prompts/list"):
            return {method.split("/")[0]: []}
        if method == "resources/templates/list":
            return {"resourceTemplates": []}
        raise RpcError(METHOD_NOT_FOUND, f"Method not found: {method}")


# ---------------------------------------------------------------------------
# stdio
# ---------------------------------------------------------------------------
def _isolate_stdio():
    """(protocol in, protocol out): private copies of stdin / stdout. Afterwards fd 0 reads nothing and fd 1 goes
    to stderr, for this process (print) and every program it starts."""
    proto_in = os.fdopen(os.dup(0), "rb", buffering=0)
    proto_out = os.fdopen(os.dup(1), "wb", buffering=0)
    try:
        sys.stdout.flush()
    except Exception:  # noqa: BLE001
        pass
    os.dup2(2, 1)
    null = os.open(os.devnull, os.O_RDONLY)
    os.dup2(null, 0)
    os.close(null)
    if sys.platform.startswith("win"):     # programs started later inherit the standard handles, not the fds
        try:
            import ctypes
            import msvcrt
            k32 = ctypes.WinDLL("kernel32", use_last_error=True)
            k32.SetStdHandle.argtypes = [ctypes.c_uint32, ctypes.c_void_p]
            k32.SetStdHandle(0xFFFFFFF5, msvcrt.get_osfhandle(1))    # STD_OUTPUT_HANDLE = -11
            k32.SetStdHandle(0xFFFFFFF6, msvcrt.get_osfhandle(0))    # STD_INPUT_HANDLE = -10
        except Exception:  # noqa: BLE001
            traceback.print_exc()
    sys.stdout = sys.stderr
    sys.stdin = open(os.devnull, "r")
    return proto_in, proto_out


def run(toolbox=None):
    """Serve on stdin / stdout until the client closes stdin. Returns the exit code."""
    proto_in, proto_out = _isolate_stdio()
    if toolbox is None:
        from .tools import Toolbox
        toolbox = Toolbox()

    def write(data):
        proto_out.write(data)
        proto_out.flush()

    server = Server(toolbox, write)
    print(f"{APP_NAME} {APP_VERSION} MCP server ready (Python {sys.version.split()[0]}, {sys.executable})",
          file=sys.stderr, flush=True)
    while True:
        line = proto_in.readline()
        if not line:
            break
        server.handle_line(line.decode("utf-8", errors="replace"))
    server.wait()
    toolbox.shutdown()
    return 0
