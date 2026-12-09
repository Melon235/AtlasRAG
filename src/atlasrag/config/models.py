"""Frozen, explicit runtime configuration contracts."""

from typing import Annotated, Self
from urllib.parse import urlsplit

from pydantic import (
    AnyHttpUrl,
    Field,
    SecretStr,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    field_validator,
    model_validator,
)

from atlasrag._canonical import validate_unicode_scalar_text
from atlasrag.domain.base import FrozenModel, StrictReal

_HTTP_URL_ADAPTER: TypeAdapter[AnyHttpUrl] = TypeAdapter(AnyHttpUrl)
PositiveStrictInt = Annotated[StrictInt, Field(gt=0)]
Port = Annotated[StrictInt, Field(ge=1, le=65535)]
PositiveReal = Annotated[StrictReal, Field(gt=0)]
NonNegativeReal = Annotated[StrictReal, Field(ge=0)]
SampleRate = Annotated[StrictReal, Field(ge=0, le=1)]


def _validate_nonblank(value: str) -> str:
    if not value.strip():
        raise ValueError("must not be blank")
    return validate_unicode_scalar_text(value)


def _validate_secret_text(value: object) -> object:
    if isinstance(value, SecretStr):
        raw_value = value.get_secret_value()
    elif isinstance(value, str):
        raw_value = value
    else:
        raise ValueError("secret must be a string")
    if not isinstance(raw_value, str):
        raise ValueError("secret must contain a string")
    _validate_nonblank(raw_value)
    return value


def _validate_http_url_without_userinfo(value: str) -> str:
    _validate_nonblank(value)
    _HTTP_URL_ADAPTER.validate_python(value, strict=True)
    if "@" in urlsplit(value).netloc:
        raise ValueError("URL userinfo is not permitted")
    return value


class InfrastructureConfig(FrozenModel):
    """Deployment coordinates excluded from answer-semantics fingerprints."""

    knowledge_directory: StrictStr
    postgres_host: StrictStr
    postgres_port: Port
    postgres_database: StrictStr
    postgres_user: StrictStr
    postgres_password: SecretStr
    redis_host: StrictStr
    redis_port: Port
    milvus_host: StrictStr
    milvus_port: Port
    searxng_url: StrictStr

    _nonblank_values = field_validator(
        "knowledge_directory",
        "postgres_host",
        "postgres_database",
        "postgres_user",
        "redis_host",
        "milvus_host",
    )(_validate_nonblank)
    _valid_postgres_password = field_validator("postgres_password", mode="before")(
        _validate_secret_text
    )
    _valid_searxng_url = field_validator("searxng_url")(
        _validate_http_url_without_userinfo
    )


class ModelConfig(FrozenModel):
    """Required model identities and immutable revisions."""

    embedding_model_id: StrictStr
    embedding_model_revision: StrictStr
    embedding_tokenizer_id: StrictStr
    embedding_tokenizer_revision: StrictStr
    reranker_model_id: StrictStr
    reranker_model_revision: StrictStr
    query_model_id: StrictStr
    query_model_revision: StrictStr
    generation_model_id: StrictStr
    generation_model_revision: StrictStr
    deepseek_api_key: SecretStr
    model_device: StrictStr

    _nonblank_values = field_validator(
        "embedding_model_id",
        "embedding_model_revision",
        "embedding_tokenizer_id",
        "embedding_tokenizer_revision",
        "reranker_model_id",
        "reranker_model_revision",
        "query_model_id",
        "query_model_revision",
        "generation_model_id",
        "generation_model_revision",
        "model_device",
    )(_validate_nonblank)
    _valid_deepseek_api_key = field_validator("deepseek_api_key", mode="before")(
        _validate_secret_text
    )


class PartIConfig(FrozenModel):
    """Knowledge-build semantics that determine index compatibility."""

    loader_behavior_version: StrictStr
    parser_behavior_version: StrictStr
    chunker_behavior_version: StrictStr
    representation_version: StrictStr
    embedding_dimension: PositiveStrictInt
    bm25_analyzer: StrictStr
    milvus_schema_version: StrictStr
    milvus_index_version: StrictStr
    strata_parser_version: StrictStr | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    strata_chunker_version: StrictStr | None = Field(
        default=None, exclude_if=lambda value: value is None
    )
    strata_projection_format_version: StrictStr | None = Field(
        default=None, exclude_if=lambda value: value is None
    )

    _nonblank_values = field_validator(
        "loader_behavior_version",
        "parser_behavior_version",
        "chunker_behavior_version",
        "representation_version",
        "bm25_analyzer",
        "milvus_schema_version",
        "milvus_index_version",
    )(_validate_nonblank)

    @model_validator(mode="after")
    def _validate_strata_versions(self) -> Self:
        versions = (
            self.strata_parser_version,
            self.strata_chunker_version,
            self.strata_projection_format_version,
        )
        if any(version is not None for version in versions):
            if any(version is None or not version.strip() for version in versions):
                raise ValueError("Strata requires all three behavior versions")
        return self


