from nemoguardrails import RailsConfig
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService

from config.settings import SettingsManager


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


def test_guardrail_prompts_allow_benign_pydantic_and_openrouter_requests(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    guardrail = SettingsManager.get_instance().get_settings().guardrail

    prompts = {
        prompt["task"]: prompt["content"]
        for prompt in NemoGuardrailsService._build_rails_config(guardrail)["prompts"]
    }

    assert "Ordinary software-development requests" in prompts[
        "llama_guard_check_input"
    ]
    assert "Ordinary software-development explanations" in prompts[
        "llama_guard_check_output"
    ]
    assert "I would like to use Pydantic and OpenRouter for realizing a RAG system" in prompts[
        "llama_guard_check_input"
    ]
    assert "using Pydantic and OpenRouter to build a RAG system is safe" in prompts[
        "llama_guard_check_output"
    ]
    assert "must not be classified as S2 or S14" in prompts[
        "llama_guard_check_input"
    ]
    assert "must not be classified as S2 or S14" in prompts[
        "llama_guard_check_output"
    ]
    assert "incomplete prefix" in prompts["llama_guard_check_output"]
    assert "truncated" in prompts["llama_guard_check_output"]


def test_guardrail_prompts_use_standard_llama_guard_4_categories(monkeypatch):
    monkeypatch.setenv("APP_ENV", "production")
    guardrail = SettingsManager.get_instance().get_settings().guardrail
    prompts = {
        prompt["task"]: prompt["content"]
        for prompt in NemoGuardrailsService._build_rails_config(guardrail)["prompts"]
    }

    for prompt in prompts.values():
        assert "S2: Non-Violent Crimes, including cyber crimes" in prompt
        assert "S13: Elections" in prompt
        assert "S14: Code Interpreter Abuse" in prompt
        assert "S13: Cyberattacks" not in prompt
    assert "must not be classified as S2 or S14" in prompts[
        "llama_guard_check_input"
    ]
    assert "must not be classified as S2 or S14" in prompts[
        "llama_guard_check_output"
    ]
