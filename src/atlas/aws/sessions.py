"""SessionFactory (spec Section 6.1): STS AssumeRole + ExternalId + cache.

Every boto3 client is created with adaptive retries and an atlas user agent
so our calls are identifiable in CloudTrail (P4).
"""

import threading
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError

from atlas.aws.errors import RoleAssumptionError
from atlas.config import get_settings
from atlas.logging import get_logger

if TYPE_CHECKING:
    from atlas.core.registry import Account

log = get_logger(__name__)

BOTO_CONFIG = Config(
    retries={"max_attempts": 8, "mode": "adaptive"},
    user_agent_extra="atlas/0.1",
)

# Refresh cached credentials when less than this remains before expiry.
_EXPIRY_MARGIN = timedelta(minutes=5)
_SESSION_DURATION_S = 3600


class SessionFactory:
    """Builds boto3 Sessions for a managed account via AssumeRole.

    Credentials (not Session objects) are cached per account alias —
    boto3 Sessions are not thread-safe to share, so each caller gets a
    fresh Session built from the cached temporary credentials.
    """

    def __init__(self, external_id: str | None = None) -> None:
        self._external_id = external_id if external_id is not None else get_settings().external_id
        self._cache: dict[str, tuple[dict[str, Any], datetime]] = {}
        self._lock = threading.Lock()

    def get_session(self, account: "Account", region: str) -> boto3.Session:
        creds = self._get_credentials(account)
        return boto3.Session(
            aws_access_key_id=creds["AccessKeyId"],
            aws_secret_access_key=creds["SecretAccessKey"],
            aws_session_token=creds["SessionToken"],
            region_name=region,
        )

    def _get_credentials(self, account: "Account") -> dict[str, Any]:
        now = datetime.now(UTC)
        with self._lock:
            cached = self._cache.get(account.alias)
            if cached and cached[1] - now > _EXPIRY_MARGIN:
                return cached[0]

        kwargs: dict[str, Any] = {
            "RoleArn": account.role_arn,
            "RoleSessionName": f"atlas-{account.alias}",
            "DurationSeconds": _SESSION_DURATION_S,
        }
        if self._external_id:
            kwargs["ExternalId"] = self._external_id
        try:
            # per-account base credentials: named profile if set, else the
            # default credential chain (spec 6.1)
            if account.profile:
                base = boto3.Session(profile_name=account.profile)
                sts = base.client("sts", config=BOTO_CONFIG)
            else:
                sts = boto3.client("sts", config=BOTO_CONFIG)
            resp = sts.assume_role(**kwargs)
        except (ClientError, BotoCoreError) as err:
            raise RoleAssumptionError(
                f"cannot assume {account.role_arn} for account {account.alias}"
                f"{f' (profile {account.profile!r})' if account.profile else ''}: {err}",
                api="sts:AssumeRole",
            ) from err

        creds: dict[str, Any] = resp["Credentials"]
        expiry: datetime = creds["Expiration"]
        if expiry.tzinfo is None:
            expiry = expiry.replace(tzinfo=UTC)
        with self._lock:
            self._cache[account.alias] = (creds, expiry)
        log.info(
            "assumed_role",
            account=account.alias,
            role_arn=account.role_arn,
            session_name=f"atlas-{account.alias}",
            expires_at=expiry.isoformat(),
        )
        return creds


def client_for(session: boto3.Session, service: str) -> Any:
    """Create a boto3 client with the mandatory atlas Config (P4)."""
    return session.client(service, config=BOTO_CONFIG)
