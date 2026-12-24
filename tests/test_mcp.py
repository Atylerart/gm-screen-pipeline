"""GM's Screen for Claude (gmscreen.mcp): the MCP protocol, the tools on a real project folder, the --mcp process over
stdin / stdout, and Connect to Claude's config edits."""
import json
import os
import subprocess
import sys

import pytest

from conftest import ROOT, SRC


def settings_with(root):
    from gms_core.util import write_json
    write_json(os.environ["GMS_SETTINGS"], {"recent_projects": [root], "last_project": root, "blender_exe": "",
                                            "painter_exe": "", "designer_exe": "", "ue_editor_exe": ""})


@pytest.fixture
def box(proj):
    from gmscreen.mcp.tools import Toolbox
    settings_with(proj["root"])
    return Toolbox(job_wait=5)


def call(box, tool, **args):
    text, data, err = box.call(tool, args)
    assert not err, text
    assert json.loads(text) == json.loads(json.dumps(data, default=str))
    return data


def call_err(box, tool, **args):
    text, data, err = box.call(tool, args)
    assert err and data is None
    return text


# ---------------------------------------------------------------------------
# Protocol
# ---------------------------------------------------------------------------
class FakeBox:
    instructions = "test"

    def definitions(self):
        return [{"name": "echo", "description": "", "inputSchema": {"type": "object"}}]

    def call(self, name, args):
        return json.dumps(args), args, False


def run_lines(lines, box=None):
    from gmscreen.mcp.server import Server
    out = []
    srv = Server(box or FakeBox(), lambda b: out.append(json.loads(b)))
    for line in lines:
        srv.handle_line(json.dumps(line), threaded=False)
    return out


def test_legacy_handshake_and_calls():
    out = run_lines([
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-06-18", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list", "params": {}},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "echo", "arguments": {"a": 1}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "nope", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 5, "method": "ping"},
        {"jsonrpc": "2.0", "id": 6, "method": "bogus"},
    ])
    assert [m["id"] for m in out] == [1, 2, 3, 4, 5, 6]      # the notification got no answer
    init = out[0]["result"]
    assert init["protocolVersion"] == "2025-06-18" and init["serverInfo"]["name"] == "gmscreen"
    assert init["capabilities"]["tools"] and init["instructions"] == "test"
    assert out[1]["result"]["tools"][0]["name"] == "echo" and "resultType" not in out[1]["result"]
    assert out[2]["result"]["structuredContent"] == {"a": 1} and out[2]["result"]["isError"] is False
    assert out[3]["error"]["code"] == -32602
    assert out[4]["result"] == {}
    assert out[5]["error"]["code"] == -32601


def test_unknown_legacy_version_gets_the_newest():
    out = run_lines([{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "1999-01-01"}}])
    assert out[0]["result"]["protocolVersion"] == "2025-11-25"


def test_modern_requests():
    meta = {"io.modelcontextprotocol/protocolVersion": "2026-07-28"}
    out = run_lines([
        {"jsonrpc": "2.0", "id": "d", "method": "server/discover", "params": {"_meta": meta}},
        {"jsonrpc": "2.0", "id": "l", "method": "tools/list", "params": {"_meta": meta}},
        {"jsonrpc": "2.0", "id": "c", "method": "tools/call", "params": {"_meta": meta, "name": "echo",
                                                                         "arguments": {}}},
        {"jsonrpc": "2.0", "id": "x", "method": "tools/list",
         "params": {"_meta": {"io.modelcontextprotocol/protocolVersion": "1900-01-01"}}},
    ])
    d = out[0]["result"]
    assert "2026-07-28" in d["supportedVersions"] and d["resultType"] == "complete"
    assert d["_meta"]["io.modelcontextprotocol/serverInfo"]["name"] == "gmscreen"
    assert out[1]["result"]["resultType"] == "complete" and out[1]["result"]["ttlMs"] > 0
    assert out[2]["result"]["resultType"] == "complete"
    assert out[3]["error"]["code"] == -32022 and out[3]["error"]["data"]["requested"] == "1900-01-01"


def test_bad_json():
    from gmscreen.mcp.server import Server
    out = []
    Server(FakeBox(), lambda b: out.append(json.loads(b))).handle_line("{nope", threaded=False)
    assert out[0]["error"]["code"] == -32700


