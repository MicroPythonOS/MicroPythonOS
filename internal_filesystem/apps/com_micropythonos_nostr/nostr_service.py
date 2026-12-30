import ssl
import json
import time

import logging

from mpos import Service, TaskManager
from mpos.time_zone import TimeZone

from nostr.relay_manager import RelayManager
from nostr.message_type import ClientMessageType
from nostr.filter import Filter, Filters
from nostr.event import Event, EncryptedDirectMessage
from nostr.key import PrivateKey


logger = logging.getLogger(__name__)

try:
    from nostr.nip17 import (
        decrypt_gift_wrap_to_rumor,
        make_gift_wrap,
        make_rumor,
        make_seal,
    )
except ImportError:
    decrypt_gift_wrap_to_rumor = None
    make_gift_wrap = None
    make_rumor = None
    make_seal = None

try:
    # Newer micropython-nostr: a timestamp backdated by up to two days
    # (NIP-17/NIP-59). Older builds have none; seals and wraps then carry the
    # send time, as they always did.
    from nostr.nip17 import tweaked_timestamp as _tweaked_timestamp
except ImportError:
    _tweaked_timestamp = None

try:
    from nostr.nip44 import (
        decrypt as nip44_decrypt,
        encrypt as nip44_encrypt,
        get_conversation_key as nip44_conversation_key,
    )
    try:
        from nostr.nip44 import FAST_CHACHA20 as NIP44_FAST
    except ImportError:
        # micropython-nostr before the Viper ChaCha20 core (frozen into
        # MicroPythonOS 0.22.0 and older): NIP-44 works but takes seconds
        # for a transaction list on a microcontroller.
        NIP44_FAST = False
except ImportError:
    nip44_decrypt = None
    nip44_encrypt = None
    nip44_conversation_key = None
    NIP44_FAST = False

# NIP-47 (Nostr Wallet Connect) event kinds.
KIND_NWC_INFO = 13194
KIND_NWC_REQUEST = 23194
KIND_NWC_RESPONSE = 23195
KIND_NWC_NOTIFICATION_NIP04 = 23196
KIND_NWC_NOTIFICATION_NIP44 = 23197
NWC_REPLY_KINDS = (KIND_NWC_RESPONSE, KIND_NWC_NOTIFICATION_NIP04, KIND_NWC_NOTIFICATION_NIP44)


def _wrap_timestamp(now):
    """created_at for a seal or gift wrap, from the Nostr (Unix) clock `now`.

    Passed explicitly because the library defaults read time.time(), which on
    the ESP32 port counts from 2000 and would date the wraps in 1996.
    """
    if _tweaked_timestamp is None:
        return now
    return _tweaked_timestamp(now)

KIND_SET_METADATA = 0

# NIP-65 relay list metadata and NIP-17 DM relay list / private messages.
KIND_RELAY_LIST = 10002
KIND_DM_RELAY_LIST = 10050
KIND_NIP17_SEAL = 13
KIND_NIP17_CHAT = 14
KIND_NIP17_FILE = 15
KIND_NIP17_GIFT_WRAP = 1059
KIND_NIP17_GIFT_WRAP_EPHEMERAL = 21059

NIP17_KINDS = (
    KIND_NIP17_SEAL,
    KIND_NIP17_CHAT,
    KIND_NIP17_FILE,
    KIND_NIP17_GIFT_WRAP,
    KIND_NIP17_GIFT_WRAP_EPHEMERAL,
)

EVENT_KIND_NAMES = {
    0: "SET_METADATA",
    1: "TEXT_NOTE",
    2: "RECOMMEND_RELAY",
    3: "CONTACTS",
    4: "ENCRYPTED_DM",
    5: "DELETE",
    13: "NIP17_SEAL",
    14: "NIP17_CHAT",
    15: "NIP17_FILE",
    40: "CHANNEL_CREATE",
    41: "CHANNEL_META",
    42: "CHANNEL_MESSAGE",
    10002: "RELAY_LIST",
    10050: "DM_RELAY_LIST",
    1059: "GIFT_WRAP",
    21059: "GIFT_WRAP_EPHEMERAL",
}


def get_kind_name(kind):
    return EVENT_KIND_NAMES.get(kind, f"UNKNOWN({kind})")


def format_timestamp(timestamp):
    try:
        import time as time_module
        time_tuple = time_module.localtime(timestamp)
        return "{:04d}-{:02d}-{:02d} {:02d}:{:02d}".format(
            time_tuple[0], time_tuple[1], time_tuple[2],
            time_tuple[3], time_tuple[4]
        )
    except Exception:
        return str(timestamp)


def format_tags(tags):
    if not tags:
        return ""
    tag_strs = []
    for tag in tags:
        if len(tag) >= 2:
            tag_type = tag[0]
            tag_value = tag[1]
            if len(tag_value) > 16:
                tag_value = tag_value[:16] + "..."
            tag_strs.append(f"{tag_type}:{tag_value}")
    if tag_strs:
        return "Tags: " + ", ".join(tag_strs)
    return ""


class NostrSubscription:
    """A generic Nostr subscription managed by NostrManager."""

    def __init__(self, name, filters, callback=None):
        self.name = name
        self.filters = filters
        self.callback = callback


class NostrEvent:
    def __init__(self, event_obj, private_key=None):
        self.event = event_obj
        self.created_at = event_obj.created_at
        self.content = event_obj.content
        self.public_key = event_obj.public_key
        self.kind = event_obj.kind
        self.tags = event_obj.tags if hasattr(event_obj, 'tags') else []
        self.private_key = private_key
        self.decrypted_content = None
        if self.kind == 4 and self.private_key:
            self._try_decrypt()

    def _try_decrypt(self):
        try:
            if self.kind == 4 and self.content:
                decrypted = self.private_key.decrypt_message(
                    self.content,
                    self.public_key
                )
                self.decrypted_content = decrypted
                if __debug__:
                    logger.debug("Successfully decrypted DM: %s", decrypted)
        except Exception as e:
            if __debug__:
                logger.debug("Failed to decrypt DM: %s", e)

    def get_kind_name(self):
        return get_kind_name(self.kind)

    def get_formatted_timestamp(self):
        return format_timestamp(self.created_at)

    def get_formatted_tags(self):
        return format_tags(self.tags)

    def get_display_content(self):
        if self.decrypted_content is not None:
            return self.decrypted_content
        return self.content

    def __str__(self):
        if self.kind == 42:
            return self._format_channel_message()
        kind_name = self.get_kind_name()
        timestamp = self.get_formatted_timestamp()
        tags_str = self.get_formatted_tags()
        display_content = self.get_display_content()
        result = f"[{kind_name}] {timestamp}\n"
        if display_content:
            result += f"{display_content}"
        if tags_str:
            result += f"\n{tags_str}"
        return result

    def _format_channel_message(self):
        timestamp = self.get_formatted_timestamp()
        pubkey = (self.public_key[:16] + "...") if self.public_key else "?"
        content = self.get_display_content()
        return f"[{timestamp}] {pubkey}\n{content}"


_sub_id_counter = 0


def _make_subscription_id(prefix):
    global _sub_id_counter
    _sub_id_counter += 1
    return prefix + str(int(time.time())) + "_" + str(_sub_id_counter)


def _filter_identity(filter_obj):
    """Return the filter without time-window fields, for identity comparison."""
    identity = filter_obj.to_json_object()
    identity.pop("since", None)
    identity.pop("until", None)
    identity.pop("limit", None)
    return identity


def _filters_identity_equal(a, b):
    """Compare two Filters objects ignoring since/until/limit."""
    if len(a.data) != len(b.data):
        return False
    for fa, fb in zip(a.data, b.data):
        if _filter_identity(fa) != _filter_identity(fb):
            return False
    return True


def _parse_nsec(nsec):
    if nsec.startswith("nsec1"):
        return PrivateKey.from_nsec(nsec)
    return PrivateKey(bytes.fromhex(nsec))


def _normalize_relays(relays):
    """Return a deduplicated list of relay URL strings."""
    if relays is None:
        return []
    if isinstance(relays, str):
        relays = [r.strip() for r in relays.split(",") if r.strip()]
    seen = set()
    out = []
    for url in relays:
        if url and url not in seen:
            seen.add(url)
            out.append(url)
    return out


class Nip17SendResult:
    """Outcome of publish_nip17_message_async: which gift wraps went out."""

    def __init__(self):
        self.ids = []  # published kind 1059 ids, the sender's own copy first
        self.published = []  # (target pubkey hex, gift wrap id)
        self.failed = []  # target pubkey hex of wraps that could not be published
        # Id of the sender's own gift wrap, set as soon as it is built (before
        # anything is published): the local copy of the message is stored
        # under it, whether or not that wrap reached a relay.
        self.local_id = None


def _pubkey_to_hex(pubkey_or_npub):
    if pubkey_or_npub.startswith("npub1"):
        from nostr.key import PublicKey
        return PublicKey.from_npub(pubkey_or_npub).hex()
    return pubkey_or_npub


def _msat_to_sats(msat):
    sats, rest = divmod(int(msat), 1000)
    if rest > 500 or (rest == 500 and sats & 1):
        sats += 1
    return sats


