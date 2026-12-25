"""Constants for the wacli notify integration."""

DOMAIN = "wacli_notify"
CONF_GROUP_JID = "group_jid"
CONF_GROUP_NAME = "group_name"
CONF_SENDER_HASH = "sender_hash"
CONF_TARGET_JID = "target_jid"
CONF_TARGET_NAME = "target_name"
CONF_TARGET_TYPE = "target_type"
CONF_ALLOWED_MEDIA_HOSTS = "allowed_media_hosts"
CONF_COMMAND_SENDER_JID = "command_sender_jid"
CONF_COMMAND_ACCESS = "command_access"
COMMAND_ACCESS_DISABLED = "disabled"
COMMAND_ACCESS_CONTACT = "contact"
COMMAND_ACCESS_GROUP = "group_members"
TARGET_GROUP = "group"
TARGET_CONTACT = "contact"
MAX_MESSAGE_LENGTH = 4096


def command_access_mode(options: dict) -> str:
    """Preserve legacy single-contact authorization without widening access."""
    mode = options.get(CONF_COMMAND_ACCESS)
    if mode in (COMMAND_ACCESS_DISABLED, COMMAND_ACCESS_CONTACT, COMMAND_ACCESS_GROUP):
        return mode
    if mode is not None:
        return COMMAND_ACCESS_DISABLED
    return COMMAND_ACCESS_CONTACT if options.get(CONF_COMMAND_SENDER_JID) else COMMAND_ACCESS_DISABLED
