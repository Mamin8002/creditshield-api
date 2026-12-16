from __future__ import annotations

from portal.admin_bootstrap import _describe_database_target, _load_database_config


def test_admin_bootstrap_loads_deployment_database_url(tmp_path, monkeypatch):
    env_file = tmp_path / "creditshield.env"
    env_file.write_text(
        '# deployment settings\nCREDITSHIELD_ENVIRONMENT=staging\n'
        'CREDITSHIELD_DATABASE_URL="sqlite:////srv/creditshield/data/creditshield.db"\n',
        encoding="utf-8",
    )
    monkeypatch.delenv("CREDITSHIELD_DATABASE_URL", raising=False)

    source = _load_database_config(str(env_file))

    assert source == str(env_file)
    assert _describe_database_target() == "/srv/creditshield/data/creditshield.db"


def test_admin_bootstrap_prefers_explicit_database_environment(tmp_path, monkeypatch):
    env_file = tmp_path / "creditshield.env"
    env_file.write_text("CREDITSHIELD_DATABASE_URL=sqlite:////wrong/database.db\n", encoding="utf-8")
    monkeypatch.setenv("CREDITSHIELD_DATABASE_URL", "sqlite:////right/database.db")

    source = _load_database_config(str(env_file))

    assert source == "process environment"
    assert _describe_database_target() == "/right/database.db"
