from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """The one config of the pipeline. Every value can be set in .env (name in upper case)."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # A blank or short salt would make the author hashes easy to reverse.
    author_hash_salt: str = Field(min_length=16)

    # Id format per entity: prefix and number of digits. Delivered ids are normalized to it
    # (trim, upper case, zero-pad), e.g. product "P1" -> "P01". An id that cannot be brought
    # into this format sends its row to quarantine.
    id_formats: dict[str, tuple[str, int]] = {
        "product": ("P", 2),
        "campaign": ("C", 2),
        "post": ("PO", 4),
        "comment": ("CM", 6),
    }

    # Classify step. The keys are optional so steps that do not classify run without them.
    # SecretStr keeps them out of logs.
    jev_api_key: SecretStr | None = None
    nvidia_api_key: SecretStr | None = None

    # Bands. Provisional, from the Jev smoke test (side effects 0.87-0.99, others 0.01-0.05):
    # tune on raw-data/labelled_sample.csv before the final run.
    classify_lo: float = Field(0.10, ge=0, le=1)  # Jev below this: band C or C+
    classify_hi: float = Field(0.80, ge=0, le=1)  # Jev at or above this: band A
    classify_chunk_size: int = Field(100, gt=0)  # comments per database commit

    # The alias: the account lists no pinned versions. Each score stores the version that answered.
    jev_model: str = "jev-latest"
    jev_concurrency: int = Field(8, gt=0)

    llm_cheap_model: str = "nvidia/nemotron-3.5-bolt-e4b"
    llm_mid_model: str = "mistralai/mistral-large-4-1t-a52b"
    llm_cheap_batch_size: int = Field(20, gt=0)  # comments per request
    llm_mid_batch_size: int = Field(5, gt=0)  # slow model: about 13 s per comment
    llm_concurrency: int = Field(4, gt=0)  # the free NVIDIA API allows about 40 requests a minute

    @model_validator(mode="after")
    def _bands_in_order(self) -> "Settings":
        if self.classify_lo > self.classify_hi:
            raise ValueError("classify_lo must not be above classify_hi")
        return self


settings = Settings()
