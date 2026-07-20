import os
import yaml
from pathlib import Path


CONFIG_PATH = Path(__file__).parent / "config.yaml"


class Config:
    def __init__(self):
        self._data = {}
        self.reload()

    def reload(self):
        path = CONFIG_PATH
        if not path.exists():
            path = Path("~/.opencode-wechat/config.yaml").expanduser()
        if not path.exists():
            raise FileNotFoundError(f"Config file not found: {CONFIG_PATH}")
        with open(path) as f:
            self._data = yaml.safe_load(f) or {}

    @property
    def opencode_base_url(self) -> str:
        return self._data.get("opencode", {}).get("base_url", "http://localhost:4096")

    @property
    def opencode_project_dir(self) -> str:
        return os.path.expanduser(self._data.get("opencode", {}).get("project_dir", "."))

    @property
    def opencode_password(self) -> str:
        return self._data.get("opencode", {}).get("password", os.environ.get("OPENCODE_SERVER_PASSWORD", ""))

    @property
    def opencode_model(self) -> str:
        return self._data.get("opencode", {}).get("model", "")

    @property
    def wechat_account_id(self) -> str:
        return self._data.get("wechat", {}).get("account_id", "")

    @wechat_account_id.setter
    def wechat_account_id(self, value: str):
        self._data.setdefault("wechat", {})["account_id"] = value
        self._save()

    @property
    def wechat_token(self) -> str:
        return self._data.get("wechat", {}).get("token", "")

    @wechat_token.setter
    def wechat_token(self, value: str):
        self._data.setdefault("wechat", {})["token"] = value
        self._save()

    @property
    def wechat_base_url(self) -> str:
        return self._data.get("wechat", {}).get("base_url", "https://ilinkai.weixin.qq.com")

    @property
    def wechat_dm_policy(self) -> str:
        return self._data.get("wechat", {}).get("dm_policy", "allowlist")

    @property
    def wechat_allowed_users(self) -> list:
        return self._data.get("wechat", {}).get("allowed_users", [])

    @property
    def wechat_send_chunk_delay(self) -> float:
        return self._data.get("wechat", {}).get("send_chunk_delay", 1.5)

    @property
    def wechat_send_chunk_retries(self) -> int:
        return self._data.get("wechat", {}).get("send_chunk_retries", 4)

    @property
    def wechat_poll_timeout(self) -> int:
        return self._data.get("wechat", {}).get("poll_timeout", 35)

    @property
    def data_dir(self) -> str:
        return os.path.expanduser(self._data.get("gateway", {}).get("data_dir", "~/.opencode-wechat"))

    @property
    def log_level(self) -> str:
        return self._data.get("gateway", {}).get("log_level", "INFO")

    @property
    def welcome_message(self) -> str:
        return self._data.get("gateway", {}).get("welcome_message", "")

    def _save(self):
        path = CONFIG_PATH
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as f:
            yaml.dump(self._data, f, default_flow_style=False, allow_unicode=True)


config = Config()