def test_tool_definitions_are_valid():
    from gmscreen.mcp.tools import TOOLS, Toolbox
    names = [t["name"] for t in TOOLS]
    assert len(names) == len(set(names))
    for t in TOOLS:
        assert t["inputSchema"]["type"] == "object" and t["description"]
        assert hasattr(Toolbox, "t_" + t["name"]), t["name"]
        for r in t["inputSchema"].get("required", []):
            assert r in t["inputSchema"]["properties"]


# ---------------------------------------------------------------------------
# Tools on a project
# ---------------------------------------------------------------------------
def test_read_tools(box, proj):
    p = call(box, "list_projects")
    assert p["default"] == os.path.normpath(proj["root"]) and p["projects"][0]["name"] == "Elixir"
    s = call(box, "project_summary")
    assert s["name"] == "Elixir" and s["assets"]["total"] == 2 and s["environments"]["total"] == 1
    items = call(box, "list_items")["items"]
    assert {i["name"] for i in items} == {"Crate", "Harbor", "Lamp"}
    assert [i["name"] for i in call(box, "list_items", environment="Harbor")["items"]] == ["Harbor", "Lamp"]
    assert [i["name"] for i in call(box, "list_items", kind="asset", search="crat")["items"]] == ["Crate"]
    crate = call(box, "get_item", item="crate")
    assert crate["category"] == "Prop" and crate["folder"] == proj["crate"]
    mdl = next(t for t in crate["tasks"] if t["task"] == "MDL")
    assert mdl["work_file_exists"] is False and mdl["work_file_to_create"].endswith("Crate.blend")
    env = call(box, "get_item", item="Harbor")
    assert env["assets"] and env["unreal_level"]
    assert "No asset or environment 'Ghost'" in call_err(box, "get_item", item="Ghost")
    assert "No project" in call_err(box, "project_summary", project="Nope")
    assert call(box, "project_summary", project=proj["root"])["name"] == "Elixir"


def test_tracking_tools(box, proj):
    r = call(box, "set_task_status", item="Crate", task="Modeling", status="wip")
    assert r == {"item": r["item"], "task": "MDL", "from": "not_started", "to": "wip", "item_status": r["item_status"]}
    assert "change_to_skeletal" in call_err(box, "set_task_status", item="Crate", task="RIG", status="wip")
    assert "has no task" in call_err(box, "set_task_status", item="Crate", task="BLOCKOUT", status="wip")
    assert call(box, "assign_task", item="Crate", task="MDL", user="me")["assignee"]
    call(box, "add_note", item="Crate", task="MDL", text="Bevel the edges")
    u = call(box, "update_item", item="Crate", priority="high", tags=["hero"], milestone="Alpha")
    assert u["priority"] == "high" and u["tags"] == ["hero"] and u["milestone"] == "Alpha"
    assert call(box, "update_item", item="Crate", priority="")["priority"] == ""
    item = call(box, "get_item", item="Crate")
    assert item["task_statuses"]["MDL"] == "wip" and item["latest_notes"][0]["text"] == "Bevel the edges"
    acts = call(box, "list_activity", item="Crate")["activity"]
    assert {"status", "assign", "note", "edit"} <= {a["action"] for a in acts}
    assert call(box, "get_notes", item="Crate", task="TEX")["notes"] == []
    assert [n["text"] for n in call(box, "get_notes", item="Crate")["notes"]] == ["Bevel the edges"]
    # the file GM's Screen reads changed
    from gms_core import model
    assert model.entity_data(proj["crate"])["tasks"]["MDL"]["status"] == "wip"


def test_create_tools(box, proj):
    a = call(box, "create_asset", name="Barrel", category="prop", environment="Harbor", assign_to_me=True)
    assert a["created"]["environment"] == "Harbor" and os.path.isdir(a["folder"])
    assert "Not built" in a["blender_file"]                      # no Blender set up in these settings
    assert "Barrel" in call_err(box, "create_asset", name="Barrel", category="Prop", environment="Harbor")
    assert "Unknown category" in call_err(box, "create_asset", name="X1", category="Spaceship")
    e = call(box, "create_environment", name="Docks", build_blender_file=False)
    assert "blender_file" not in e and os.path.isfile(os.path.join(e["folder"], "environment.json"))
    assert {"Barrel", "Docks"} <= {i["name"] for i in call(box, "list_items")["items"]}


