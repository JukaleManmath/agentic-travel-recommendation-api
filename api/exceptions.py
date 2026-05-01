class MemberNotFoundError(Exception):
    def __init__(self, member_id: str) -> None:
        self.member_id = member_id
        super().__init__(f"Member not found: {member_id}")


class PartnerNotFoundError(Exception):
    def __init__(self, partner_id: str) -> None:
        self.partner_id = partner_id
        super().__init__(f"Partner not found: {partner_id}")


class ServiceUnavailableError(Exception):
    def __init__(self, service: str, reason: str = "") -> None:
        self.service = service  # "member" or "partner"
        self.reason = reason
        super().__init__(f"Service unavailable: {service}. {reason}".strip())
