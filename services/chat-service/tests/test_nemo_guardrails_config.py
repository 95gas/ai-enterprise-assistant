from config.settings import SettingsManager
from nemoguardrails import RailsConfig
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService


def test_nemo_config_keeps_heuristic_outside_development(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    guardrail = SettingsManager.get_instance().get_settings().guardrail
    monkeypatch.setenv("APP_ENV", "production")
    monkeypatch.setenv(guardrail.llm.api_key_env_var, "test-api-key")

    config = NemoGuardrailsService._build_rails_config(guardrail)
    parsed = RailsConfig.from_content(config=config)

    assert parsed.rails.input.flows == [
        "jailbreak detection heuristics",
        "llama guard check input",
    ]
    assert parsed.rails.output.flows == ["llama guard check output"]


def test_nemo_development_config_skips_only_local_heuristic(monkeypatch):
    monkeypatch.setenv("APP_ENV", "development")
    guardrail = SettingsManager.get_instance().get_settings().guardrail
    monkeypatch.setenv(guardrail.llm.api_key_env_var, "test-api-key")

    config = NemoGuardrailsService._build_rails_config(guardrail)
    parsed = RailsConfig.from_content(config=config)

    assert parsed.rails.input.flows == ["llama guard check input"]
    assert parsed.rails.output.flows == ["llama guard check output"]
