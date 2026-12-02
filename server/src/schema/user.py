import json
from dataclasses import dataclass, asdict
from typing import List
from pydantic import BaseModel


class UserPermissions(BaseModel):
    upload_common: bool = False
    upload_private: bool = False
    app_name: bool = False


@dataclass
class User:
    """
    Class to represent a logged-in user.
    """

    id: str
    password: str
    email: str
    name: str
    groups: List[str]
    domain: str
    permissions: UserPermissions
    last_login: str
    tot_token_limit: int
    tot_limit_reset_period: str
    expiring_date_trial: str

    @property
    def is_authenticated(self) -> bool:
        """Return whether authenticated."""
        return True

    @property
    def is_active(self) -> bool:
        """Return whether active."""
        return True

    @property
    def is_anonymous(self) -> bool:
        """Return whether anonymous."""
        return False

    def get_id(self) -> str:
        """Return id."""
        return str(self.id)

    def to_json(self) -> str:
        """Returns the user's attributes as a JSON string."""
        data = asdict(self)
        data["permissions"] = self.permissions.model_dump()
        data.pop("password", None)
        return json.dumps(data)
