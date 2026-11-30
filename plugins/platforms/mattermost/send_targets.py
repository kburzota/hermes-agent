"""send_message declarations for the Mattermost ``PlatformEntry`` (kept out of the adapter module)."""

import re

from gateway.platforms.send_targets import regex_groups_parser

# Mattermost ids are 26 chars of [a-z0-9]; "<channel>:<root_post>" addresses a thread.
_ID = r"[a-z0-9]{26}"
_THREAD_RE = re.compile(rf"\s*({_ID}):({_ID})\s*")

SEND_ENTRY_KWARGS = {"target_ref_syntax_fn": regex_groups_parser(_THREAD_RE)}
