import pytest

from userbot.config import Config, ConfigError


@pytest.fixture(autouse=True)
def environment(monkeypatch):
    monkeypatch.setenv("TELEGRAM_API_ID", "12345")
    monkeypatch.setenv("TELEGRAM_API_HASH", "a" * 32)
    monkeypatch.setenv("TIMEZONE", "Asia/Bangkok")


def test_config(tmp_path):
    config = Config.load(str(tmp_path / "absent"))
    assert config.api_id == 12345
    assert config.timezone.key == "Asia/Bangkok"
    assert "a" * 32 not in repr(config)


@pytest.mark.parametrize("name,value", [("TELEGRAM_API_ID", ""), ("TELEGRAM_API_ID", "-1"),
    ("TELEGRAM_API_ID", "abc"), ("TELEGRAM_API_HASH", "bad"), ("TELEGRAM_API_HASH", "z" * 32),
    ("TIMEZONE", "Invalid/Zone")])
def test_invalid_config(monkeypatch, tmp_path, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigError):
        Config.load(str(tmp_path / "absent"))


def test_environment_overrides_dotenv(tmp_path):
    path = tmp_path / ".env"
    path.write_text("TELEGRAM_API_ID=999\n", encoding="utf-8")
    assert Config.load(str(path)).api_id == 12345
