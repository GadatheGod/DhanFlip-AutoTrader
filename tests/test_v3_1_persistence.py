"""Regression: tunnel paths survive reopening Configure Tunnel and app restarts."""
from pathlib import Path
import json
import pytest
from dhanflip import tunnel


def test_auto_detect_local_existing_profile(monkeypatch,tmp_path):
    home=tmp_path/'home'
    root=tmp_path/'app'
    profile=root/'config/tunnel.local.yaml'
    profile.parent.mkdir(parents=True)
    profile.write_text('config_version: 1\n')
    binary=home/'Desktop/tunnel-client-runtime-cloudflared-v0.0.18-linux-amd64/tunnel-client-runtime-cloudflared'
    binary.parent.mkdir(parents=True)
    binary.write_text('mock')
    monkeypatch.setattr(Path,'home',lambda:home)
    monkeypatch.setattr(tunnel,'ROOT',root)
    monkeypatch.setattr(tunnel,'CONFIG_FILE',root/'config/tunnel.local.json')
    s=tunnel.load_tunnel_settings()
    assert s['executable']==str(binary.resolve())
    assert s['config']==str(profile.resolve())
    # Nothing is written until Save is pressed.
    assert not tunnel.CONFIG_FILE.exists()
    tunnel.save_tunnel_settings(s['executable'],s['config'])
    reloaded=tunnel.load_tunnel_settings()
    assert reloaded['executable']==s['executable']
    assert reloaded['config']==s['config']
    assert json.loads(tunnel.CONFIG_FILE.read_text())['config']==s['config']


def test_preserve_key_when_only_paths_updated(monkeypatch,tmp_path):
    key=tmp_path/'.env.tunnel'
    monkeypatch.setattr(tunnel,'KEY_FILE',key)
    tunnel.save_tunnel_key('test-secret-value')
    assert key.read_text()=='CONTROL_PLANE_API_KEY=test-secret-value\n'
    # No change to key when saving path preferences.
    exe=tmp_path/'app';exe.write_text('bin')
    profile=tmp_path/'profile.yaml';profile.write_text('test: true\n')
    monkeypatch.setattr(tunnel,'CONFIG_FILE',tmp_path/'prefs.json')
    tunnel.save_tunnel_settings(str(exe),str(profile))
    assert key.read_text()=='CONTROL_PLANE_API_KEY=test-secret-value\n'


def test_key_can_be_read_from_legacy_env_without_returning_value(monkeypatch,tmp_path):
    monkeypatch.setattr(tunnel,'ROOT',tmp_path)
    monkeypatch.setattr(tunnel,'KEY_FILE',tmp_path/'.env.tunnel')
    assert not tunnel.tunnel_key_configured()
    (tmp_path/'.env').write_text('DHAN_CLIENT_ID=test\nCONTROL_PLANE_API_KEY=local-test-secret\n')
    assert tunnel.tunnel_key_configured()