class NostrManager:

    _instance = None
    EVENTS_TO_SHOW = 50
    NWC_POLL_SECONDS = 120
    # A wallet answers an NWC request within seconds; a request older than
    # this when an info event triggers a new poll is not waited for.
    NWC_REPLY_WINDOW_SECONDS = 60
    # How far the wallet's clock may be behind ours before an untagged reply
    # written before the current poll went out is taken to answer an earlier
    # poll (see _nwc_take_request_scheme).
    NWC_CLOCK_SKEW_SECONDS = 30
    # How long the first poll of a connection waits for the wallet's info
    # event, which says whether to send it as nip04 or nip44_v2.
    NWC_INFO_WAIT_SECONDS = 3
    # Polls in a row a wallet may leave unanswered in nip44_v2, on a
    # connection where it never answered NIP-44, before nip04 is tried (see
    # _nwc_before_poll).
    NWC_NIP44_SILENT_POLLS = 3
    RELAY_SILENT_RECONNECT_THRESHOLD = 3

    # State of the silent-NIP-44 fallback and of the first poll, as class
    # defaults so that they exist before __init__ and configure_nwc run.
    # True once a reply from the wallet decrypted as NIP-44 on this
    # connection: a wallet that has answered NIP-44 is not given up on.
    _nwc_nip44_answered = False
    # nip44_v2 polls sent since the wallet's last event.
    _nwc_nip44_silent_polls = 0
    # Set when nip44_v2 was dropped because the wallet never answered it, so
    # a replayed info event does not switch back to it.
    _nwc_nip44_silent = False
    # True while the first poll of a connection waits for the info event.
    _nwc_awaiting_info = False

    @classmethod
    def get_instance(cls):
        if cls._instance is None:
            cls._instance = cls()
        return cls._instance

    def __init__(self):
        self.relay_manager = None
        self._main_task = None
        self.connected = False
        self._polls_since_last_event = 0
        self._last_nwc_poll = 0
        self._relays_configured = False
        # How many transactions list_transactions requests. Kept in sync
        # with the wallet's PAYMENTS_TO_SHOW (the per-slot "Transactions
        # Shown" slider, 1..21) via NWCWallet's PAYMENTS_TO_SHOW property —
        # without that link, NWC would always fetch the class default while
        # LNBits (limit=) and on-chain (pageSize=) honour the user setting.
        self._nwc_list_limit = 21

        # Nostr app state
        self.events = []
        self._nostr_private_key = None
        self._default_relays = []
        self._current_nsec = None
        self._configured_relays = []
        self._relay_list_pending = False
        self._relay_list_published_for = None
        self._subscriptions = []
        self._subscription_ids = {}
        self._nostr_configured = False

        # NWC state
        self._nwc_private_key = None
        self._nwc_wallet_pubkey = None
        self._nwc_relays = []
        self._nwc_sub_id = None
        self._nwc_lud16 = None
        self._nwc_configured = False
        self._nwc_nwc_url = None
        # "nip04" until the wallet's info event (kind 13194) advertises
        # nip44_v2; an info event without an encryption tag means nip04 only.
        self._nwc_encryption = "nip04"
        self._nwc_conversation_key = None
        # Set when the wallet answered UNSUPPORTED_ENCRYPTION to a nip44_v2
        # request, so a replayed info event does not switch back to it.
        self._nwc_nip44_refused = False
        # Set when the wallet answered UNSUPPORTED_ENCRYPTION to a nip04
        # request: then nip44_v2 is used even with the slow ChaCha20 core.
        self._nwc_nip04_refused = False
        # [request event id, encryption, poll number, wallet relay connected]
        # of the NWC requests not answered yet, oldest first, so an error
        # reply can be matched to the scheme of the request it answers.
        self._nwc_request_schemes = []
        # Number of the current scheduled NWC poll. The immediate poll after
        # an encryption switch keeps the number of the poll that caused it.
        self._nwc_poll_number = 0
        self._nwc_poll_sent_at = 0
        # The same moment on the Nostr (Unix) clock, to compare with the
        # created_at of a reply.
        self._nwc_poll_sent_unix = 0
        # False, or why an immediate poll is due: "reply" (a refusal) or
        # "info" (the wallet's info event).
        self._nwc_repoll = False
        # wallet pubkey -> (created_at, schemes) of the newest info event
        # applied for that wallet. The relay pool drops a replayed event it has
        # seen before, so pairing with a wallet again reuses this. Up to 4
        # wallets are kept; _nwc_info_order lists them least recently used
        # first, because MicroPython's dict does not keep insertion order.
        self._nwc_info = {}
        self._nwc_info_order = []

        # Set when new relays are configured after the manager started; the
        # main loop picks them up and hot-adds them to the running relay pool.
        self._relays_dirty = False

        # Track per-relay connected state so we can re-send subscriptions when
        # a relay (re)connects. On ESP32 the first SSL handshake often errors
        # and the websocket reconnects a few seconds later, after the initial
        # subscription broadcast has already been dropped.
        self._relay_connected_state = {}
        self._nwc_filters = None

        # Event callbacks: kind -> [callbacks]
        self._event_handlers = {}

        # Post-event callbacks run after normal handlers/subscriptions so
        # background persistence can store events already processed by the UI.
        self._post_event_handlers = {}

        # Optional event_id -> bool: is this event already stored? See
        # set_known_event_check().
        self._is_known_event = None

        # NWC-specific callbacks (set by NWCWallet)
        self._nwc_balance_cb = None
        self._nwc_payments_cb = None
        self._nwc_notification_cb = None

        # Generic event update callback (called for every event)
        self._events_updated_cb = None

        # Error callback
        self._error_cb = None
        # Last NWC error forwarded to _error_cb (dedupe: identical
        # errors repeat every poll, e.g. UNAUTHORIZED on a retired
        # connection; re-painting the same message each minute is noise)
        self._last_nwc_error = None

        # Lifecycle
        self.keep_running = False
        self._cleanup_done = True
        self._cm_callback = None

    # --- Public lifecycle ---

    def start(self):
        """Initialize the manager. Call before any configure_* methods."""
        if self.keep_running:
            return
        self.keep_running = True
        try:
            from mpos.net.connectivity_manager import ConnectivityManager

            if self._cm_callback is None:
                self._cm_callback = self._on_connectivity_change
                ConnectivityManager.register_callback(self._cm_callback)
                if __debug__:
                    logger.debug("NostrManager: registered connectivity callback")
        except Exception:
            if __debug__:
                logger.debug(
                    "NostrManager: ConnectivityManager unavailable, "
                    "online/offline handling disabled"
                )

    def stop(self):
        """Stop the manager and close all relay connections.

        Subscriptions and configuration are preserved so the manager can be
        restarted when the device comes back online.
        """
        self.keep_running = False
        if (
            self._main_task is not None
            and self._main_task is not True
            and self._cleanup_done
        ):
            self._cleanup_done = False
            TaskManager.create_task(self._do_close())

    async def _do_close(self):
        # Let the main loop finish cleanly first so it doesn't touch
        # relay_manager while we are closing it.
        if self._main_task is not None and self._main_task is not True:
            try:
                await self._main_task
            except Exception:
                pass
        if self.relay_manager is not None:
            try:
                await self.relay_manager.close_connections()
            except Exception as e:
                logger.warning("NostrManager: error closing connections: %s", e)
        self._main_task = None
        self.connected = False
        self.relay_manager = None
        self._relay_connected_state = {}
        # Subscriptions, identity and NWC config are intentionally kept so
        # start() can restore them on the next online event.
        self._cleanup_done = True

    def _on_connectivity_change(self, online):
        if online:
            if not self.keep_running:
                self.start()
            self._ensure_main_task()
        else:
            if self.keep_running:
                self.stop()

    def is_running(self):
        return self.keep_running

    def is_connected(self):
        return self.connected

    # --- Event handler registration ---

    def register_event_handler(self, kind, callback):
        if kind not in self._event_handlers:
            self._event_handlers[kind] = []
        self._event_handlers[kind].append(callback)

    def unregister_event_handler(self, kind, callback):
        if kind in self._event_handlers:
            self._event_handlers[kind] = [
                cb for cb in self._event_handlers[kind] if cb != callback
            ]

    def register_post_event_handler(self, kind, callback):
        """Register a callback that runs after normal UI event handlers.

        Post handlers receive the same NostrEvent instance and are intended
        for background persistence/notification work that should not race
        with foreground UI updates.
        """
        if kind not in self._post_event_handlers:
            self._post_event_handlers[kind] = []
        self._post_event_handlers[kind].append(callback)

    def unregister_post_event_handler(self, kind, callback):
        if kind in self._post_event_handlers:
            self._post_event_handlers[kind] = [
                cb for cb in self._post_event_handlers[kind] if cb != callback
            ]

    def set_known_event_check(self, check):
        """Set `check(event_id)`, True for an event that is already stored.

        A NIP-17 gift wrap it knows is dropped before unwrapping. Unwrapping
        costs two ECDH, two NIP-44 decryptions and the seal's signature check,
        well over 0.1 s on an ESP32, and the store would drop the message as
        known anyway; yet every start re-fetches days of wraps, and every
        send's relay echo is the sender's own, already stored, wrap. None
        turns it off.
        """
        self._is_known_event = check

    def _is_known_event_id(self, event_id):
        check = self._is_known_event
        if check is None:
            return False
        try:
            return bool(check(event_id))
        except Exception as e:
            logger.warning("NostrManager: known-event check failed: %s", e)
            return False

    def set_nwc_callbacks(self, balance_cb=None, payments_cb=None, notification_cb=None):
        self._nwc_balance_cb = balance_cb
        self._nwc_payments_cb = payments_cb
        self._nwc_notification_cb = notification_cb

    def set_nwc_list_limit(self, n):
        """Set how many transactions list_transactions requests. Clamped
        defensively to 1..100 (matches the on-chain wallet's pageSize
        guard); the Settings slider only produces 1..21."""
        try:
            self._nwc_list_limit = max(1, min(int(n), 100))
        except (TypeError, ValueError):
            pass

    def set_events_updated_callback(self, cb):
        self._events_updated_cb = cb

    def set_error_callback(self, cb):
        self._error_cb = cb

    # --- Configuration ---

    # --- Identity and subscriptions ---

    def _relay_config_key(self, nsec, relays):
        """Return an identity-normalised config key for relay-list publishing."""
        return (nsec, tuple(relays))

    def configure_identity(self, nsec, relays=None):
        """Set the user's private key and default relay(s).

        relays may be a single URL string or a list of URLs."""
        normalised = _normalize_relays(relays)
        same_config = (
            self._nostr_configured
            and nsec == self._current_nsec
            and normalised == self._configured_relays
        )
        if same_config and not self._relay_list_pending:
            self._ensure_main_task()
            return

        self._nostr_private_key = _parse_nsec(nsec)
        self._current_nsec = nsec
        self._default_relays = list(normalised)
        self._configured_relays = list(normalised)
        if not same_config:
            self._relays_dirty = True
        self._relay_list_pending = True
        self._nostr_configured = True
        self._ensure_main_task()

    def subscribe_channel(self, channel_id, name=None, callback=None, since=None, limit=None):
        """Subscribe to a NIP-28 public group chat channel."""
        sub_name = name or f"channel-{channel_id[:8]}"
        filters = Filters([Filter(kinds=[42], event_refs=[channel_id], since=since, limit=limit)])
        self.add_subscription(sub_name, filters, callback)

    def subscribe_metadata(self, pubkey_or_npub, callback=None, since=None, limit=None):
        """Subscribe to kind 0 metadata events for a single profile."""
        hex_pubkey = _pubkey_to_hex(pubkey_or_npub)
        filters = Filters([Filter(kinds=[KIND_SET_METADATA], authors=[hex_pubkey], since=since, limit=limit)])
        self.add_subscription(f"profile-{hex_pubkey[:16]}", filters, callback)

    def subscribe_dms(self, callback=None, since=None, limit=None):
        """Subscribe to NIP-04 direct messages addressed to the configured identity."""
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before subscribing to DMs")
        own_hex = self._nostr_private_key.public_key.hex()
        filters = Filters([Filter(kinds=[4], pubkey_refs=[own_hex], since=since, limit=limit)])
        self.add_subscription("dms", filters, callback)

    def subscribe_nip17_dms(self, callback=None, since=None, limit=None):
        """Subscribe to NIP-17 / NIP-59 message kinds for debugging.

        We do not decrypt gift wraps here yet; this subscription lets us log
        when these events arrive from relays.
        """
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before subscribing to DMs")
        own_hex = self._nostr_private_key.public_key.hex()
        filters = Filters([
            Filter(
                kinds=[KIND_NIP17_GIFT_WRAP, KIND_NIP17_GIFT_WRAP_EPHEMERAL],
                pubkey_refs=[own_hex],
                since=since,
                limit=limit,
            ),
            Filter(
                kinds=[KIND_DM_RELAY_LIST, KIND_RELAY_LIST],
                authors=[own_hex],
                since=since,
                limit=limit,
            ),
        ])
        self.add_subscription("nip17-debug", filters, callback)

    def publish_relay_list(self):
        """Publish NIP-65 (kind 10002) and NIP-17 (kind 10050) relay lists."""
        if self._nostr_private_key is None or self.relay_manager is None:
            return None
        if not self._default_relays:
            return None
        own_hex = self._nostr_private_key.public_key.hex()
        relay_tags = [["r", url] for url in self._default_relays if url]
        dm_relay_tags = [["relay", url] for url in self._default_relays if url]
        ids = []
        for kind, tags in ((KIND_RELAY_LIST, relay_tags), (KIND_DM_RELAY_LIST, dm_relay_tags)):
            event = Event(
                content="",
                public_key=own_hex,
                kind=kind,
                tags=tags,
            )
            event.__post_init__()
            self._nostr_private_key.sign_event(event)
            self.relay_manager.publish_event(event)
            ids.append(event.id)
        key = self._relay_config_key(self._current_nsec, self._configured_relays)
        self._relay_list_published_for = key
        self._relay_list_pending = False
        logger.info(
            "NostrManager: published relay lists (%s)", len(ids)
        )
        return ids

    def publish_channel_message(self, channel_id, content):
        """Sign and publish a NIP-28 channel message (kind 42)."""
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before publishing messages")
        if not content:
            raise ValueError("Message content cannot be empty")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        event = Event(
            content=content,
            public_key=self._nostr_private_key.public_key.hex(),
            kind=42,
            tags=[["e", channel_id, "", "root"]],
        )
        event.__post_init__()
        self._nostr_private_key.sign_event(event)
        self.relay_manager.publish_event(event)
        logger.info("NostrManager: published channel message to %s", channel_id[:16])
        return event.id

    def publish_channel_creation(self, name):
        """Publish a NIP-28 channel creation event (kind 40).

        Returns the channel ID (the event ID of the creation event).
        """
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before creating channels")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        event = Event(
            content=json.dumps({"name": name, "about": "", "picture": ""}),
            public_key=self._nostr_private_key.public_key.hex(),
            kind=40,
        )
        event.__post_init__()
        self._nostr_private_key.sign_event(event)
        self.relay_manager.publish_event(event)
        logger.info("NostrManager: published channel creation '%s' -> %s", name, event.id[:16])
        return event.id

    def publish_metadata(self, content):
        """Publish a kind 0 metadata event for the configured identity."""
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before publishing metadata")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        event = Event(
            content=content,
            public_key=self._nostr_private_key.public_key.hex(),
            kind=KIND_SET_METADATA,
        )
        event.__post_init__()
        self._nostr_private_key.sign_event(event)
        self.relay_manager.publish_event(event)
        logger.info("NostrManager: published metadata profile")
        return event.id

    def publish_channel_metadata(self, channel_id, name, about="", picture=""):
        """Publish a NIP-28 channel metadata event (kind 41).

        References the channel creation event (kind 40) via an e-tag.
        """
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before publishing metadata")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        content = json.dumps({"name": name, "about": about, "picture": picture})
        event = Event(
            content=content,
            public_key=self._nostr_private_key.public_key.hex(),
            kind=41,
            tags=[["e", channel_id, "", "root"]],
        )
        event.__post_init__()
        self._nostr_private_key.sign_event(event)
        self.relay_manager.publish_event(event)
        logger.info("NostrManager: published channel metadata for %s: %s", channel_id[:16], name)
        return event.id

    def search_channels(self, search_term, callback, limit=10):
        """Subscribe to kind 41 events matching a NIP-50 search term.

        The callback receives (channel_id, name, about) for each result.
        """
        filters = Filters([Filter(kinds=[41], search=search_term, limit=limit)])
        sub_name = f"channel-search-{search_term[:16]}"
        results = set()

        def _wrapper(nostr_event):
            try:
                meta = json.loads(nostr_event.content) if nostr_event.content else {}
                name = meta.get("name", "")
                about = meta.get("about", "")
                tags = getattr(nostr_event.event, "tags", []) or []
                channel_id = None
                for tag in tags:
                    if isinstance(tag, (list, tuple)) and len(tag) >= 2 and tag[0] == "e":
                        channel_id = tag[1]
                        break
                if channel_id and channel_id not in results:
                    results.add(channel_id)
                    callback(channel_id, name, about)
            except Exception:
                pass

        self.add_subscription(sub_name, filters, _wrapper)
        return sub_name

    def _publish_signed_dm(self, private_key, recipient_hex, content, kind=4, reference_event_id=None):
        """Build, sign and publish an encrypted direct message."""
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        dm = EncryptedDirectMessage(
            recipient_pubkey=recipient_hex,
            cleartext_content=content,
            kind=kind,
            reference_event_id=reference_event_id,
        )
        private_key.sign_event(dm)
        self.relay_manager.publish_event(dm)
        return dm.id

    def publish_dm(self, recipient_pubkey_or_npub, content, reference_event_id=None):
        """Sign and publish a NIP-04 encrypted direct message (kind 4)."""
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before publishing messages")
        if not content:
            raise ValueError("Message content cannot be empty")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        recipient_hex = _pubkey_to_hex(recipient_pubkey_or_npub)
        dm_id = self._publish_signed_dm(
            self._nostr_private_key,
            recipient_hex,
            content,
            reference_event_id=reference_event_id,
        )
        logger.info("NostrManager: published DM to %s", recipient_hex[:16])
        return dm_id

    def _prepare_nip17_message(self, content, recipients, subject, reply_to, created_at):
        """Validate a NIP-17 send and return (rumor, gift-wrap targets).

        Targets are the sender's own pubkey first (NIP-17: wrapped "to each
        receiver and the sender individually"), then each recipient once.
        """
        if self._nostr_private_key is None:
            raise RuntimeError("Identity must be configured before publishing messages")
        if not content:
            raise ValueError("Message content cannot be empty")
        if self.relay_manager is None:
            raise RuntimeError("Relay manager is not ready yet")
        if not recipients:
            raise ValueError("Recipients cannot be empty")
        if make_rumor is None:
            raise RuntimeError("NIP-17 support is not available")

        hex_recipients = []
        for r in recipients:
            r = _pubkey_to_hex(r)
            if r not in hex_recipients:
                hex_recipients.append(r)
        # Capture the wall-clock timestamp once, before the pure-Python
        # ChaCha20 loop can starve the ESP32 scheduler and make time.time()
        # stale. `now` dates the seals and wraps (backdated from it); the
        # rumor keeps `created_at`, which an outbox flush passes from the
        # moment the user wrote the message.
        now = Event.epoch_seconds()
        if created_at is None:
            created_at = now
        rumor = make_rumor(
            self._nostr_private_key,
            content,
            hex_recipients,
            subject=subject,
            reply_to=reply_to,
            created_at=created_at,
        )
        if not rumor.get("id"):
            # Older nostr.nip17 builds leave out the id NIP-17 requires.
            rumor["id"] = Event.compute_id(
                rumor["pubkey"], rumor["created_at"], rumor["kind"], rumor["tags"], rumor["content"]
            )
        own_hex = self._nostr_private_key.public_key.hex()
        targets = [own_hex] + [r for r in hex_recipients if r != own_hex]
        return rumor, targets, now

    def _build_nip17_wrap(self, rumor, target_hex, now):
        """Seal and gift-wrap `rumor` for one pubkey; returns the kind 1059 Event.

        The seal and the wrap each get their own timestamp from the Nostr
        clock `now` (see _wrap_timestamp); the rumor keeps its created_at.
        """
        seal = make_seal(
            self._nostr_private_key, dict(rumor), target_hex, created_at=_wrap_timestamp(now)
        )
        gift = make_gift_wrap(target_hex, seal, created_at=_wrap_timestamp(now))
        event = Event(
            content=gift["content"],
            public_key=gift["pubkey"],
            created_at=gift["created_at"],
            kind=gift["kind"],
            tags=gift["tags"],
            signature=gift["sig"],
        )
        event.id = gift["id"]
        return event

    def _publish_nip17_wrap(self, rumor, target_hex, now):
        """Seal and gift-wrap `rumor` for one pubkey, publish it, return the wrap id."""
        event = self._build_nip17_wrap(rumor, target_hex, now)
        self.relay_manager.publish_event(event)
        return event.id

    def publish_nip17_message(
        self, content, recipients, subject=None, reply_to=None, created_at=None
    ):
        """Sign and publish a NIP-17 gift-wrapped chat message (kind 14).

        One rumor is sealed and gift-wrapped for the sender and for each
        recipient. Returns the published kind 1059 event ids, the sender's
        own copy first, so a caller can store its local copy under ids[0]
        and the relay echo of that copy deduplicates against it. Raises on
        the first wrap that fails to publish.
        """
        rumor, targets, now = self._prepare_nip17_message(
            content, recipients, subject, reply_to, created_at
        )
        ids = [self._publish_nip17_wrap(rumor, target, now) for target in targets]
        logger.info(
            "NostrManager: published NIP-17 message as %s gift wrap(s)",
            len(ids)
        )
        return ids

    async def publish_nip17_message_async(
        self,
        content,
        recipients,
        subject=None,
        reply_to=None,
        created_at=None,
        progress=None,
        on_local_id=None,
    ):
        """Like publish_nip17_message, but yields to other tasks between wraps.

        Each recipient costs a key generation, two ECDH, two NIP-44 encryptions
        and two signatures, so a group send would otherwise starve the relay
        websockets and every other task for seconds on an ESP32.
        `progress(done, total)` is called before each wrap is built.
        `on_local_id(gift_id)` is called with the id of the sender's own wrap
        after it is built and BEFORE anything is published, so the caller can
        store its local copy of the message under that id first: the relay
        echoes that wrap back through the yields, and it must already be known.
        A wrap that fails to publish is recorded in the result instead of
        aborting the rest; raises only when no wrap could be published.
        """
        rumor, targets, now = self._prepare_nip17_message(
            content, recipients, subject, reply_to, created_at
        )
        result = Nip17SendResult()
        total = len(targets)
        for index, target in enumerate(targets):
            if progress is not None:
                try:
                    progress(index + 1, total)
                except Exception as e:
                    logger.warning("NIP-17 progress callback failed: %s", e)
            await TaskManager.sleep_ms(0)
            try:
                event = self._build_nip17_wrap(rumor, target, now)
            except Exception as e:
                logger.warning("NIP-17: gift wrap for %s failed: %s", target[:16], e)
                result.failed.append(target)
                continue
            if index == 0:
                # targets[0] is always the sender's own pubkey.
                result.local_id = event.id
                if on_local_id is not None:
                    try:
                        on_local_id(event.id)
                    except Exception as e:
                        logger.warning("NIP-17 on_local_id callback failed: %s", e)
            try:
                self.relay_manager.publish_event(event)
            except Exception as e:
                logger.warning("NIP-17: publish for %s failed: %s", target[:16], e)
                result.failed.append(target)
                continue
            result.ids.append(event.id)
            result.published.append((target, event.id))
        if not result.ids:
            raise RuntimeError("NIP-17 message could not be published to anyone")
        if result.failed:
            logger.warning(
                "NIP-17: published %s of %s gift wraps; failed for: %s",
                len(result.ids), total, [t[:16] for t in result.failed]
            )
        else:
            logger.info("NostrManager: published NIP-17 message as %s gift wrap(s)", total)
        return result

    def get_own_pubkey_hex(self):
        """Return the configured identity's public key in hex, or None."""
        if self._nostr_private_key is None:
            return None
        return self._nostr_private_key.public_key.hex()

    def close_subscription(self, name):
        """Remove a named subscription and close it on relays."""
        self._subscriptions = [s for s in self._subscriptions if s.name != name]
        self._subscription_ids.pop(name, None)
        if self.relay_manager is not None:
            try:
                self.relay_manager.close_subscription(name)
            except Exception as e:
                logger.warning("NostrManager: error closing subscription '%s': %s", name, e)

    def add_subscription(self, name, filters, callback=None, since=None, limit=None):
        """Add a generic subscription, reusing an existing one with the same name.

        Optional ``since`` and ``limit`` are applied to every Filter in the
        supplied Filters object that does not already set them. This lets the
        client fetch only recent events instead of the full relay history.

        If a subscription with the same name is already registered, the callback
        and filter window are refreshed. A new request is sent only when the
        subscription's identity (kinds, authors, event/pubkey refs, etc.)
        changes, not when only the time window or limit moves. The stored filter
        is used on the next reconnect or when the subscription is first
        published. This prevents activities from re-subscribing every time they
        resume.
        """
        if since is not None or limit is not None:
            for f in filters.data:
                if since is not None and f.since is None:
                    f.since = since
                if limit is not None and f.limit is None:
                    f.limit = limit

        existing = None
        for s in self._subscriptions:
            if s.name == name:
                existing = s
                break

        if existing is not None:
            if callback is not None:
                existing.callback = callback
            # ponytail: callers use stable names (dms, channel-<id>, dm-<pair>).
            # Re-publish only when the subscription identity changes, not when
            # only the time window or limit moves.
            identity_changed = not _filters_identity_equal(existing.filters, filters)
            existing.filters = filters
            if identity_changed and self.connected and self.relay_manager is not None:
                sub_id = self._subscription_ids.get(name)
                if sub_id is None:
                    sub_id = _make_subscription_id("mpos_sub_")
                    self._subscription_ids[name] = sub_id
                self._publish_subscription(existing, sub_id)
            return

        sub = NostrSubscription(name, filters, callback)
        self._subscriptions.append(sub)
        if self.connected and self.relay_manager is not None:
            sub_id = _make_subscription_id("mpos_sub_")
            self._subscription_ids[name] = sub_id
            self._publish_subscription(sub, sub_id)

    def _publish_subscription(self, sub, sub_id):
        self.relay_manager.add_subscription(sub_id, sub.filters)
        req = [ClientMessageType.REQUEST, sub_id]
        req.extend(sub.filters.to_json_array())
        self.relay_manager.publish_message(json.dumps(req))
        logger.info("NostrManager: subscribed to '%s' with filters %s",
            sub.name, sub.filters.to_json_array())

    def _send_subscriptions_to_relays(self, urls):
        """Re-send all active subscriptions to a specific set of relays.

        Used when a relay (re)connects after the initial broadcast, so the
        relay does not silently drop events.
        """
        if self.relay_manager is None or not urls:
            return
        for sub in self._subscriptions:
            sub_id = self._subscription_ids.get(sub.name)
            if sub_id is None:
                sub_id = _make_subscription_id("mpos_sub_")
                self._subscription_ids[sub.name] = sub_id
            self.relay_manager.add_subscription(sub_id, sub.filters)
            req = [ClientMessageType.REQUEST, sub_id]
            req.extend(sub.filters.to_json_array())
            req_json = json.dumps(req)
            for url in urls:
                relay = self.relay_manager.relays.get(url)
                if relay is not None and relay.connected:
                    relay.publish(req_json)
        if self._nwc_configured and self._nwc_sub_id:
            if self._nwc_filters is None:
                self._nwc_filters = self._build_nwc_filters()
            self.relay_manager.add_subscription(self._nwc_sub_id, self._nwc_filters)
            req = [ClientMessageType.REQUEST, self._nwc_sub_id]
            req.extend(self._nwc_filters.to_json_array())
            req_json = json.dumps(req)
            for url in urls:
                relay = self.relay_manager.relays.get(url)
                if relay is not None and relay.connected:
                    relay.publish(req_json)

    def configure_nwc(self, nwc_url):
        """Configure and start NWC subscriptions."""
        if self._nwc_nwc_url == nwc_url:
            # Same URL — config unchanged, but the main task may have been
            # torn down by a stop()/start() cycle in between (e.g.
            # NostrClientService.onDestroy). Without this, reconfiguring
            # with an identical URL after a manager restart would leave NWC
            # permanently dead: no main task, nothing polling.
            self._ensure_main_task()
            return

        relays, wallet_pubkey, secret, lud16 = self._parse_nwc_url(nwc_url)
        self._nwc_relays = relays
        self._nwc_wallet_pubkey = wallet_pubkey
        self._nwc_private_key = PrivateKey(bytes.fromhex(secret))
        self._nwc_lud16 = lud16
        self._nwc_nwc_url = nwc_url
        # A new connection starts on nip04 until its wallet says otherwise.
        self._nwc_encryption = "nip04"
        self._nwc_nip44_refused = False
        self._nwc_nip04_refused = False
        self._nwc_nip44_answered = False
        self._nwc_nip44_silent_polls = 0
        self._nwc_nip44_silent = False
        self._nwc_filters = None
        self._nwc_request_schemes = []
        self._nwc_conversation_key = None
        if nip44_conversation_key is not None:
            try:
                self._nwc_conversation_key = nip44_conversation_key(
                    self._nwc_private_key, wallet_pubkey)
            except Exception as e:
                logger.warning("NostrManager: NIP-44 key setup failed, using NIP-04: %s", e)
        cached = self._nwc_info.get(wallet_pubkey)
        if cached is not None:
            # A wallet seen before: its info event will not be delivered
            # again, so apply what it said last time.
            self._nwc_encryption = self._choose_nwc_encryption(cached[1])
            # Paired again: now the most recently used wallet.
            self._remember_nwc_info(wallet_pubkey, cached[0], cached[1])
        self._nwc_configured = True
        self._relays_dirty = True
        if self.relay_manager is not None:
            # Already running: send the new connection's subscription now.
            # _sync_relays only resubscribes when the relay set grows, so a
            # new secret or wallet on the same relays would otherwise keep
            # listening with the old key until a watchdog reconnect.
            if self._nwc_sub_id is None:
                self._nwc_sub_id = _make_subscription_id("micropython_nwc_")
            try:
                self._publish_nwc_subscription()
            except Exception as e:
                # The caller is the app's settings code: a relay that fails
                # here must not stop the new connection from being stored.
                # A reconnect sends the subscription again.
                logger.warning("NostrManager: could not send the NWC subscription: %s", e)
        self._ensure_main_task()

    def _parse_nwc_url(self, nwc_url):
        from mpos.util import urldecode
        if __debug__:
            logger.debug("Starting to parse NWC URL")
        try:
            if nwc_url.startswith('nostr+walletconnect://'):
                nwc_url = nwc_url[22:]
            elif nwc_url.startswith('nwc:'):
                nwc_url = nwc_url[4:]
            else:
                raise ValueError("Invalid NWC URL: missing 'nostr+walletconnect://' or 'nwc:' prefix")
            nwc_url = urldecode(nwc_url)
            parts = nwc_url.split('?')
            pubkey = parts[0]
            if len(pubkey) != 64 or not all(c in '0123456789abcdef' for c in pubkey):
                raise ValueError("Invalid NWC URL: pubkey must be 64 hex characters")
            relays = []
            lud16 = None
            secret = None
            if len(parts) > 1:
                params = parts[1].split('&')
                for param in params:
                    if param.startswith('relay='):
                        relay = param[6:]
                        relays.append(relay)
                    elif param.startswith('secret='):
                        secret = param[7:]
                    elif param.startswith('lud16='):
                        lud16 = param[6:]
            if not pubkey or not len(relays) > 0 or not secret:
                raise ValueError("Invalid NWC URL: missing required fields (pubkey, relay, or secret)")
            if len(secret) != 64 or not all(c in '0123456789abcdef' for c in secret):
                raise ValueError("Invalid NWC URL: secret must be 64 hex characters")
            if __debug__:
                logger.debug("Parsed NWC data - Relays: %s, lud16: %s", relays, lud16)
            return relays, pubkey, secret, lud16
        except Exception as e:
            raise RuntimeError(f"Exception parsing NWC URL: {e}")

    def _ensure_main_task(self):
        if self._main_task is not None:
            return
        self._main_task = TaskManager.create_task(self._run())

    async def _run(self):
        """Main event loop — manages relay connections, subscriptions, event routing, and NWC polling."""

        # Wait for NTP time sync before opening relay connections.
        if not TimeZone.time_is_set():
            try:
                from mpos.net.connectivity_manager import ConnectivityManager
                online = ConnectivityManager.is_online()
            except Exception as e:
                if __debug__:
                    logger.debug(
                        "NostrManager: cannot check connectivity, skipping time-sync wait: %s", e
                    )
                online = False

            if online:
                logger.info("NostrManager: waiting for NTP time sync...")
                while (
                    self.keep_running
                    and online
                    and not TimeZone.time_is_set()
                ):
                    await TaskManager.sleep_ms(1000)
                    try:
                        online = ConnectivityManager.is_online()
                    except Exception:
                        online = False

                if not self.keep_running or not online:
                    return
                logger.info("NostrManager: time synced, continuing initialization")

        self.relay_manager = RelayManager()

        # Add all configured relays
        for relay in self._default_relays:
            self.relay_manager.add_relay(relay)
        for relay in self._nwc_relays:
            self.relay_manager.add_relay(relay)

        if not self.relay_manager.relays:
            logger.warning("NostrManager: no relays configured, waiting...")
            while self.keep_running and not self._relays_configured:
                await TaskManager.sleep(0.5)
                if self._default_relays or self._nwc_relays:
                    self._relays_configured = True
            if not self.keep_running:
                return
            for relay in self._default_relays:
                self.relay_manager.add_relay(relay)
            for relay in self._nwc_relays:
                self.relay_manager.add_relay(relay)
            if not self.relay_manager.relays:
                logger.warning("NostrManager: still no relays after wait, exiting")
                return

        await self.relay_manager.open_connections({"cert_reqs": ssl.CERT_NONE})
        self.connected = False
        nrconnected = 0

        # Wait for at least one *actually* connected relay. On ESP32 the first
        # SSL handshake often fails and is retried, so counting errored relays
        # as connected makes us broadcast subscriptions while disconnected.
        for _ in range(300):
            await TaskManager.sleep(0.1)
            nrconnected = self.relay_manager.connected_relays()
            if nrconnected > 0 or not self.keep_running:
                break

        if nrconnected == 0:
            msg = "Could not connect to any Nostr relay."
            logger.info("NostrManager: %s", msg)
            if self._error_cb:
                self._error_cb(msg)
            try:
                await self.relay_manager.close_connections()
            except Exception as e:
                logger.warning("NostrManager: error closing connections: %s", e)
            # Reset lifecycle state so start() can be retried when we come
            # back online.
            self.connected = False
            self._main_task = None
            self.keep_running = False
            return

        if not self.keep_running:
            return

        connected, disconnected = self.relay_manager.connection_summary()
        logger.info("NostrManager: %s relay(s) connected", nrconnected)
        logger.info("NostrManager: connected relays: %s", connected)
        if disconnected:
            logger.info("NostrManager: disconnected relays: %s", disconnected)
        self.connected = True

        # Set up generic subscriptions
        self._subscription_ids = {}
        for sub in self._subscriptions:
            sub_id = _make_subscription_id("mpos_sub_")
            self._subscription_ids[sub.name] = sub_id
            self._publish_subscription(sub, sub_id)

        # Set up NWC subscription
        if self._nwc_configured:
            self._nwc_sub_id = _make_subscription_id("micropython_nwc_")
            # A new relay session: replies to the previous one's requests are
            # matched by "e" tag only (and then ignored as stale).
            self._nwc_request_schemes = []
            self._nwc_filters = self._build_nwc_filters()
            self.relay_manager.add_subscription(self._nwc_sub_id, self._nwc_filters)
            req = [ClientMessageType.REQUEST, self._nwc_sub_id]
            req.extend(self._nwc_filters.to_json_array())
            self.relay_manager.publish_message(json.dumps(req))
            logger.info("NostrManager: subscribed to NWC responses")
            if self._nwc_lud16 and "@" in self._nwc_lud16:
                # Don't use permissive ensure_lightning_prefix, only allow LUD-16
                self._handle_nwc_static_receive_code((self._nwc_lud16))

        self._relay_connected_state = {
            url: relay.connected for url, relay in self.relay_manager.relays.items()
        }

        if self._relay_list_pending:
            try:
                self.publish_relay_list()
            except Exception as e:
                logger.error("NostrManager: relay list publish error: %s", e)

        self._last_nwc_poll = time.time() - self.NWC_POLL_SECONDS
        if self._nwc_configured and self._nwc_info.get(self._nwc_wallet_pubkey) is None:
            # Nothing known about this wallet yet: its info event, asked for
            # above, says which encryption it speaks. Give it a few seconds
            # to arrive, so the first poll does not go out as nip04 and then
            # again as nip44_v2. _process_nwc_info polls as soon as it is in.
            self._nwc_awaiting_info = True
            self._last_nwc_poll += self.NWC_INFO_WAIT_SECONDS

        # Main processing loop
        while self.keep_running:
            await TaskManager.sleep(0.1)

            if not self.keep_running:
                break

            if self._relays_dirty:
                try:
                    await self._sync_relays()
                except Exception as e:
                    logger.error("NostrManager: relay sync error: %s", e)
                    import sys
                    sys.print_exception(e)

            # Detect relays that (re)connected after the initial open and
            # re-send subscriptions. On ESP32 the websocket often reconnects
            # after the first SSL error, and subscriptions sent earlier while
            # disconnected are dropped by the relay.
            if self.relay_manager is not None:
                for url, relay in self.relay_manager.relays.items():
                    was = self._relay_connected_state.get(url, False)
                    if relay.connected and not was:
                        self._send_subscriptions_to_relays([url])
                    self._relay_connected_state[url] = relay.connected

            now = time.time()

            # --- Periodic NWC polling ---
            if self._nwc_configured and now - self._last_nwc_poll >= self.NWC_POLL_SECONDS:
                self._last_nwc_poll = now
                self._nwc_awaiting_info = False
                repoll = self._nwc_repoll
                self._start_nwc_poll(now)

                # An immediate re-poll after an encryption switch follows an
                # event from the wallet, so it is not a sign of a silent relay.
                if not repoll:
                    if self._polls_since_last_event >= self.RELAY_SILENT_RECONNECT_THRESHOLD:
                        await self._reconnect_relay()
                        if not self.keep_running:
                            break

                    self._polls_since_last_event += 1

                try:
                    self._nwc_before_poll()
                except Exception as e:
                    logger.warning("NostrManager: NIP-44 silence check error: %s", e)

                try:
                    self.nwc_fetch_balance()
                except Exception as e:
                    logger.warning("NostrManager: fetch_balance error: %s", e)

                try:
                    self.nwc_fetch_payments()
                except Exception as e:
                    logger.warning("NostrManager: fetch_payments error: %s", e)

            # --- Process incoming events ---
            try:
                if self.relay_manager.message_pool.has_events():
                    event_msg = self.relay_manager.message_pool.get_event()
                    event = event_msg.event
                    logger.info("NostrManager: received event kind=%s from %s via %s",
                        event.kind, event.public_key[:16], event_msg.url)

                    try:
                        self._process_event(event, relay_url=event_msg.url)
                    except Exception as e:
                        logger.error("NostrManager: error processing event: %s", e)
                        import sys
                        sys.print_exception(e)

                if self.relay_manager.message_pool.has_notices():
                    notice = self.relay_manager.message_pool.get_notice()
                    logger.warning("NostrManager: relay notice: %s", notice)
                    if notice and hasattr(notice, 'content') and self._error_cb:
                        self._error_cb("Relay: {}".format(notice.content))

                if self.relay_manager.message_pool.has_closed_messages():
                    closed = self.relay_manager.message_pool.get_closed_message()
                    if __debug__:
                        logger.debug(
                            "NostrManager: CLOSED from %s sub=%s reason=%s",
                            closed.url,
                            closed.subscription_id[:16],
                            closed.reason,
                        )

                if self.relay_manager.message_pool.has_ok_messages():
                    ok = self.relay_manager.message_pool.get_ok_message()
                    if __debug__:
                        logger.debug(
                            "NostrManager: OK from %s event=%s status=%s message=%s",
                            ok.url,
                            ok.event_id[:16],
                            ok.status,
                            ok.message,
                        )
            except Exception as e:
                logger.error("NostrManager: message poll error: %s", e)
                import sys
                sys.print_exception(e)
                await TaskManager.sleep(1)

    def _decrypt_nip17_gift_wrap(self, event):
        """Unwrap a kind 1059/21059 gift-wrap into a kind 14 rumor event."""
        if decrypt_gift_wrap_to_rumor is None or self._nostr_private_key is None:
            return None
        try:
            rumor = decrypt_gift_wrap_to_rumor(event, self._nostr_private_key)
            if not rumor:
                return None
            return Event(
                content=rumor.get("content", ""),
                public_key=rumor.get("pubkey", ""),
                created_at=rumor.get("created_at", event.created_at),
                kind=rumor.get("kind", KIND_NIP17_CHAT),
                tags=rumor.get("tags", []),
                signature=None,
            )
        except Exception as e:
            logger.warning(
                "Failed to unwrap gift-wrap event %s: %s",
                getattr(event, "id", "?"),
                e,
            )
            return None

    def _process_event(self, event, relay_url=None):
        """Route a single event to all relevant handlers."""

        # NWC events are private and handled separately.
        if event.kind in NWC_REPLY_KINDS and self._nwc_configured:
            if event.public_key != self._nwc_wallet_pubkey:
                # The NWC subscription asks for the wallet's events only, so
                # a relay should never deliver this. Not from the wallet of
                # this connection: do not show it as a balance or payment
                # (a NIP-04 payload decrypts with its sender's key) and do
                # not let it switch the encryption.
                logger.warning("NostrManager: ignoring NWC event kind=%s from %s, not the wallet",
                    event.kind, str(event.public_key)[:16])
                return
            self._process_nwc_event(event)
            return
        if (event.kind == KIND_NWC_INFO and self._nwc_configured
                and event.public_key == self._nwc_wallet_pubkey):
            self._process_nwc_info(event)
            return

        if event.kind in NIP17_KINDS or event.kind in (KIND_RELAY_LIST, KIND_DM_RELAY_LIST):
            logger.info(
                "NostrManager: received %s (kind=%s) from %s via %s",
                get_kind_name(event.kind), event.kind, event.public_key[:16], relay_url
            )

        if event.kind in (KIND_NIP17_GIFT_WRAP, KIND_NIP17_GIFT_WRAP_EPHEMERAL):
            wrap_id = event.id  # hashed on every read of a relay event
            if self._is_known_event_id(wrap_id):
                if __debug__:
                    logger.debug("NostrManager: gift wrap %s already stored, not unwrapping",
                                 wrap_id[:16])
                return
            decrypted_event = self._decrypt_nip17_gift_wrap(event)
            if decrypted_event is None:
                logger.warning(
                    "NostrManager: failed to unwrap NIP-17 message from %s via %s",
                    event.public_key[:16], relay_url
                )
                return
            # Preserve the original gift-wrap id so the same message deduplicates.
            # Event.id is a computed property; assign an instance attribute to
            # shadow it for downstream code that reads event.id.
            decrypted_event.id = wrap_id
            event = decrypted_event
            # Only the size: the content is end-to-end encrypted chat.
            logger.info(
                "NostrManager: unwrapped NIP-17 message from %s (%s chars)",
                event.public_key[:16], len(event.content or "")
            )

        # Build the shared wrapper once; decrypt DMs if a private key is set.
        nostr_event = NostrEvent(event, self._nostr_private_key)

        if event.kind in (4, KIND_NIP17_CHAT):
            logger.info(
                "NostrManager: private message (kind %s) from %s via %s",
                event.kind, event.public_key[:16], relay_url
            )

        # Route by kind to registered callbacks
        if event.kind in self._event_handlers:
            for cb in self._event_handlers[event.kind]:
                try:
                    cb(nostr_event)
                except Exception as e:
                    logger.error("NostrManager: event handler error: %s", e)

        # Store in events list for NostrApp
        self.events.append(nostr_event)
        if len(self.events) > self.EVENTS_TO_SHOW:
            self.events = self.events[-self.EVENTS_TO_SHOW:]

        # Per-subscription callbacks
        for sub in self._subscriptions:
            try:
                if sub.callback and sub.filters.match(event):
                    sub.callback(nostr_event)
            except Exception as e:
                logger.error("NostrManager: subscription callback error: %s", e)

        # Post-event background handlers (e.g. persistence) run after UI handlers.
        if event.kind in self._post_event_handlers:
            for cb in self._post_event_handlers[event.kind]:
                try:
                    cb(nostr_event)
                except Exception as e:
                    logger.error("NostrManager: post-event handler error: %s", e)

        if self._events_updated_cb:
            try:
                self._events_updated_cb()
            except Exception as e:
                logger.error("NostrManager: events_updated callback error: %s", e)

    def _process_nwc_event(self, event):
        """Decrypt and process an NWC response/notification event."""
        # Any event on the NWC subscription is wallet-service activity, even
        # one we cannot decrypt or do not understand: the relay delivered it,
        # so reconnecting the relay cannot help. Reset the silence watchdog
        # here, before decryption, instead of only on usable results.
        if self._polls_since_last_event > 0:
            if __debug__:
                logger.debug("NostrManager: NWC watchdog counter reset (event kind=%s)", getattr(event, "kind", "?"))
        self._polls_since_last_event = 0
        self._nwc_nip44_silent_polls = 0
        # Close the request this reply answers before decrypting, so a reply
        # that fails to decrypt or parse does not leave it open.
        if getattr(event, "kind", None) == KIND_NWC_RESPONSE:
            answered = self._nwc_take_request_scheme(event)
        else:
            answered = None
        try:
            decrypted = self._nwc_decrypt(event)
            if __debug__:
                logger.debug("NostrManager: decrypted NWC: %s", decrypted)
            response = json.loads(decrypted)

            error = response.get("error")
            if error:
                # NIP-47 error reply, e.g. UNAUTHORIZED when the wallet
                # service has retired the connection. Without this branch the
                # error was silently discarded and the UI sat on
                # "Connecting..." forever, indistinguishable from a dead
                # relay. An error reply IS wallet-service activity, so also
                # reset the silence watchdog: reconnecting can't fix an
                # unauthorized connection, and tearing down a relay that is
                # answering only masks the real problem.
                self._polls_since_last_event = 0
                if (error.get("code") == "UNSUPPORTED_ENCRYPTION"
                        and self._handle_nwc_unsupported_encryption(answered)):
                    return
                msg = "NWC {}: {} ({})".format(
                    response.get("result_type") or "request",
                    error.get("message") or "unknown error",
                    error.get("code") or "?",
                )
                logger.warning("NostrManager: %s", msg)
                # Dedupe on the error itself (code + message), NOT the full
                # msg: get_balance and list_transactions errors alternate
                # every poll, and a same-as-last check on the full string
                # would forward every single reply.
                dedupe_key = (error.get("code"), error.get("message"))
                if self._error_cb and dedupe_key != self._last_nwc_error:
                    self._last_nwc_error = dedupe_key
                    self._error_cb(msg)
                return

            result = response.get("result")
            if result:
                self._last_nwc_error = None
                if result.get("balance") is not None:
                    new_balance = _msat_to_sats(result["balance"])
                    logger.info("NostrManager: NWC balance: %s", new_balance)
                    if self._polls_since_last_event > 0:
                        if __debug__:
                            logger.debug("NostrManager: NWC watchdog counter reset (balance)")
                    self._polls_since_last_event = 0
                    if self._nwc_balance_cb:
                        self._nwc_balance_cb(new_balance)

                elif result.get("transactions") is not None:
                    logger.info("NostrManager: NWC transactions received")
                    if self._polls_since_last_event > 0:
                        if __debug__:
                            logger.debug("NostrManager: NWC watchdog counter reset (transactions)")
                    self._polls_since_last_event = 0
                    if self._nwc_payments_cb:
                        self._nwc_payments_cb(result["transactions"])

            notification = response.get("notification")
            if notification:
                if self._nwc_notification_cb:
                    self._nwc_notification_cb(notification)

        except Exception as e:
            logger.error("NostrManager: NWC event processing error: %s", e)
            import sys
            sys.print_exception(e)

    def _nwc_decrypt(self, event):
        """Decrypt an NWC reply in whichever scheme the wallet used.

        A NIP-04 payload always carries "?iv="; NIP-44 payloads are plain
        base64 and never do. Replies to requests sent before a switch of
        encryption mode can still arrive, so decide per event, not per mode.
        """
        content = event.content or ""
        ck = getattr(self, "_nwc_conversation_key", None)
        if ck is not None and nip44_decrypt is not None and "?iv=" not in content:
            text = nip44_decrypt(content, ck)
            # The wallet speaks NIP-44 on this connection.
            self._nwc_nip44_answered = True
            return text
        return self._nwc_private_key.decrypt_message(content, event.public_key)

    def _handle_nwc_unsupported_encryption(self, scheme):
        """Deal with an UNSUPPORTED_ENCRYPTION error reply.

        `scheme` is the encryption of the request the reply answers, or None
        if unknown. Returns True when the error is handled here and must not
        reach the error callback. The scheme that counts is that of the
        request, not the current mode: the first poll of a connection goes
        out as nip04 before the info event arrives, and every poll sends two
        requests, so replies to an older scheme still arrive after a switch.
        """
        current = getattr(self, "_nwc_encryption", "nip04")
        if scheme == "stale":
            return True
        if scheme is None:
            scheme = current
        if scheme == "nip44_v2":
            if current == "nip44_v2":
                # The wallet advertised nip44_v2 but refused it: go back to
                # nip04 for good on this connection and ask again.
                logger.warning("NostrManager: wallet refused NIP-44, falling back to NIP-04")
                self._nwc_nip44_refused = True
                self._set_nwc_encryption("nip04")
            return True
        if scheme != current:
            # A nip04 request sent before the switch to nip44_v2; the same
            # request has already gone out again in nip44_v2.
            return True
        # The wallet refused nip04 while this connection was on it (the
        # slow-core case in _choose_nwc_encryption, or before its info event
        # arrived). Try nip44_v2 unless the info event rules it out; with
        # nothing left to try, report the error.
        if not getattr(self, "_nwc_nip04_refused", False):
            logger.warning("NostrManager: wallet refused NIP-04")
            self._nwc_nip04_refused = True
        info = getattr(self, "_nwc_info", {}).get(self._nwc_wallet_pubkey)
        if info is not None and "nip44_v2" not in info[1]:
            return False
        if self._nwc_nip44_usable():
            self._set_nwc_encryption("nip44_v2")
            return True
        return False

    def _nwc_nip44_usable(self):
        return (getattr(self, "_nwc_conversation_key", None) is not None
                and nip44_encrypt is not None
                and not getattr(self, "_nwc_nip44_refused", False))

    def _nwc_take_request_scheme(self, event):
        """Encryption of the request an NWC reply answers.

        The request is matched by the reply's "e" tag. NIP-47 only says a
        reply SHOULD carry it; without one the reply is taken to answer the
        oldest request still open, as wallets answer in order; a reply the
        wallet wrote before the current poll went out answers the latest
        earlier poll instead. Either way the request is then no longer open.
        Returns "stale" for a reply whose
        "e" tag names no open request of ours (a relay replaying an earlier
        session's reply), and for an untagged reply written before the
        current poll went out when no earlier request is open. Returns None
        when nothing is known.
        """
        sent = getattr(self, "_nwc_request_schemes", None) or []
        for tag in getattr(event, "tags", None) or []:
            if len(tag) >= 2 and tag[0] == "e":
                for i in range(len(sent)):
                    if sent[i][0] == tag[1]:
                        return sent.pop(i)[1]
                return "stale"
        current_poll = getattr(self, "_nwc_poll_number", 0)
        # A reply processed late (the loop was busy, or the relay slow) may
        # arrive after the next poll went out. Its created_at, set by the
        # wallet when it answered, tells it apart: older than the current
        # poll (allowing for clock skew) means it answers an earlier one.
        # With our clock not yet set, created_at is always newer and this
        # is skipped.
        created_at = getattr(event, "created_at", None) or 0
        sent_unix = getattr(self, "_nwc_poll_sent_unix", 0)
        if sent_unix and created_at and created_at < sent_unix - self.NWC_CLOCK_SKEW_SECONDS:
            earlier = [r[2] for r in sent if r[3] and r[2] < current_poll]
            if not earlier:
                # Written before the current poll and nothing older is open:
                # it answers no request of this session (a relay replaying
                # an earlier session's reply). Treating it as an answer to
                # the current poll would let an old refusal switch the
                # encryption for good.
                return "stale"
            latest = max(earlier)
            for i in range(len(sent)):
                if sent[i][3] and sent[i][2] == latest:
                    return sent.pop(i)[1]
        # A request that is never answered (its relay was down, or dropped
        # it) must not shift the order for good: skip requests the wallet's
        # relay did not get, and those of earlier scheduled polls, whose
        # replies are NWC_POLL_SECONDS overdue. Poll numbers, not our clock
        # at processing time, so a reply processed late but written for the
        # current poll still finds its own request.
        while sent and (not sent[0][3] or sent[0][2] < current_poll):
            sent.pop(0)
        if sent:
            return sent.pop(0)[1]
        return None

    def _remember_nwc_request(self, request_id, scheme):
        # Whether the wallet's relay was connected decides only the matching
        # of untagged replies: a reply tagged with this id still finds it
        # (another spelling of the same relay may have carried it).
        self._nwc_request_schemes.append(
            (request_id, scheme, getattr(self, "_nwc_poll_number", 0),
             self._nwc_relay_connected()))
        if len(self._nwc_request_schemes) > 16:
            self._nwc_request_schemes.pop(0)

    def _nwc_relay_connected(self):
        """False only when the relay pool holds the NWC relays and none of
        them is connected (publish_message skips disconnected relays)."""
        relays = getattr(self.relay_manager, "relays", None)
        if not relays:
            return True
        known = False
        for url in self._nwc_relays or []:
            relay = relays.get(url)
            if relay is not None:
                known = True
                if relay.connected:
                    return True
        return not known

    def _choose_nwc_encryption(self, schemes):
        # With the slow pure-Python ChaCha20 (older firmware) a transaction
        # list takes seconds to decrypt and blocks the UI, so stay on nip04
        # there until the wallet actually refuses it. Wallets that list only
        # nip44_v2 may still answer nip04 (Rizful did in November 2026).
        # After the silent-NIP-44 fallback (_nwc_before_poll) the
        # same holds: nip04, unless the wallet refuses it.
        if ("nip44_v2" in schemes and self._nwc_nip44_usable()
                and ((NIP44_FAST and not self._nwc_nip44_silent)
                     or getattr(self, "_nwc_nip04_refused", False))):
            return "nip44_v2"
        return "nip04"

    def _nwc_before_poll(self):
        """Go back to nip04 when the wallet never answers NIP-44.

        Called before each poll. A wallet that lists nip44_v2 and
        then cannot read our NIP-44 requests sends no reply at all, not even
        UNSUPPORTED_ENCRYPTION, and the connection would stay silent for
        good. So after NWC_NIP44_SILENT_POLLS polls in a row without any
        event from the wallet, on a connection where no NIP-44 reply ever
        arrived, try nip04, which is what every connection used before
        NIP-44 support. Polls sent while the wallet's relay was down do not
        count. A wallet that then refuses nip04 gets nip44_v2 back (see
        _handle_nwc_unsupported_encryption).
        """
        if (self._nwc_encryption != "nip44_v2" or self._nwc_nip44_answered
                or getattr(self, "_nwc_nip04_refused", False)):
            self._nwc_nip44_silent_polls = 0
            return
        if self._nwc_nip44_silent_polls >= self.NWC_NIP44_SILENT_POLLS:
            logger.warning("NostrManager: no reply to %s NIP-44 polls, trying NIP-04",
                self._nwc_nip44_silent_polls)
            self._nwc_nip44_silent = True
            self._nwc_nip44_silent_polls = 0
            self._set_nwc_encryption("nip04", poll_now=False)
            return
        if self._nwc_relay_connected():
            self._nwc_nip44_silent_polls += 1

    def _process_nwc_info(self, event):
        """Pick the NWC encryption from the wallet's info event (kind 13194).

        NIP-47: an "encryption" tag lists the schemes the wallet supports,
        space separated; without the tag the wallet only speaks nip04.
        Each relay returns its own latest copy of this replaceable event, so
        an older copy arriving after a newer one is ignored.
        """
        created_at = getattr(event, "created_at", None) or 0
        wallet = self._nwc_wallet_pubkey
        # The relay delivered an event from the wallet: not a silent relay.
        self._polls_since_last_event = 0
        cached = self._nwc_info.get(wallet)
        if cached is not None and created_at < cached[0]:
            if __debug__:
                logger.debug("NostrManager: ignoring older NWC info event (%s)", created_at)
            return
        schemes = []
        for tag in event.tags or []:
            if len(tag) >= 2 and tag[0] == "encryption":
                schemes = str(tag[1]).split()
                break
        self._remember_nwc_info(wallet, created_at, schemes)
        wanted = self._choose_nwc_encryption(schemes)
        if wanted != self._nwc_encryption:
            logger.info("NostrManager: NWC wallet supports %s, using %s", schemes or ["nip04"], wanted)
            self._set_nwc_encryption(wanted, reason="info")
        elif self._nwc_awaiting_info:
            # The first poll was waiting for this event: send it now.
            self._last_nwc_poll = time.time() - self.NWC_POLL_SECONDS
        self._nwc_awaiting_info = False

    def _remember_nwc_info(self, wallet, created_at, schemes):
        """Store a wallet's info, mark it most recently used and drop the
        least recently used wallet beyond 4."""
        order = getattr(self, "_nwc_info_order", None)
        if order is None:
            order = self._nwc_info_order = []
        if wallet in order:
            order.remove(wallet)
        order.append(wallet)
        self._nwc_info[wallet] = (created_at, schemes)
        while len(order) > 4:
            self._nwc_info.pop(order.pop(0), None)

    def _start_nwc_poll(self, now):
        """Number the poll about to go out (see _nwc_take_request_scheme).

        A re-poll after a refusal keeps the poll's number: the other request
        of that poll may still be answered late. One after an info event does
        too, unless that poll went out longer ago than a wallet takes to
        answer. A new number also records when the poll went out, on both
        clocks.
        """
        if not self._nwc_repoll or (
                self._nwc_repoll == "info"
                and now - self._nwc_poll_sent_at > self.NWC_REPLY_WINDOW_SECONDS):
            self._nwc_poll_number += 1
            self._nwc_poll_sent_at = now
            self._nwc_poll_sent_unix = Event.epoch_seconds()
        self._nwc_repoll = False

    def _set_nwc_encryption(self, mode, poll_now=True, reason="reply"):
        """Switch NWC encryption, resubscribe for the matching notification
        kind and, by default, poll again straight away in the new mode."""
        self._nwc_encryption = mode
        self._nwc_filters = None
        if self.relay_manager is not None and self._nwc_sub_id:
            self._publish_nwc_subscription()
        if poll_now:
            self._last_nwc_poll = time.time() - self.NWC_POLL_SECONDS
            self._nwc_repoll = reason

    def _build_nwc_filters(self):
        """NWC subscription: replies and notifications for this connection,
        plus the wallet's info event to learn which encryption it speaks."""
        if self._nwc_encryption == "nip44_v2":
            notification_kind = KIND_NWC_NOTIFICATION_NIP44
        else:
            notification_kind = KIND_NWC_NOTIFICATION_NIP04
        return Filters([
            Filter(
                kinds=[KIND_NWC_RESPONSE, notification_kind],
                authors=[self._nwc_wallet_pubkey],
                pubkey_refs=[self._nwc_private_key.public_key.hex()],
            ),
            Filter(
                kinds=[KIND_NWC_INFO],
                authors=[self._nwc_wallet_pubkey],
                limit=1,
            ),
        ])

    def _publish_nwc_subscription(self):
        """(Re)send the NWC subscription to every connected relay."""
        if self._nwc_filters is None:
            self._nwc_filters = self._build_nwc_filters()
        self.relay_manager.add_subscription(self._nwc_sub_id, self._nwc_filters)
        self.relay_manager.publish_message(json.dumps(
            [ClientMessageType.REQUEST, self._nwc_sub_id] + self._nwc_filters.to_json_array()))

    def _publish_nwc_request(self, request):
        """Encrypt, sign and publish an NWC request (kind 23194)."""
        content = json.dumps(request)
        if self._nwc_encryption == "nip44_v2":
            if self.relay_manager is None:
                raise RuntimeError("Relay manager is not ready yet")
            dm = EncryptedDirectMessage(
                recipient_pubkey=self._nwc_wallet_pubkey,
                cleartext_content=content,
                kind=KIND_NWC_REQUEST,
            )
            try:
                # Setting content first stops sign_event() from NIP-04
                # encrypting it.
                dm.content = nip44_encrypt(content, self._nwc_conversation_key)
            except MemoryError as e:
                # Short of memory this once: send this request as NIP-04 and
                # stay on NIP-44 for the next one.
                logger.warning("NostrManager: NIP-44 encryption ran out of memory, sending this request as NIP-04: %s", e)
            except Exception as e:
                # Any other failure means NIP-44 is broken on this build:
                # never let that stop NWC.
                logger.warning("NostrManager: NIP-44 encryption failed, using NIP-04: %s", e)
                self._nwc_nip44_refused = True
                self._set_nwc_encryption("nip04", poll_now=False)
            else:
                dm.tags.append(["encryption", "nip44_v2"])
                self._nwc_private_key.sign_event(dm)
                self.relay_manager.publish_event(dm)
                self._remember_nwc_request(dm.id, "nip44_v2")
                return dm.id
        request_id = self._publish_signed_dm(
            self._nwc_private_key,
            self._nwc_wallet_pubkey,
            content,
            kind=KIND_NWC_REQUEST,
        )
        self._remember_nwc_request(request_id, "nip04")
        return request_id

    def _handle_nwc_static_receive_code(self, lud16):
        if self._nwc_notification_cb:
            self._nwc_notification_cb({"static_receive_code": lud16})

    async def _reconnect_relay(self):
        """Watchdog reconnect: close, wait, reopen, re-subscribe."""
        logger.warning("NostrManager: watchdog reconnecting relay (silent for %s polls)",
            self._polls_since_last_event)
        old_manager = self.relay_manager
        try:
            await old_manager.close_connections()
        except Exception as e:
            logger.warning("NostrManager: close during reconnect failed: %s", e)

        # close_connections() can fail part-way (it is best-effort per relay),
        # leaving websocket tasks alive. Make sure none survive the swap: a
        # surviving task keeps delivering into its relay's bound pool.
        old_relays = getattr(old_manager, 'relays', {}) or {}
        for relay in old_relays.values():
            task = getattr(relay, 'task', None)
            if task is not None:
                try:
                    task.cancel()
                except Exception:
                    pass

        await TaskManager.sleep(2)

        old_relay_urls = list(old_relays.keys())
        self.relay_manager = RelayManager()
        # Keep the ONE message pool for the lifetime of the manager: the
        # consumer loop polls self.relay_manager.message_pool, and every Relay
        # binds the pool it was given at add_relay() time. A fresh pool here
        # would split-brain the receive path — anything still delivered by a
        # not-yet-dead old websocket lands in the old pool that nobody reads.
        self.relay_manager.message_pool = old_manager.message_pool
        self._relay_connected_state = {}
        for url in old_relay_urls:
            self.relay_manager.add_relay(url)

        try:
            await self.relay_manager.open_connections({"cert_reqs": ssl.CERT_NONE})
        except Exception as e:
            logger.warning("NostrManager: open_connections during reconnect failed: %s", e)

        for _ in range(50):
            await TaskManager.sleep(0.1)
            if not self.keep_running:
                return
            if self.relay_manager.connected_relays() > 0:
                break

        connected = [url for url, relay in self.relay_manager.relays.items() if relay.connected]
        self._subscription_ids = {}
        if connected:
            self._send_subscriptions_to_relays(connected)
        self._relay_connected_state = {
            url: relay.connected for url, relay in self.relay_manager.relays.items()
        }

        self._polls_since_last_event = 0

    async def _sync_relays(self):
        """Hot-add relays configured after the manager started.

        Existing relays stay connected; new ones are opened and all current
        subscriptions are re-published so the new relays receive them too.
        """
        self._relays_dirty = False
        if self.relay_manager is None:
            return

        new_urls = []
        existing = set(self.relay_manager.relays.keys())
        for url in self._default_relays + self._nwc_relays:
            if url and url not in existing:
                self.relay_manager.add_relay(url)
                new_urls.append(url)
        if not new_urls:
            return

        logger.info("NostrManager: adding new relays: %s", new_urls)
        await self.relay_manager.open_connections({"cert_reqs": ssl.CERT_NONE})

        new_relays = [self.relay_manager.relays[url] for url in new_urls]
        for _ in range(300):
            await TaskManager.sleep(0.1)
            if not self.keep_running:
                return
            if all(r.connected or r.error_counter > 0 for r in new_relays):
                break

        # Re-publish existing subscriptions so the new relays receive them.
        for sub in self._subscriptions:
            sub_id = self._subscription_ids.get(sub.name)
            if sub_id is None:
                sub_id = _make_subscription_id("mpos_sub_")
                self._subscription_ids[sub.name] = sub_id
            self._publish_subscription(sub, sub_id)

        if self._nwc_configured and self._nwc_sub_id:
            self._publish_nwc_subscription()

        self._relay_connected_state.update({
            url: relay.connected for url, relay in self.relay_manager.relays.items()
        })

        if self._relay_list_pending:
            try:
                self.publish_relay_list()
            except Exception as e:
                logger.error("NostrManager: relay list publish error: %s", e)

    # --- NWC request methods ---

    def nwc_fetch_balance(self):
        if not self._nwc_configured:
            return
        balance_request = {"method": "get_balance", "params": {}}
        self._publish_nwc_request(balance_request)

    def nwc_fetch_payments(self):
        if not self._nwc_configured:
            return
        list_transactions = {
            "method": "list_transactions",
            "params": {"limit": self._nwc_list_limit}
        }
        self._publish_nwc_request(list_transactions)


class NostrClientService(Service):
    """Generic boot-time starter for the shared NostrManager.

    This service intentionally does no app-specific setup: no shared
    preferences, no default relays, no persistence. Apps that need a
    particular relay set or behavior should provide their own boot service
    and call NostrManager's configuration methods directly.
    """

    def onStart(self, intent):
        if __debug__:
            logger.debug("NostrClientService: starting NostrManager")
        NostrManager.get_instance().start()

    def onDestroy(self):
        if __debug__:
            logger.debug("NostrClientService: stopping NostrManager")
        NostrManager.get_instance().stop()