def test_issue_tools(box):
    i = call(box, "create_issue", title="Fix import", type="bug", priority="high", assignee="me", assets=["Crate"])
    assert i["key"].endswith("-1") and i["assets"] == ["Props/Prop/Crate"]
    assert call(box, "list_issues")["count"] == 1
    u = call(box, "update_issue", key=i["key"], status="done")
    assert u["status"] == "done"
    assert call(box, "list_issues")["count"] == 0
    assert call(box, "list_issues", include_closed=True)["count"] == 1
    assert "Unknown type" in call_err(box, "create_issue", title="x", type="epic")


def test_action_tools_explain_what_is_missing(box):
    assert call(box, "list_unpublished")["count"] == 0
    assert "isn't set up" in call_err(box, "open_task", item="Crate", task="MDL")
    assert "Nothing was published" in call_err(box, "publish", item="Crate", task="MDL")
    assert "nothing to publish" in call_err(box, "publish", item="Crate", task="IMPLEMENT")
    assert "isn't set up" in call_err(box, "open_level_in_unreal", environment="Harbor")
    assert "Unreal project" in call_err(box, "push_to_unreal", item="Crate", task="MDL")
    assert call(box, "job_status") == {"jobs": []}


def test_open_task_needs_permission_to_create(box, monkeypatch):
    from gms_core.util import read_json, write_json
    blender = os.path.join(os.path.dirname(os.environ["GMS_SETTINGS"]), "blender")
    open(blender, "w").close()
    s = read_json(os.environ["GMS_SETTINGS"])
    s["blender_exe"] = blender
    write_json(os.environ["GMS_SETTINGS"], s)
    assert "create_if_missing=true" in call_err(box, "open_task", item="Crate", task="MDL")


def test_jobs_report_and_finish(box):
    from gmscreen.mcp.tools import Toolbox
    tb = Toolbox(job_wait=0.01)
    import threading
    go = threading.Event()
    r = tb._wait_jobs(tb._job("wait", lambda log: (log("waiting"), go.wait(5), {"ok": True})[2]))
    assert r["state"] == "running" and "job_status" in r["note"]
    go.set()
    tb.jobs[r["job_id"]].thread.join(5)
    done = call(tb, "job_status", job_id=r["job_id"])
    assert done["state"] == "done" and done["result"] == {"ok": True} and done["log"] == ["waiting"]
    bad = tb._wait_jobs(tb._job("boom", lambda log: {"ok": False, "error": "x"}))
    tb.jobs[bad["job_id"]].thread.join(5)
    assert tb.jobs[bad["job_id"]].state == "failed"


# ---------------------------------------------------------------------------
# The --mcp process
# ---------------------------------------------------------------------------
def test_mcp_process_over_stdio(proj):
    settings_with(proj["root"])
    msgs = [
        {"jsonrpc": "2.0", "id": 1, "method": "initialize",
         "params": {"protocolVersion": "2025-11-25", "capabilities": {}, "clientInfo": {"name": "t", "version": "1"}}},
        {"jsonrpc": "2.0", "method": "notifications/initialized"},
        {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
        {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "list_items", "arguments": {}}},
        {"jsonrpc": "2.0", "id": 4, "method": "tools/call",
         "params": {"name": "set_task_status", "arguments": {"item": "Lamp", "task": "MDL", "status": "review"}}},
    ]
    stdin = "".join(json.dumps(m) + "\n" for m in msgs)
    p = subprocess.run([sys.executable, os.path.join(SRC, "gm_screen.py"), "--mcp"], input=stdin.encode(),
                       capture_output=True, timeout=120, env=dict(os.environ, PYTHONPATH=""))
    assert p.returncode == 0, p.stderr.decode()
    lines = p.stdout.decode().splitlines()
    out = {m["id"]: m for m in map(json.loads, lines)}         # stdout holds only protocol messages
    assert set(out) == {1, 2, 3, 4}
    assert out[1]["result"]["serverInfo"]["name"] == "gmscreen"
    assert len(out[2]["result"]["tools"]) > 15
    assert {i["name"] for i in out[3]["result"]["structuredContent"]["items"]} == {"Crate", "Harbor", "Lamp"}
    assert out[4]["result"]["structuredContent"]["to"] == "review"
    assert b"MCP server ready" in p.stderr


