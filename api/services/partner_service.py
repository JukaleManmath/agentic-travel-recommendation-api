from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod

from api.exceptions import PartnerNotFoundError
from api.models import PartnerConfig


class PartnerServiceClient(ABC):
    @abstractmethod
    async def get_partner_config(self, partner_id: str) -> PartnerConfig: ...


class MockPartnerServiceClient(PartnerServiceClient):
    """Reads data/partners.json at init. READ-ONLY — this service never writes
    to or modifies partner configuration. Partner rules flow in one direction:
    partner config service → rules engine."""

    def __init__(self, data_dir: str = "./data") -> None:
        path = os.path.join(data_dir, "partners.json")
        with open(path) as f:
            raw = json.load(f)
        self._data: dict[str, dict] = {p["partner_id"]: p for p in raw}

    async def get_partner_config(self, partner_id: str) -> PartnerConfig:
        record = self._data.get(partner_id)
        if record is None:
            raise PartnerNotFoundError(partner_id)
        return PartnerConfig.model_validate(record)
