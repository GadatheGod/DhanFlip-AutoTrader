import json, pytest
from dhanflip import tunnel


def test_defaults_no_credentials(monkeypatch, tmp_path):
    monkeypatch.setattr(tunnel, "CONFIG_FILE", tmp_path / "tunnel.local.json")
    d = tunnel.load_tunnel_settings()
    # No credentials are ever stored and the tunnel stays disabled by default.
    # 'executable' is environment-dependent: it is auto-detected from a local
    # tunnel-client installation when present, so only its type is asserted.
    assert "api_key" not in d and "CONTROL_PLANE_API_KEY" not in d
    assert d["enabled"] is False
    assert isinstance(d["executable"], str)
    assert d["admin_url"] == "http://127.0.0.1:8082"


def test_config_requires_local_health(monkeypatch, tmp_path):
    monkeypatch.setattr(tunnel, "CONFIG_FILE", tmp_path / "tunnel.local.json")
    with pytest.raises(ValueError):
        tunnel.save_tunnel_settings("abc", "x", "http://test.com:8081")
    executable = tmp_path / "tunnel-client"
    executable.write_text("mock binary")
    profile = tmp_path / "tunnel.local.yaml"
    profile.write_text(
        "mcp:\n  server_urls:\n    - channel: main\n      url: http://127.0.0.1:8766/mcp\n"
    )
    d = tunnel.save_tunnel_settings(str(executable), str(profile))
    assert "CONTROL_PLANE_API_KEY" not in (tmp_path / "tunnel.local.json").read_text()
    assert d["enabled"]
    reloaded = tunnel.load_tunnel_settings()
    assert reloaded["executable"] == str(executable.resolve())
    assert reloaded["config"] == str(profile.resolve())
    assert reloaded["admin_url"] == "http://127.0.0.1:8082"
    with pytest.raises(ValueError, match="existing tunnel YAML"):
        tunnel.save_tunnel_settings(str(executable), str(tmp_path / "missing.yaml"))


def test_secret_local_only(monkeypatch, tmp_path):
    monkeypatch.setattr(tunnel, "KEY_FILE", tmp_path / ".env.tunnel")
    tunnel.save_tunnel_key("testing123")
    assert "CONTROL_PLANE_API_KEY=testing123" in (tmp_path / ".env.tunnel").read_text()
    with pytest.raises(ValueError):
        tunnel.save_tunnel_key("bad\nINJECT")


def test_health_rejects_other_hosts():
    with pytest.raises(ValueError):
        tunnel.local_http_status("https://example.com")


def test_tunnel_no_process_default(monkeypatch, tmp_path):
    monkeypatch.setattr(tunnel, "CONFIG_FILE", tmp_path / "local.json")
    ctrl = tunnel.TunnelController()
    with pytest.raises(FileNotFoundError):
        ctrl.start()
