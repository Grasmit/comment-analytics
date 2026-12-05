from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str
    # A blank or short salt would make the author hashes easy to reverse.
    author_hash_salt: str = Field(min_length=16)


settings = Settings()