class RetrievalConfig(FrozenModel):
    """Answer-affecting retrieval and evidence-selection semantics."""

    query_construction_version: StrictStr
    retrieval_semantics_version: StrictStr
    sufficiency_strategy: StrictStr
    sufficiency_version: StrictStr
    reranker_strategy: StrictStr

    _nonblank_values = field_validator("*")(_validate_nonblank)


class AnswerConfig(FrozenModel):
    """Answer generation, evidence representation, and output semantics."""

    generation_prompt_version: StrictStr
    web_evidence_strategy: StrictStr
    compression_strategy: StrictStr
    citation_policy_version: StrictStr
    output_policy_version: StrictStr

    _nonblank_values = field_validator("*")(_validate_nonblank)


class CacheConfig(FrozenModel):
    """Operational cache controls excluded from both fingerprints."""

    query_cache_enabled: StrictBool
    parent_cache_enabled: StrictBool
    query_ttl_seconds: PositiveStrictInt
    parent_ttl_seconds: PositiveStrictInt


class MaintenanceConfig(FrozenModel):
    """Operational maintenance and shutdown limits."""

    max_document_concurrency: PositiveStrictInt
    drain_timeout_seconds: PositiveReal
    shutdown_timeout_seconds: PositiveReal


class ObservabilityConfig(FrozenModel):
    """Operational tracing and logging controls."""

    trace_sample_rate: SampleRate
    log_level: StrictStr
    log_directory: StrictStr
    log_queries: StrictBool

    _nonblank_values = field_validator("log_level", "log_directory")(_validate_nonblank)


class RuntimeOperationalConfig(FrozenModel):
    """Operational runtime settings excluded from semantic fingerprints."""

    startup_attempts: PositiveStrictInt = 3
    startup_retry_delay_seconds: PositiveReal = 1.0
    health_probe_timeout_seconds: PositiveReal = 3.0
    health_refresh_interval_seconds: PositiveReal = 10.0
    gpu_concurrency: PositiveStrictInt = 1
    cache_recovery_interval_seconds: PositiveReal = 10.0
    redis_connect_timeout_seconds: PositiveReal = 3.0
    redis_socket_timeout_seconds: PositiveReal = 3.0
    redis_health_check_interval_seconds: NonNegativeReal = 30.0
    postgres_pool_min_size: PositiveStrictInt = 2
    postgres_pool_max_size: PositiveStrictInt = 16


class RuntimeConfig(FrozenModel):
    """Validated aggregate configuration frozen at runtime startup."""

    infrastructure: InfrastructureConfig
    models: ModelConfig
    part_i: PartIConfig
    retrieval: RetrievalConfig
    answer: AnswerConfig
    cache: CacheConfig
    maintenance: MaintenanceConfig
    observability: ObservabilityConfig
    runtime: RuntimeOperationalConfig = Field(default_factory=RuntimeOperationalConfig)

    @model_validator(mode="after")
    def _validate_operational(self) -> Self:
        runtime = self.runtime
        if runtime.startup_attempts > 10:
            raise ValueError("startup_attempts must be at most 10")
        if runtime.startup_retry_delay_seconds > 300:
            raise ValueError("startup_retry_delay_seconds must be at most 300")
        if runtime.health_probe_timeout_seconds > 30:
            raise ValueError("health_probe_timeout_seconds must be at most 30")
        if runtime.health_refresh_interval_seconds > 300:
            raise ValueError("health_refresh_interval_seconds must be at most 300")
        if runtime.cache_recovery_interval_seconds > 300:
            raise ValueError("cache_recovery_interval_seconds must be at most 300")
        if runtime.redis_connect_timeout_seconds > 30:
            raise ValueError("redis_connect_timeout_seconds must be at most 30")
        if runtime.redis_socket_timeout_seconds > 30:
            raise ValueError("redis_socket_timeout_seconds must be at most 30")
        if runtime.redis_health_check_interval_seconds > 300:
            raise ValueError("redis_health_check_interval_seconds must be at most 300")
        if runtime.gpu_concurrency > 4:
            raise ValueError("gpu_concurrency must be at most 4")
        minimum = 2 * self.maintenance.max_document_concurrency + 2
        if runtime.postgres_pool_max_size < minimum:
            raise ValueError(
                "postgres_pool_max_size must be at least "
                "2 * max_document_concurrency + 2"
            )
        if runtime.postgres_pool_min_size > runtime.postgres_pool_max_size:
            raise ValueError("postgres_pool_min_size must not exceed max size")
        return self
