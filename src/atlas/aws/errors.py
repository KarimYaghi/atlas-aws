"""AWS error taxonomy (spec Section 11).

Collectors map botocore ClientError codes to these so the runner and the
collection report speak one vocabulary.
"""

from botocore.exceptions import ClientError


class AtlasAwsError(Exception):
    """Base for classified AWS errors."""

    def __init__(self, message: str, *, code: str = "", api: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.api = api


class AccessDeniedError(AtlasAwsError):
    pass


class ThrottledError(AtlasAwsError):
    pass


class RegionDisabledError(AtlasAwsError):
    """Region not opted in for this account (OptInRequired)."""


class RoleAssumptionError(AtlasAwsError):
    pass


_ACCESS_DENIED_CODES = {
    "AccessDenied",
    "AccessDeniedException",
    "UnauthorizedOperation",
    "AuthFailure",
    "Client.UnauthorizedOperation",
    "NotAuthorized",
}
_THROTTLE_CODES = {
    "Throttling",
    "ThrottlingException",
    "RequestLimitExceeded",
    "TooManyRequestsException",
    "SlowDown",
}
_REGION_DISABLED_CODES = {"OptInRequired", "InvalidClientTokenId"}


def classify_client_error(err: ClientError, api: str = "") -> AtlasAwsError:
    """Map a botocore ClientError to the atlas taxonomy."""
    code = err.response.get("Error", {}).get("Code", "")
    message = err.response.get("Error", {}).get("Message", str(err))
    if code in _ACCESS_DENIED_CODES:
        return AccessDeniedError(message, code=code, api=api)
    if code in _THROTTLE_CODES:
        return ThrottledError(message, code=code, api=api)
    if code in _REGION_DISABLED_CODES:
        return RegionDisabledError(message, code=code, api=api)
    return AtlasAwsError(message, code=code, api=api)
