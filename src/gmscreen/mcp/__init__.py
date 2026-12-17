"""GM's Screen for Claude: an MCP server (Model Context Protocol) that lets Claude Desktop and Claude Code read and
work in GM's Screen projects. Started by Claude, not by people:

    GMScreen (Mac app) --mcp
    python.exe app\\gm_screen.py --mcp          (Windows; Connect to Claude writes this into Claude's config)

    server.py   the MCP protocol over stdin / stdout (JSON-RPC, no extra libraries)
    tools.py    the tools: what Claude can read and do, built on gmscreen.core and gms_core
    connect.py  Connect to Claude: adds / removes the server in Claude Desktop's and Claude Code's settings
"""
SERVER_NAME = "gmscreen"
