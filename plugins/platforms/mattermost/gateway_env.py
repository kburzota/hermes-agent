"""Mattermost env -> gateway config bridge (``PlatformEntry.env_overrides``)."""

from gateway.config import Platform
from gateway.platform_env import EnvCred, home_step

ENV_ENABLE_CREDENTIALS = ("MATTERMOST_TOKEN",)
ENV_OVERRIDES = (
    EnvCred(
        Platform.MATTERMOST, ("MATTERMOST_TOKEN",), token="MATTERMOST_TOKEN",
        warn_missing=("MATTERMOST_URL", "MATTERMOST_TOKEN set but MATTERMOST_URL is missing"),
        fixed=(("url", "MATTERMOST_URL"),),
    ),
    home_step(Platform.MATTERMOST, "MATTERMOST_HOME_CHANNEL"),
)

# Authorization env names (``PlatformEntry`` fields). Core reads them from this file when the
# live entry lacks them: a user plugin overriding this platform, safe mode, the plugin disabled.
AUTHZ = {
    "allowed_users_env": "MATTERMOST_ALLOWED_USERS",
    "allow_all_env": "MATTERMOST_ALLOW_ALL_USERS",
    "allowlist_suppresses_pairing": True,
}

# Optional second server (platform ``mattermost_2``): the same rows under the MATTERMOST_2_ prefix.
SECOND_ENV_ENABLE_CREDENTIALS = ("MATTERMOST_2_TOKEN",)
SECOND_ENV_OVERRIDES = (
    EnvCred(
        Platform.MATTERMOST_2, ("MATTERMOST_2_TOKEN",), token="MATTERMOST_2_TOKEN",
        warn_missing=("MATTERMOST_2_URL", "MATTERMOST_2_TOKEN set but MATTERMOST_2_URL is missing"),
        fixed=(("url", "MATTERMOST_2_URL"),),
    ),
    home_step(Platform.MATTERMOST_2, "MATTERMOST_2_HOME_CHANNEL"),
)
SECOND_AUTHZ = {
    "allowed_users_env": "MATTERMOST_2_ALLOWED_USERS",
    "allow_all_env": "MATTERMOST_2_ALLOW_ALL_USERS",
    "allowlist_suppresses_pairing": True,
}
