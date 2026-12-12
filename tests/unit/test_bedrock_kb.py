"""Tests unitarios del adaptador Bedrock Knowledge Bases."""

import time
from pathlib import Path

from app.core.config import Settings
from app.providers.bedrock_kb import BedrockKnowledgeBaseSearch


def _settings(**overrides) -> Settings:
    env_file = Path(f"/tmp/.kb-{time.time():.6f}.env")
    env_file.touch()
    try:
        return Settings(_env_file=env_file, **overrides)
    finally:
        env_file.unlink(missing_ok=True)


class FakeKBClient:
    def __init__(self, response=None, error=None):
        self.response = response or {"retrievalResults": []}
        self.error = error
        self.calls = []

    def retrieve(self, **kwargs):
        self.calls.append(kwargs)
        if self.error:
            raise self.error
        return self.response


def _result(**overrides):
    value = {
        "content": {"text": "Información clínica relevante."},
        "location": {"type": "WEB", "webLocation": {"url": "https://www.who.int/es/news-room/fact-sheets/detail/ibuprofen"}},
        "metadata": {"title": "OMS Ibuprofeno"},
        "score": 0.9,
    }
    value.update(overrides)
    return value


class TestBedrockKnowledgeBaseSearch:
    def test_is_available_when_kb_id_configured(self):
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890")
        )

        assert provider.is_available() is True

    def test_unavailable_without_kb_id(self):
        provider = BedrockKnowledgeBaseSearch(_settings(BEDROCK_KB_ID=""))

        assert provider.search_as_context("ibuprofeno") == ""

    def test_search_calls_retrieve_with_limit(self):
        client = FakeKBClient({"retrievalResults": [_result()]})
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890", WEB_SEARCH_MAX_RESULTS=3),
            client=client,
        )

        results = provider.search("ibuprofeno")

        assert len(results) == 1
        assert client.calls[0]["knowledgeBaseId"] == "kb-1234567890"
        assert client.calls[0]["retrievalQuery"] == {"text": "ibuprofeno"}
        assert client.calls[0]["retrievalConfiguration"]["vectorSearchConfiguration"][
            "numberOfResults"
        ] == 3

    def test_formats_context_with_exact_url(self):
        client = FakeKBClient({"retrievalResults": [_result()]})
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890"), client=client
        )

        context = provider.search_as_context("ibuprofeno")

        assert "[Fuente KB 1] OMS Ibuprofeno" in context
        assert "URL: https://www.who.int/es/news-room/fact-sheets/detail/ibuprofen" in context
        assert "Información clínica relevante." in context

    def test_filters_untrusted_web_sources(self):
        client = FakeKBClient(
            {
                "retrievalResults": [
                    _result(
                        location={"type": "WEB", "webLocation": {"url": "https://blog.ejemplo.com/ibuprofeno"}},
                        metadata={"title": "Blog"},
                    ),
                    _result(),
                ]
            }
        )
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890", WEB_SEARCH_MEDICAL_ONLY=True),
            client=client,
        )

        results = provider.search("ibuprofeno")

        assert [r["title"] for r in results] == ["OMS Ibuprofeno"]

    def test_keeps_s3_sources_when_medical_only(self):
        client = FakeKBClient(
            {
                "retrievalResults": [
                    _result(
                        location={"type": "S3", "s3Location": {"uri": "s3://pharma-docs/corpus/guia.txt"}},
                        metadata={"title": "Guía interna"},
                    )
                ]
            }
        )
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890", WEB_SEARCH_MEDICAL_ONLY=True),
            client=client,
        )

        results = provider.search("guia")

        assert results[0]["href"] == "s3://pharma-docs/corpus/guia.txt"

    def test_filters_low_score_results(self):
        client = FakeKBClient(
            {"retrievalResults": [_result(score=0.1), _result(score=0.9, metadata={"title": "Buena"})]}
        )
        provider = BedrockKnowledgeBaseSearch(
            _settings(
                BEDROCK_KB_ID="kb-1234567890",
                BEDROCK_KB_SCORE_THRESHOLD=0.5,
            ),
            client=client,
        )

        results = provider.search("ibuprofeno")

        assert [r["title"] for r in results] == ["Buena"]

    def test_deduplicates_sources(self):
        client = FakeKBClient({"retrievalResults": [_result(), _result()]})
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890"), client=client
        )

        results = provider.search("ibuprofeno")

        assert len(results) == 1

    def test_retrieve_error_degrades_gracefully(self):
        client = FakeKBClient(error=RuntimeError("KB no disponible"))
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890"), client=client
        )

        assert provider.search("ibuprofeno") == []
        assert provider.search_as_context("ibuprofeno") == ""

    def test_extracts_url_from_metadata_fallback(self):
        client = FakeKBClient(
            {
                "retrievalResults": [
                    _result(
                        location={"type": "CUSTOM"},
                        metadata={"source_url": "https://www.cdc.gov/ibuprofen"},
                    )
                ]
            }
        )
        provider = BedrockKnowledgeBaseSearch(
            _settings(BEDROCK_KB_ID="kb-1234567890", WEB_SEARCH_MEDICAL_ONLY=True),
            client=client,
        )

        results = provider.search("ibuprofeno")

        assert results[0]["href"] == "https://www.cdc.gov/ibuprofen"
