"""Read your own health insurance claims from ClaimFeed (https://claimfeed.app)."""

from ._client import (
    SAMPLE_KEY,
    ClaimFeed,
    ClaimFeedError,
    TooManyClaimsError,
    __version__,
)

__all__ = ["SAMPLE_KEY", "ClaimFeed", "ClaimFeedError", "TooManyClaimsError", "__version__"]
