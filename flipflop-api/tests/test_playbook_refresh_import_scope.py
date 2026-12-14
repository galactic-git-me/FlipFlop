import ast
from pathlib import Path


def test_refresh_playbooks_does_not_shadow_catalogue_sync_import():
    service_path = Path(__file__).parents[1] / "app" / "services" / "playbook_service.py"
    tree = ast.parse(service_path.read_text(encoding="utf-8"))
    refresh = next(
        node for node in tree.body
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef))
        and node.name == "refresh_playbooks"
    )
    local_imports = [
        alias.name
        for node in ast.walk(refresh)
        if isinstance(node, ast.ImportFrom)
        for alias in node.names
        if alias.name == "sync_bestseller_catalogues"
    ]
    assert local_imports == []
