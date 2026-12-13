"""Backend-owned registry for OpenAI-compatible LLM providers and models."""

import json
import os
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parent
DEFAULT_CONFIG_PATH = PROJECT_ROOT / "llm_providers.json"
DEFAULT_SECRETS_PATH = PROJECT_ROOT / "llm_secrets.json"


def _config_path() -> Path:
    return Path(os.environ.get("LIVETALKING_LLM_CONFIG", DEFAULT_CONFIG_PATH))


def _secrets_path() -> Path:
    return Path(os.environ.get("LIVETALKING_LLM_SECRETS", DEFAULT_SECRETS_PATH))


def load_config() -> dict:
    with _config_path().open("r", encoding="utf-8") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict) or not isinstance(payload.get("providers"), list):
        raise ValueError("LLM config must contain a providers list")
    return payload


def load_secrets() -> dict:
    path = _secrets_path()
    if not path.is_file():
        return {}
    with path.open("r", encoding="utf-8") as stream:
        payload = json.load(stream)
    if not isinstance(payload, dict):
        raise ValueError("LLM secrets must be a JSON object")
    return payload


def _find(config: dict, provider_id: str, model_id: str) -> tuple[dict, dict]:
    for provider in config["providers"]:
        if provider.get("id") != provider_id:
            continue
        for model in provider.get("models", []):
            if model.get("id") == model_id:
                return provider, model
        break
    raise ValueError(f"unsupported LLM provider/model: {provider_id}/{model_id}")


def default_selection(config: dict | None = None) -> tuple[str, str]:
    config = config or load_config()
    default = config.get("default", {})
    provider_id = str(default.get("provider", "")).strip()
    model_id = str(default.get("model", "")).strip()
    if provider_id and model_id:
        _find(config, provider_id, model_id)
        return provider_id, model_id
    for provider in config["providers"]:
        models = provider.get("models", [])
        if provider.get("id") and models:
            return str(provider["id"]), str(models[0]["id"])
    raise ValueError("LLM config does not contain any usable model")


def resolve(provider_id: str | None, model_id: str | None) -> tuple[dict, dict]:
    config = load_config()
    default_provider, default_model = default_selection(config)
    provider_id = str(provider_id or default_provider).strip()
    model_id = str(model_id or default_model).strip()
    return _find(config, provider_id, model_id)


def api_key(provider_id: str) -> str:
    """Read a provider key from the private secrets file only."""
    provider_secrets = load_secrets().get("providers", {}).get(provider_id, {})
    if not isinstance(provider_secrets, dict):
        return ""
    return str(provider_secrets.get("api_key", "")).strip()


def public_options() -> dict:
    config = load_config()
    provider_id, model_id = default_selection(config)
    providers = []
    for provider in config["providers"]:
        models = [
            {
                "id": str(model["id"]),
                "name": str(model.get("name", model["id"])),
            }
            for model in provider.get("models", [])
            if model.get("id")
        ]
        if provider.get("id") and models:
            providers.append(
                {
                    "id": str(provider["id"]),
                    "name": str(provider.get("name", provider["id"])),
                    "models": models,
                }
            )
    return {
        "default_provider": provider_id,
        "default_model": model_id,
        "config_path": str(_config_path()),
        "providers": providers,
    }
