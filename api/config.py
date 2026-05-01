from __future__ import annotations

from pydantic_settings import BaseSettings, SettingsConfigDict

from api.services.member_service import MemberServiceClient, MockMemberServiceClient
from api.services.partner_service import PartnerServiceClient, MockPartnerServiceClient


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    app_env: str = "development"
    log_level: str = "INFO"
    data_dir: str = "./data"
    upstream_timeout_seconds: float = 2.0


settings = Settings()


def get_member_client() -> MemberServiceClient:
    return MockMemberServiceClient(data_dir=settings.data_dir)


def get_partner_client() -> PartnerServiceClient:
    return MockPartnerServiceClient(data_dir=settings.data_dir)
