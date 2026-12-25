"""API-first mode: paste a key, get a working setup; API models lead, local
ones back them up; keys are never tried on the wrong company's server."""
from __future__ import annotations

import pytest

from app.core.config import settings
from app.services import hardware_service, providers, router
from app.services.router import ModelRouter, best_remote


@pytest.fixture
def clean(fake_ollama):
    keys = ("providers", "routing_policy", "routing_allowed_providers", "model_overrides")
    before = {k: settings.get(k) for k in keys}
    settings.update({"providers": [], "routing_policy": "", "routing_allowed_providers": [], "model_overrides": {}})
    yield
    settings.update(before)


@pytest.mark.parametrize("key,pid", [
    ("sk-ant-api03-abc", "anthropic"), ("sk-or-v1-abc", "openrouter"), ("sk-proj-abc", "openai"),
    ("gsk_abc", "groq"), ("AIzaSyabc", "gemini"), ("xai-abc", "xai"), ("sk-0123456789abcdef", None), ("whatever", None),
])
def test_key_shape_names_its_provider(key, pid):
    assert providers.detect_provider(key) == pid


def test_best_remote_tiers():
    settings.update({"routing_allowed_providers": ["a"]})
    names = ["a::nova-9-embed", "a::claude-opus-5-5", "a::claude-sonnet-4-5", "a::claude-sonnet-5-5", "a::claude-haiku-5-5",
             "a::claude-sonnet-6-preview"]
    assert best_remote("general", names) == "a::claude-sonnet-5-5"      # newest stable mid-priced
    assert best_remote("small_fast", names) == "a::claude-haiku-5-5"    # cheap
    assert best_remote("vision", ["a::plain-text-1"]) is None
    assert best_remote("general", ["a::whisper-1", "a::text-embedding-3"]) is None
    assert best_remote("general", ["llama3.2:3b"]) is None
    settings.update({"routing_allowed_providers": []})


def test_version_ignores_sizes():
    assert router._version("gpt-oss-120b") == 0 and router._version("qwen3-32b") == 3.0
    assert router._version("gpt-5.2-mini") == 5.2 and router._version("claude-sonnet-5-5") == 5.5


def test_api_leads_local_backs_up(clean):
    from app.services import model_health

    providers.save({"id": "acme", "base_url": "https://api.acme.test/v1", "api_key": "k"})
    settings.update({"routing_policy": "api_first", "routing_allowed_providers": ["acme"]})
    r, installed = ModelRouter(), ["llama3.2:3b", "nomic-embed-text", "acme::big-3", "acme::big-3-mini", "acme::text-embed-1"]
    assert r._match_capability("general", installed) == "acme::big-3"
    assert r._match_capability("embedding", installed) == "nomic-embed-text"
    for m in ("acme::big-3", "acme::big-3-mini"):
        model_health.note_error(m, "Acme returned 402")
    assert r._match_capability("general", installed) == "llama3.2:3b"
    model_health.clear()
    settings.update({"routing_policy": "local_only"})
    assert r._match_capability("general", installed) == "llama3.2:3b"


@pytest.mark.parametrize("ok", [True, False])
def test_connect_saves_only_when_the_check_passes(clean, client, monkeypatch, ok):
    from app.services import provider_check

    seen = []

    async def fake_check(entry, model=None, thorough=False):
        seen.append(entry["base_url"])
        return {"ok": ok, "steps": [{"id": "key", "label": "API key", "ok": ok, "detail": "", "fix": ""}],
                "models": [{"name": "claude-sonnet-5-5"}], "next": ""}

    async def fake_models(p, force=False):
        return ["claude-sonnet-5-5", "claude-haiku-5-5"]

    async def fake_all(self, force=False):
        return ["llama3.2:3b", "anthropic::claude-sonnet-5-5", "anthropic::claude-haiku-5-5"]

    monkeypatch.setattr(provider_check, "check", fake_check)
    monkeypatch.setattr(providers, "models_of", fake_models)
    monkeypatch.setattr(router.ModelRegistry, "all_models", fake_all)
    r = client.post("/api/providers/connect", json={"api_key": "sk-ant-api03-secret", "use_first": True})
    assert r.status_code == 200 and "sk-ant-api03-secret" not in r.text
    assert seen == ["https://api.anthropic.com"]
    assert bool(providers.get("anthropic")) is ok
    if ok:
        assert settings.get("routing_policy") == "api_first" and settings.get("routing_allowed_providers") == ["anthropic"]
        assert r.json()["picks"]["general"] == "anthropic::claude-sonnet-5-5"
    else:
        assert settings.get("routing_policy") == ""


def test_ambiguous_key_is_never_sent_anywhere(clean, client, monkeypatch):
    from app.services import provider_check

    async def boom(*a, **k):
        raise AssertionError("must not contact a provider")

    monkeypatch.setattr(provider_check, "check", boom)
    r = client.post("/api/providers/connect", json={"api_key": "sk-0123456789abcdef"}).json()
    assert r["need_provider"] and {"openai", "deepseek"} <= {c["id"] for c in r["choices"]}


async def test_fallback_leaves_the_failing_provider(clean, monkeypatch):
    from app.api import chat

    async def same_company(request, current, cfg):
        return "acme::other"

    monkeypatch.setattr(chat, "_resolve_fallback", same_company)
    providers.save({"id": "acme", "base_url": "https://api.acme.test/v1", "api_key": "k", "models": ["other", "big"]})
    settings.update({"routing_policy": "api_first", "routing_allowed_providers": ["acme"]})
    pick = await chat._pick_fallback(None, "acme::big")
    assert pick and "::" not in pick


def test_what_fits_is_honest_about_big_models():
    def by(d):
        return {m["label"]: m for m in d["models"]}

    laptop = by(hardware_service.what_fits(16, 4))
    assert laptop["3B"]["verdict"] == "good"
    assert laptop["32B"]["verdict"] == "no" and laptop["70B"]["verdict"] == "no"
    big_ram = by(hardware_service.what_fits(64, 0))
    assert big_ram["70B"]["verdict"] == "crawl"  # loads, but painfully slow
    assert big_ram["30B mixture-of-experts"]["tokens_per_second"] > 5 * big_ram["32B"]["tokens_per_second"]
