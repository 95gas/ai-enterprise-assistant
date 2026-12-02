from src.shared.logging import logger as logger_module
from src.shared.logging.logger import DebugLogger


class IdentityRedactor:
    def redact(self, text):
        """Return the input text unchanged for this test."""
        return text


def create_logger(tmp_path, monkeypatch, user=None):
    """Create a logger configured for the test."""
    monkeypatch.setattr(logger_module, "LOG_FILE_PATH", tmp_path)
    monkeypatch.setattr(logger_module, "get_default_redactor", IdentityRedactor)
    return DebugLogger(user=user, class_name="app", main_feature="SYSTEM")


def test_log_uses_system_context_and_concise_format(tmp_path, monkeypatch, capsys):
    """Test that log uses system context and concise format."""
    logger = create_logger(tmp_path, monkeypatch)
    try:
        logger.info("Service ready.")
    finally:
        logger.log_file.close()

    output = capsys.readouterr().out
    assert "INFO [user=system, component=app, feature=SYSTEM]: Service ready." in output
    assert "undefined" not in output


def test_error_only_includes_traceback_when_exception_is_active(
    tmp_path, monkeypatch, capsys
):
    """Test that error only includes traceback when exception is active."""
    logger = create_logger(tmp_path, monkeypatch)
    try:
        logger.error("Failure without exception")
        try:
            raise ValueError("expected failure")
        except ValueError:
            logger.error("Failure while handling exception")
    finally:
        logger.log_file.close()

    output = capsys.readouterr().out
    assert "Failure without exception:" not in output
    assert "NoneType: None" not in output
    assert "ValueError: expected failure" in output
