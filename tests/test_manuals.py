"""Cross-check guide navigation and adapter examples against the checkout."""

import ast
import json
from pathlib import Path
import re
import tomllib

ROOT = Path(__file__).resolve().parents[1]


def test_documentation_targets(client):
    """Verify all relative links and fragments in the rendered documentation."""
    from public_guides import PUBLIC_GUIDES
    guides = {path.name: client.get("/api/docs/content/" + path.name).get_json()["html"]
              for path in (ROOT / "docs").glob("*.md") if path.name in PUBLIC_GUIDES}
    assert set(guides) == PUBLIC_GUIDES
    for name, html in guides.items():
        for target in re.findall(r'<a href="([^"]+)"', html):
            if "://" in target:
                continue
            guide, _, anchor = target.partition("#")
            destination = guide or name
            assert destination in guides, (name, target)
            if anchor:
                assert f'id="{anchor}"' in guides[destination], (name, target)


def test_mcp_manual():
    """Require a documented entry for each declared tool and matching client examples."""
    manual = (ROOT / "docs/19_MCP_SERVER.md").read_text()
    tree = ast.parse((ROOT / "stratscorer_mcp.py").read_text())
    tools = {node.name for node in tree.body if isinstance(node, ast.FunctionDef)
             and any(isinstance(d, ast.Name) and d.id in ("_read_tool", "_write_tool")
                     for d in node.decorator_list)}
    assert len(tools) == 28
    assert all(f"`{name}`" in manual for name in tools)
    local_section, lan_section = manual.split("## Private LAN connection")
    examples = dict(re.findall(r"```(json|toml)\n(.*?)\n```", local_section, re.DOTALL))
    local = json.loads(examples["json"])["mcpServers"]["stratscorer"]
    assert local == tomllib.loads(examples["toml"])["mcp_servers"]["stratscorer"]
    assert local["env"] == {"MCP_TRANSPORT": "stdio", "STRATSCORER_API_PORT": "5001"}
    configs = ROOT / "clients/lan"
    remote = dict(re.findall(r"```(json|toml)\n(.*?)\n```", lan_section, re.DOTALL))
    assert tomllib.loads(remote["toml"]) == tomllib.loads((configs / "codex.toml").read_text())
    assert tomllib.loads(remote["toml"])["mcp_servers"]["stratscorer"] == {
        "url": "http://SERVER_IP:5000/mcp", "startup_timeout_sec": 20.0, "tool_timeout_sec": 120.0}
    assert "--url http://SERVER_IP:5001/mcp" in manual
    assert json.loads(remote["json"]) == json.loads((configs / "claude-code.json").read_text())
    for name in ("codex.toml", "claude-code.json", "hermes.yaml", "openclaw.json"):
        example = (configs / name).read_text()
        assert "http://SERVER_IP:5000/mcp" in example
        assert "STRATSCORER_MCP_TOKEN" not in example
        assert "Authorization" not in example
        assert "ss26_" not in example


def test_private_audit_is_unpublished(client, tmp_path, monkeypatch):
    """Exclude private evidence from both documentation endpoints."""
    import app
    monkeypatch.setattr(app, "__file__", str(tmp_path / "app.py"))
    docs = tmp_path / "docs"
    docs.mkdir()
    (docs / "START_HERE.md").write_text("# Public")
    excluded = ("MCP_PRE_PRODUCTION_AUDIT.md", "20_INTERNAL_AUDIT.md", "21_PRIVATE.md")
    for private in excluded:
        (docs / private).write_text("# Internal")
    listing = client.get("/api/docs/list").get_data(as_text=True)
    assert "Public" in listing and "Internal" not in listing
    for private in excluded:
        assert private not in listing
        assert client.get("/api/docs/content/" + private).status_code == 404