def test_isolated_stdout_reaches_stderr(tmp_path):
    """print() and programs started by the server write to stderr, never into the protocol."""
    script = tmp_path / "probe.py"
    script.write_text(
        "import sys, subprocess\n"
        f"sys.path.insert(0, {SRC!r})\n"
        "from gmscreen.mcp import server\n"
        "pin, pout = server._isolate_stdio()\n"
        "print('from print')\n"
        "subprocess.run([sys.executable, '-c', 'print(\"from child\")'])\n"
        "pout.write(b'PROTOCOL\\n')\n")
    p = subprocess.run([sys.executable, str(script)], capture_output=True, timeout=60)
    assert p.stdout == b"PROTOCOL\n" or p.stdout == b"PROTOCOL\r\n"
    assert b"from print" in p.stderr and b"from child" in p.stderr


# ---------------------------------------------------------------------------
# Connect to Claude
# ---------------------------------------------------------------------------
def test_connect_and_disconnect(tmp_path, monkeypatch):
    from gmscreen.mcp import connect
    monkeypatch.setattr(connect, "claude_cli", lambda: "")
    desk = connect.desktop_dirs()[0]
    os.makedirs(desk)
    cfg = os.path.join(desk, connect.CONFIG_FILE)
    with open(cfg, "w") as f:
        json.dump({"mcpServers": {"other": {"command": "x"}}, "theme": "dark"}, f)
    code = connect.code_config()
    with open(code, "w") as f:
        json.dump({"numStartups": 3}, f)
    log = []
    assert connect.connect(log.append)
    d = json.load(open(cfg))
    assert d["theme"] == "dark" and d["mcpServers"]["other"] == {"command": "x"}
    entry = d["mcpServers"]["gmscreen"]
    assert entry["args"][-1] == "--mcp" and entry["args"][0].endswith("gm_screen.py")
    assert os.path.isfile(entry["command"]) and os.path.isfile(entry["args"][0])
    assert json.load(open(code))["mcpServers"]["gmscreen"] == entry and json.load(open(code))["numStartups"] == 3
    assert [s for _, s in connect.status_rows()] == ["connected", "connected", "connected"]
    assert open(connect.skill_dest(), encoding="utf-8").read() == open(connect.skill_source(), encoding="utf-8").read()
    assert connect.connect(log.append)                                   # again: nothing changes
    assert any("already in" in m for m in log)
    assert connect.disconnect(log.append)
    assert "gmscreen" not in json.load(open(cfg))["mcpServers"] and "other" in json.load(open(cfg))["mcpServers"]
    assert "gmscreen" not in json.load(open(code))["mcpServers"]
    assert not os.path.exists(os.path.dirname(connect.skill_dest()))


def test_connect_leaves_a_broken_config_alone(monkeypatch):
    from gmscreen.mcp import connect
    monkeypatch.setattr(connect, "claude_cli", lambda: "")
    desk = connect.desktop_dirs()[0]
    os.makedirs(desk)
    cfg = os.path.join(desk, connect.CONFIG_FILE)
    with open(cfg, "w") as f:
        f.write("{broken")
    log = []
    assert not connect.connect(log.append)
    assert open(cfg).read() == "{broken"
    assert any("Claude Code: not found" in m for m in log)                 # no ~/.claude.json, no claude command


def test_integrations_cli_connects(monkeypatch):
    from gmscreen.core import integrations
    from gmscreen.mcp import connect
    monkeypatch.setattr(connect, "claude_cli", lambda: "")
    assert integrations.main(["install", "--claude"]) == 0
    assert connect.desktop_connected() and os.path.isfile(connect.skill_dest())
    assert integrations.uninstall(print)            # what the Windows uninstaller runs
    assert not connect.desktop_connected() and not os.path.exists(os.path.dirname(connect.skill_dest()))


