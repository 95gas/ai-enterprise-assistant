import app as app_module


def test_unknown_route_returns_json_not_missing_template(monkeypatch):
    """Test that unknown route returns json not missing template."""
    monkeypatch.setattr(app_module, "configure_telemetry", lambda app: None)
    monkeypatch.setattr(app_module, "temporal_enabled", lambda: False)
    app = app_module.create_app(
        main_agent_instance=object(),
        nemo_guardrails=object(),
    )
    app.testing = True

    response = app.test_client().get("/route-that-does-not-exist")

    assert response.status_code == 404
    assert response.is_json
    assert response.get_json()["name"] == "Not Found"


def test_gateway_uses_configured_flask_session_key(monkeypatch):
    """Gateway replicas use the same configured session-signing key."""
    monkeypatch.setenv("FLASK_SECRET_KEY", "shared-test-secret")
    monkeypatch.setattr(app_module, "configure_telemetry", lambda app: None)
    monkeypatch.setattr(app_module, "temporal_enabled", lambda: False)

    app = app_module.create_app(
        main_agent_instance=object(),
        nemo_guardrails=object(),
    )

    assert app.secret_key == "shared-test-secret"
