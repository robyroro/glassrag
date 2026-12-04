from __future__ import annotations

import logging
from pathlib import Path

import pytest

from rag_engine.api.security import (
    AuthenticationError,
    Authenticator,
    RateLimiter,
    check_bind_safety,
    hash_key,
)
from rag_engine.config import ApiSettings, ChunkingSettings, load_settings
from rag_engine.core.errors import AccessDeniedError, ConfigurationError
from rag_engine.observability.logging import RedactingFilter, redact


class TestConfig:
    def test_toml_env_and_relative_data_dir(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        config = tmp_path / "conf" / "rag-engine.toml"
        config.parent.mkdir()
        config.write_text(
            'data_dir = "store"\n[retrieval]\ntop_k = 7\nmode = "sparse"\n', encoding="utf-8"
        )
        monkeypatch.setenv("RAG_ENGINE_RETRIEVAL__TOP_K", "9")
        settings = load_settings(config)
        assert settings.retrieval.top_k == 9  # environment wins over the file
        assert settings.retrieval.mode.value == "sparse"
        assert settings.data_dir == config.parent.resolve() / "store"

    def test_invalid_values_raise_configuration_error(self, tmp_path: Path) -> None:
        config = tmp_path / "rag-engine.toml"
        config.write_text("[retrieval]\ntop_k = 0\n", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            load_settings(config)

    def test_unknown_keys_are_rejected(self, tmp_path: Path) -> None:
        config = tmp_path / "rag-engine.toml"
        config.write_text("[retrieval]\ntopk = 3\n", encoding="utf-8")
        with pytest.raises(ConfigurationError):
            load_settings(config)

    def test_missing_explicit_file(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError):
            load_settings(tmp_path / "nope.toml")

    def test_overlap_must_be_smaller(self) -> None:
        with pytest.raises(ValueError, match="overlap"):
            ChunkingSettings(max_tokens=32, overlap_tokens=32)

    def test_generation_requires_model(self, tmp_path: Path) -> None:
        with pytest.raises(ConfigurationError):
            load_settings(None, data_dir=tmp_path, generation={"provider": "ollama"})


class TestAuth:
    def settings(self) -> ApiSettings:
        return ApiSettings(
            api_keys=[
                {"name": "ops", "sha256": hash_key("ops-key"), "collections": ["handbook"]},  # type: ignore[list-item]
                {"name": "admin", "sha256": hash_key("admin-key")},  # type: ignore[list-item]
            ]
        )

    def test_disabled_auth_is_anonymous(self) -> None:
        principal = Authenticator(ApiSettings()).authenticate(None, None)
        assert principal.can_access("anything")

    def test_bearer_and_header_keys(self) -> None:
        auth = Authenticator(self.settings())
        assert auth.authenticate("Bearer ops-key", None).name == "ops"
        assert auth.authenticate(None, "admin-key").name == "admin"

    @pytest.mark.parametrize(
        ("authorization", "key"), [(None, None), ("Bearer wrong", None), ("Basic ops-key", None)]
    )
    def test_rejections(self, authorization: str | None, key: str | None) -> None:
        with pytest.raises(AuthenticationError):
            Authenticator(self.settings()).authenticate(authorization, key)

    def test_collection_scope(self) -> None:
        ops = Authenticator(self.settings()).authenticate("Bearer ops-key", None)
        ops.require("handbook")
        with pytest.raises(AccessDeniedError):
            ops.require("finance")

    def test_bind_safety(self) -> None:
        check_bind_safety(ApiSettings(host="127.0.0.1"))
        with pytest.raises(ConfigurationError):
            check_bind_safety(ApiSettings(host="0.0.0.0"))
        check_bind_safety(ApiSettings(host="0.0.0.0", allow_unauthenticated_remote=True))
        check_bind_safety(self.settings().model_copy(update={"host": "0.0.0.0"}))

    def test_rate_limiter(self) -> None:
        limiter = RateLimiter(per_minute=2)
        assert limiter.allow("a") and limiter.allow("a") and not limiter.allow("a")
        assert limiter.allow("b")
        assert RateLimiter(0).allow("x")


class TestRedaction:
    @pytest.mark.parametrize(
        "text",
        [
            "Authorization: Bearer abc.def.ghi",
            "x-api-key=sk-ant-abcdefghijklmnop",
            "using key sk-abcdefghijklmnopqrstuvwxyz",
            "api_key: hunter2-very-secret",
        ],
    )
    def test_secrets_are_redacted(self, text: str) -> None:
        cleaned = redact(text)
        assert "[REDACTED]" in cleaned
        for secret in ("abc.def.ghi", "abcdefghijklmnop", "hunter2"):
            assert secret not in cleaned

    def test_filter_rewrites_records(self) -> None:
        record = logging.LogRecord(
            "rag_engine",
            logging.INFO,
            __file__,
            1,
            "header %s",
            ("Authorization: Bearer tok123",),
            None,
        )
        RedactingFilter().filter(record)
        assert "tok123" not in record.getMessage()


class TestAccessGroups:
    def key(self, **extra: object) -> dict[str, object]:
        return {"name": "k", "sha256": hash_key("secret"), **extra}

    def test_key_groups_are_validated_and_sorted(self) -> None:
        api = ApiSettings.model_validate({"api_keys": [self.key(groups=["b", "a", "a"])]})
        assert api.api_keys[0].groups == ["a", "b"]
        assert ApiSettings.model_validate({"api_keys": [self.key()]}).api_keys[0].groups is None
        for bad in ([], ["no spaces"], "legal"):
            with pytest.raises(ValueError, match="group"):
                ApiSettings.model_validate({"api_keys": [self.key(groups=bad)]})

    def test_principal_carries_groups(self) -> None:
        settings = ApiSettings.model_validate(
            {
                "api_keys": [
                    self.key(groups=["legal"]),
                    {"name": "admin", "sha256": hash_key("admin")},
                ]
            }
        )
        auth = Authenticator(settings)
        restricted = auth.authenticate(None, "secret")
        assert restricted.groups == frozenset({"legal"})
        restricted.require("docs")
        with pytest.raises(AccessDeniedError, match="access groups"):
            restricted.require("docs", whole_collection=True)
        admin = auth.authenticate(None, "admin")
        assert admin.groups is None
        admin.require("docs", whole_collection=True)