def test_server_instructions_are_the_skill():
    from gmscreen.mcp import tools
    text = open(tools.SKILL_FILE, encoding="utf-8").read()
    assert text.startswith("---\nname: gm-screen\ndescription: ")
    assert not tools.INSTRUCTIONS.startswith("---") and tools.INSTRUCTIONS.startswith("# GM's Screen")
    for name in tools.TOOL_NAMES:                  # the skill explains every tool
        assert f"`{name}`" in text, name


def test_vendored_app_has_the_server(tmp_path):
    sys.path.insert(0, os.path.join(ROOT, "tools"))
    try:
        import vendor
    finally:
        sys.path.pop(0)
    out = vendor.build_app(str(tmp_path / "app"))
    assert os.path.isfile(os.path.join(out, "gmscreen", "mcp", "server.py"))
    assert os.path.isfile(os.path.join(out, "gmscreen", "mcp", "skill", "gm-screen", "SKILL.md"))


def test_change_to_skeletal(box, proj):
    """A static asset becomes skeletal (Rigging and Animation added); Unreal's SM_ is left alone."""
    from gms_core import model
    assert "change_to_skeletal" in call_err(box, "open_task", item="Crate", task="RIG")
    open(model.asset_file(proj["crate"]), "wb").close()        # a model file (no Blender here: not renamed)
    r = call(box, "change_to_skeletal", item="Crate")
    assert (r["engine_name_before"], r["engine_name"], r["tasks_added"]) == ("SM_Crate", "SK_Crate", ["RIG", "ANIM"])
    assert "SM_Crate stays" in r["unreal"] and "Not renamed" in r["blender_files"], r
    data = model.entity_data(proj["crate"])
    assert data["mesh_type"] == "skeletal" and data["engine_name"] == "SK_Crate" and \
        data["changed_to_skeletal"]["static_engine_name"] == "SM_Crate"
    assert {"RIG", "ANIM"} <= set(call(box, "get_item", item="Crate")["task_statuses"])
    assert "already a skeletal mesh" in call_err(box, "change_to_skeletal", item="Crate")
    assert any("skeletal" in a.get("text", "") for a in call(box, "list_activity", item="Crate")["activity"])


def test_concept_paintings_open_and_publish(box, proj, monkeypatch):
    """Concept opens a painting in Photoshop (blank one made only when asked), several need a name, and publish
    writes the flattened images into Ref/."""
    from gms_core import apps, concept
    from gms_core.util import read_json, write_json
    opened = []
    monkeypatch.setattr(apps, "open_painting", lambda app, path: opened.append((app, path)) or f"opening in {app}")
    assert "Photoshop" in call_err(box, "open_task", item="Crate", task="CONCEPT", app="photoshop")   # no path set
    ps = os.path.join(os.path.dirname(os.environ["GMS_SETTINGS"]), "Photoshop.exe")
    open(ps, "w").close()
    s = read_json(os.environ["GMS_SETTINGS"])
    s["photoshop_exe"] = ps
    write_json(os.environ["GMS_SETTINGS"], s)
    assert "create_if_missing=true" in call_err(box, "open_task", item="Crate", task="CONCEPT")
    r = call(box, "open_task", item="Crate", task="CONCEPT", create_if_missing=True)     # default: Photoshop
    assert opened[-1] == ("photoshop", r["opened"]) and r["opened"].endswith("Crate_Concept.psd")
    call(box, "open_task", item="Crate", task="CONCEPT", app="photoshop", painting="new")
    assert "2 paintings" in call_err(box, "open_task", item="Crate", task="CONCEPT")
    r = call(box, "open_task", item="Crate", task="CONCEPT", painting="Crate_Concept_02.psd")
    assert r["opened"].endswith("Crate_Concept_02.psd")
    row = next(t for t in call(box, "get_item", item="Crate")["tasks"] if t["task"] == "CONCEPT")
    assert [p["file"] for p in row["paintings"]] == ["Crate_Concept.psd", "Crate_Concept_02.psd"] and \
        row["opens_in"] == "photoshop"
    r = call(box, "publish", item="Crate", task="CONCEPT", paintings=["Crate_Concept_02.psd"])
    assert r["result"]["published"] == 1, r
    assert os.path.isfile(concept.image_path(proj["crate"], os.path.join(proj["crate"], "Crate_Concept_02.psd")))
    assert concept.painting_state(proj["crate"], os.path.join(proj["crate"], "Crate_Concept.psd")) == "none"
