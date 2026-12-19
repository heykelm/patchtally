"""Cas limites supplémentaires — scanner et MCP (indépendants, aucune modif de source)."""

import io
import json
import subprocess
from pathlib import Path

import pytest
from typer.testing import CliRunner

from patchtally.cli import app
from patchtally.gitstate import link_violations
from patchtally.mcp_server import handle_request
from patchtally.scanner import scan_repository

runner = CliRunner()


def _git(root: Path, *args: str) -> None:
    subprocess.check_call(["git", *args], cwd=root)


def _make_repo(path: Path) -> Path:
    path.mkdir(parents=True, exist_ok=True)
    _git(path, "init", "-q", "-b", "main")
    _git(path, "config", "user.email", "t@example.invalid")
    _git(path, "config", "user.name", "Test")
    (path / "README.md").write_text("root\n", encoding="utf-8")
    _git(path, "add", ".")
    _git(path, "commit", "-qm", "base")
    return path


def test_scan_broken_symlink_does_not_crash(tmp_path: Path) -> None:
    """Un symlink cassé ne doit pas faire planter le scan en lecture seule."""
    repo = _make_repo(tmp_path / "repo")
    broken = repo / "lien_casse"
    broken.symlink_to("../../nulle_part/cible")
    result = scan_repository(repo)
    assert result.tokens_used == 0
    assert result.branch == "main"


def test_link_violations_detects_broken_and_external_symlinks(tmp_path: Path) -> None:
    """link_violations signale les symlinks cassés et ceux pointant hors dépôt."""
    repo = _make_repo(tmp_path / "repo")
    broken = repo / "lien_casse"
    broken.symlink_to("../../nulle_part/cible")
    outside = tmp_path / "hors_depot.txt"
    outside.write_text("x\n", encoding="utf-8")
    external = repo / "lien_externe"
    external.symlink_to(outside)
    issues = link_violations(repo, ["lien_casse", "lien_externe"])
    assert any("symlink" in i.lower() for i in issues)


def test_scan_nested_repo_without_commit(tmp_path: Path) -> None:
    """Un sous-dépôt git initialisé mais sans commit ne fait pas planter le scan."""
    repo = _make_repo(tmp_path / "repo")
    sub = repo / "backend"
    sub.mkdir()
    _git(sub, "init", "-q", "-b", "main")
    # aucun commit dans le sous-depot
    result = scan_repository(repo)
    assert "backend" in result.nested_repos


def test_scan_filenames_with_spaces_and_unicode(tmp_path: Path) -> None:
    """Noms de fichiers avec espaces et Unicode sont gérés sans crash."""
    repo = _make_repo(tmp_path / "repo")
    (repo / "mon fichier avec espaces.py").write_text("x = 1\n", encoding="utf-8")
    (repo / "fichier_ héllo_émoji_テスト.md").write_text("unicode\n", encoding="utf-8")
    result = scan_repository(repo)
    assert any("mon fichier" in f for f in result.untracked_files)
    assert any("émoji" in f for f in result.untracked_files)


def test_mcp_invalid_jsonrpc_payloads_and_missing_id() -> None:
    """Payload JSON-RPC invalide et id manquant sont gérés proprement."""
    # message non-dict
    assert handle_request("pas un objet json") == {
        "jsonrpc": "2.0",
        "id": None,
        "error": {"code": -32600, "message": "invalid request"},
    }
    # notification sans id -> aucune reponse
    assert handle_request({"jsonrpc": "2.0", "method": "ping"}) is None
    # methode manquante -> method not found
    resp = handle_request({"jsonrpc": "2.0", "id": 7})
    assert resp["error"]["code"] == -32601
    # jsonrpc absent mais id/method presents -> traite quand meme
    resp = handle_request({"id": 8, "method": "ping"})
    assert resp["result"] == {}


def test_mcp_scan_path_traversal_and_outside_repo(tmp_path: Path) -> None:
    """patchtally_scan resout les chemins avec .. et rejette les hors-depot."""
    repo = _make_repo(tmp_path / "repo")
    # .. qui revient dans le depot -> OK
    traversal = tmp_path / "repo" / ".." / "repo"
    resp = handle_request({
        "jsonrpc": "2.0",
        "id": 1,
        "method": "tools/call",
        "params": {"name": "patchtally_scan", "arguments": {"path": str(traversal)}},
    })
    assert resp["result"]["isError"] is False
    data = json.loads(resp["result"]["content"][0]["text"])
    assert data["scope_violation_count"] >= 0

    # repertoire existant mais non git -> erreur
    resp2 = handle_request({
        "jsonrpc": "2.0",
        "id": 2,
        "method": "tools/call",
        "params": {"name": "patchtally_scan", "arguments": {"path": str(tmp_path)}},
    })
    assert resp2["result"]["isError"] is True


def test_env_example_and_env_local_both_forbidden(tmp_path: Path) -> None:
    """.env.example et .env.local sont tous deux detects comme interdits."""
    repo = _make_repo(tmp_path / "repo")
    (repo / ".env.example").write_text("SECRET=template\n", encoding="utf-8")
    (repo / ".env.local").write_text("SECRET=real\n", encoding="utf-8")
    result = scan_repository(repo)
    assert any(".env.example" in v for v in result.scope_violations)
    assert any(".env.local" in v for v in result.scope_violations)
    assert any("Secret/environment" in r["title"] for r in result.recommendations)
