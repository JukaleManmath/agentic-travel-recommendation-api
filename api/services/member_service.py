from __future__ import annotations

import json
import os
from abc import ABC, abstractmethod

from api.exceptions import MemberNotFoundError
from api.models import MemberProfile


class MemberServiceClient(ABC):
    @abstractmethod
    async def get_member(self, member_id: str) -> MemberProfile: ...


class MockMemberServiceClient(MemberServiceClient):
    """Reads data/members.json at init. Simulates the arrivia member data service."""

    def __init__(self, data_dir: str = "./data") -> None:
        path = os.path.join(data_dir, "members.json")
        with open(path) as f:
            raw = json.load(f)
        # Keyed by member_id for O(1) lookup
        self._data: dict[str, dict] = {m["member_id"]: m for m in raw}

    async def get_member(self, member_id: str) -> MemberProfile:
        record = self._data.get(member_id)
        if record is None:
            raise MemberNotFoundError(member_id)
        return MemberProfile.model_validate(record)
