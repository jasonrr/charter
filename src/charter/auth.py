"""Caller identity + verb-prefix authorization for Charter.

Keys are a JSON map of sha256(key) -> {name, interface, allow}. The map key is
stored prefixed "sha256:<hexdigest>" (see example_keys.json) — populate the
secret with that prefix or lookups silently miss. The sha256 is a lookup index,
not a security boundary; keys are >=256-bit random.

The map is read LIVE from Secret Manager (`charter-keys` by default) and cached
for TTL_SECONDS, so add/rotate/revoke takes effect within the TTL with no redeploy.
`reload()` (exposed via the admin.reload_keys verb) forces an immediate refresh.
The CHARTER_KEYS env var is a cold-start fallback if Secret Manager is briefly
unreachable at boot. Loader and fail-closed handling live in charter.secret_map,
shared with the grants map.
"""
import hashlib
import logging
import re
from fnmatch import fnmatchcase

from charter.secret_map import SecretMap, allow_list
from charter.actor_auth import actor_email
from charter.grants import grants_for
from charter.settings import get_settings

_MAP = SecretMap("charter keys", "keys_secret_name", "charter_keys", "keys")


def _keys():
    """The cached key map (see charter.secret_map for TTL, fallback, fail-closed)."""
    return _MAP.get()


def reload():
    """Force the next _keys() to re-fetch from Secret Manager (post-rotation)."""
    _MAP.reload()


def identify(request):
    """Return the caller record for a valid X-API-Key, else None.

    Fails closed on a malformed key record rather than raising. This call sits
    outside bridge()'s try block, so a raw rec["allow"] on a hand-edited secret
    was a bare 500 -- no audit row, no request_id -- on every request bearing
    that key. Validation is secret_map.allow_list, the same one grants.py uses:
    the two maps have the same record shape, and a second copy of the rules is
    how they diverged in the first place.
    """
    raw = request.headers.get("X-API-Key", "")
    if not raw:
        return None
    digest = "sha256:" + hashlib.sha256(raw.encode("utf-8")).hexdigest()
    rec = _keys().get(digest)
    if rec is None:
        return None
    # The digest, not the key: it is the map key the operator would grep for,
    # and it is already a hash of the credential.
    allow = allow_list(rec, "charter keys", digest)
    if allow is None:
        return None
    name = rec.get("name")
    if not isinstance(name, str) or not name:
        logging.error("charter keys: entry %s has no usable name -- fail-closed",
                      digest)
        return None
    on_behalf = rec.get("on_behalf")
    on_behalf_allow = (None if on_behalf is None
                       else allow_list(on_behalf, "charter keys on_behalf", digest))
    return {"name": name, "interface": rec.get("interface", "unknown"),
            "allow": allow,           # already a copy; see secret_map.allow_list
            "require_actor": bool(rec.get("require_actor")),
            "on_behalf_allow": on_behalf_allow}


def allowed(caller, verb):
    """True if the caller's allow-list grants this verb.

    Patterns are fnmatch globs, matched case-sensitively. A trailing-dot pattern
    is back-compat shorthand for a prefix: "sync." behaves as "sync.*". "*" grants
    everything; an exact name (no glob chars) matches only itself. Like AWS IAM, a
    "*" spans dots — so "content.*" grants all of content including publish, and a
    draft-only grant must be written "content.*.draft*" (anchored by the literal
    ".draft", which no publish verb contains). When the caller record carries
    "also" (a second allow-list), the verb must match both lists.
    """
    def _match(p):
        if p.endswith("."):
            p += "*"
        return fnmatchcase(verb, p)

    def _granted(allow):
        # Fail closed on a malformed allow-list rather than matching through it. Both
        # maps are hand-edited secrets: a JSON string would match per-character (any
        # "*" grants everything) and a non-string element raises out of _match --
        # this call sits outside bridge()'s try block, so that is a bare 500.
        if not isinstance(allow, list) or not all(isinstance(p, str) for p in allow):
            logging.error("charter auth: malformed allow-list for %s -- fail-closed",
                          caller.get("name"))
            return False
        return any(_match(p) for p in allow)

    if not _granted(caller["allow"]):
        return False
    # "also" is set only by the dispatcher, for a call a delegate key makes on
    # behalf of a person: "allow" is then the key's on_behalf list and "also"
    # the person's grant, and the verb needs both.
    return "also" not in caller or _granted(caller["also"])


_EMAIL_LOCAL = re.compile(r"[a-z0-9._%+-]+")


def on_behalf_email(value):
    """The lower-cased allowed-domain email in `value`, or None if it is not one.

    For a delegate key's `on_behalf_of` body field, which is caller text: the
    domain must be exactly the configured one (settings anchors it with a
    leading "@"), the local part a plain address token, and nothing else --
    no whitespace, no display name, no second "@".
    """
    if not isinstance(value, str) or len(value) > 254 or not value.isascii():
        return None                      # ASCII first: lower() folds some non-ASCII letters into ASCII ones
    email = value.lower()
    domain = get_settings().allowed_domain.lower()
    if len(domain) < 2 or not email.endswith(domain):
        return None
    return email if _EMAIL_LOCAL.fullmatch(email[:-len(domain)]) else None


def identify_by_actor(request):
    """(caller, verified email) from an actor identity — the OAuth path.

    Three outcomes, all distinguishable by the dispatcher, because they are not
    the same event to an auditor:
      (record, email) — verified email holding a grant
      (None, email)   — verified email with NO grant: still a known human, so
                        the dispatcher audits the attempt before its 401
      (None, None)    — no actor token at all: nothing to attribute
    A present-but-invalid token — forged, replayed, expired, wrong-aud — raises
    VerbError(401, "actor_invalid") through, so the keyless path audits it and
    answers exactly as the key path does instead of going silent.

    This runs ONLY when identify() found no API key; the X-API-Key path is
    unaffected.
    """
    email = actor_email(request)         # None when absent; raises when bad
    if not email:
        return None, None
    allow = grants_for(email)
    if allow is None:                    # fail-closed: no grant
        return None, email
    return {"name": email, "interface": "oauth", "allow": allow,
            "require_actor": False}, email
