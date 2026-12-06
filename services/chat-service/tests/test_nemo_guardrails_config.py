from config.settings import SettingsManager
from nemoguardrails import RailsConfig
from src.shared.privacy.nemo_guardrails import NemoGuardrailsService


def test_nemo_config_includes_configured_input_and_output_flows():
    guardrail = SettingsManager.get_instance().get_settings().guardrail

    config = NemoGuardrailsService._build_rails_config(guardrail)
    parsed = RailsConfig.from_content(config=config)

    assert parsed.rails.input.flows == [
        "jailbreak detection heuristics",
        "llama guard check input",
    ]
    assert parsed.rails.output.flows == ["llama guard check output"]
