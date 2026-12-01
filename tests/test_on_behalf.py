"""Delegate keys: a key whose record carries `on_behalf` may name the person a call is for."""
import hashlib
import json

import pytest

import charter.auth as auth
import charter.main as main


class FakeRequest:
    def __init__(self, headers=None, body=None):
        self.headers = headers or {}
        self._body = body or {}

    def get_json(self, silent=False):
        return self._body


def _parse(resp):
    body, status, _headers = resp
    return json.loads(body), status


KEY = {"name": "slack-agent", "interface": "agent", "allow": ["data.read"],
       "require_actor": False, "on_behalf_allow": ["data.*", "content.*"]}
GRANTS = {"sam@example.com": ["data.*", "finance.*"]}
VERB_NAMES = ("data.read", "data.write", "content.draft", "finance.refresh")


@pytest.fixture
def calls(monkeypatch):
    out = []
    monkeypatch.setattr(main, "record", lambda *a, **k: out.append((a, k)))
    return out


def _setup(monkeypatch, key=None):
    """A delegate key, one granted person, four verbs. The REAL auth.allowed runs."""
    monkeypatch.setattr(main, "identify", lambda req: dict(key or KEY))
    monkeypatch.setattr(main, "grants_for",
                        lambda email: list(GRANTS[email]) if email in GRANTS else None)
    seen = {"ran": 0}

    def verb(body, caller):
        from charter import identity_context
        seen["ran"] += 1
        seen["actor"] = identity_context.current()["actor"]
        return {"done": True}
    for name in VERB_NAMES:
        monkeypatch.setitem(main.VERBS, name, (verb, "post"))
    return seen


_ABSENT = object()


def _call(verb, on_behalf_of="sam@example.com", headers=None, **extra):
    body = {"verb": verb, **extra}
    if on_behalf_of is not _ABSENT:
        body["on_behalf_of"] = on_behalf_of
    return _parse(main.bridge(FakeRequest(headers=headers, body=body)))


def test_runs_as_the_person_when_both_lists_allow(monkeypatch, calls):
    seen = _setup(monkeypatch)
    body, status = _call("data.write")     # NOT in the key's plain allow: the on_behalf list governs
    assert status == 200
    assert seen["actor"] == "sam@example.com"
    ok_rows = [k for a, k in calls if a[3] == "ok"]
    assert ok_rows and ok_rows[0]["on_behalf_of"] == "sam@example.com"


def test_denied_when_the_key_ceiling_excludes_the_verb(monkeypatch, calls):
    seen = _setup(monkeypatch)
    body, status = _call("finance.refresh")   # sam is granted finance.*, the key's on_behalf list is not
    assert status == 403 and body["error"] == "denied"
    assert seen["ran"] == 0
    denied = [k for a, k in calls if a[3] == "denied"]
    assert denied and denied[0]["on_behalf_of"] == "sam@example.com"


def test_denied_when_the_person_lacks_the_grant(monkeypatch, calls):
    seen = _setup(monkeypatch)
    body, status = _call("content.draft")     # on_behalf list allows content.*, sam's grant does not
    assert status == 403 and body["error"] == "denied"
    assert seen["ran"] == 0


def test_without_the_field_the_plain_allow_list_governs(monkeypatch, calls):
    seen = _setup(monkeypatch)
    assert _call("data.read", on_behalf_of=_ABSENT)[1] == 200
    assert seen["actor"] is None
    body, status = _call("data.write", on_behalf_of=_ABSENT)
    assert status == 403 and body["error"] == "denied"


def test_person_without_a_grant_is_refused(monkeypatch, calls):
    seen = _setup(monkeypatch)
    body, status = _call("data.read", on_behalf_of="nobody@example.com")
    assert status == 403 and body["error"] == "on_behalf_no_grant"
    assert seen["ran"] == 0
    row = [k for a, k in calls if a[3] == "on_behalf_no_grant"]
    assert row and row[0]["on_behalf_of"] == "nobody@example.com"


@pytest.mark.parametrize("bad", [
    "sam@evil.com", "sam@example.com.evil.com", "sam@evil-example.com", "@example.com",
    "sam @example.com", "a@b@example.com", "", " sam@example.com", ["sam@example.com"],
    {"email": "sam@example.com"}, 7, "x" * 300 + "@example.com", None, False,
    "sam\u212a@example.com",
])
def test_bad_email_is_refused_and_never_echoed(monkeypatch, calls, bad):
    seen = _setup(monkeypatch)
    body, status = _call("data.read", on_behalf_of=bad)
    assert status == 400 and body["error"] == "on_behalf_invalid"
    assert seen["ran"] == 0
    rows = [(a, k) for a, k in calls if a[3] == "on_behalf_invalid"]
    assert len(rows) == 1
    a, k = rows[0]
    assert a[2] is None and not k.get("detail") and not k.get("on_behalf_of")


def test_email_is_lower_cased(monkeypatch, calls):
    seen = _setup(monkeypatch)
    assert _call("data.read", on_behalf_of="Sam@Example.COM")[1] == 200
    assert seen["actor"] == "sam@example.com"


def test_key_without_on_behalf_is_refused_not_ignored(monkeypatch, calls):
    seen = _setup(monkeypatch, key={**KEY, "on_behalf_allow": None})
    body, status = _call("data.read")
    assert status == 403 and body["error"] == "on_behalf_not_permitted"
    assert seen["ran"] == 0
    assert any(a[3] == "on_behalf_not_permitted" for a, k in calls)


def test_empty_on_behalf_list_is_a_delegate_key_that_allows_nothing(monkeypatch, calls):
    _setup(monkeypatch, key={**KEY, "on_behalf_allow": []})
    body, status = _call("data.read")
    assert status == 403 and body["error"] == "denied"


def test_oauth_caller_cannot_name_someone_else(monkeypatch, calls):
    seen = _setup(monkeypatch)
    monkeypatch.setattr(main, "identify", lambda req: None)
    monkeypatch.setattr(main, "identify_by_actor", lambda req: (
        {"name": "pat@example.com", "interface": "oauth", "allow": ["*"],
         "require_actor": False}, "pat@example.com"))
    monkeypatch.setattr(main, "actor_email", lambda req: "pat@example.com")
    body, status = _call("data.read")
    assert status == 403 and body["error"] == "on_behalf_not_permitted"
    assert seen["ran"] == 0


def test_actor_token_and_on_behalf_together_is_refused(monkeypatch, calls):
    seen = _setup(monkeypatch)
    body, status = _call("data.read", headers={"X-Actor-Token": "anything"})
    assert status == 400 and body["error"] == "on_behalf_conflict"
    assert seen["ran"] == 0


def test_on_behalf_satisfies_require_actor_and_writes_no_override_row(monkeypatch, calls):
    seen = _setup(monkeypatch, key={**KEY, "require_actor": True})
    assert _call("data.read")[1] == 200
    assert not any(a[3] == "key_overrode_grant" for a, k in calls)
    body, status = _call("data.read", on_behalf_of=_ABSENT)   # nobody named: the gate still bites
    assert status == 401 and body["error"] == "actor_required"


def test_verbs_list_on_behalf_shows_the_intersection(monkeypatch, calls):
    _setup(monkeypatch)
    body, status = _call("verbs.list")
    assert status == 200
    listed = set(body["verbs"])
    assert {"data.read", "data.write"} <= listed
    assert "content.draft" not in listed and "finance.refresh" not in listed


def test_the_cached_key_record_is_not_widened(monkeypatch, calls):
    key = dict(KEY)
    monkeypatch.setattr(main, "identify", lambda req: key)
    monkeypatch.setattr(main, "grants_for", lambda email: ["data.*"])
    monkeypatch.setitem(main.VERBS, "data.read", (lambda body, caller: {"done": True}, "post"))
    assert _call("data.read")[1] == 200
    assert key["allow"] == ["data.read"] and "also" not in key


def test_refusal_rows_bound_the_verb(monkeypatch, calls):
    _setup(monkeypatch)
    body, status = _call("v" * 5000, on_behalf_of="not-an-email")
    assert status == 400
    row = [a for a, k in calls if a[3] == "on_behalf_invalid"][0]
    assert len(row[1]) <= 120


def test_whoami_on_behalf_reports_both_lists(monkeypatch, calls):
    _setup(monkeypatch, key={**KEY, "on_behalf_allow": ["data.*", "identity.*"]})
    monkeypatch.setattr(main, "grants_for", lambda email: ["data.*", "identity.whoami"])
    body, status = _call("identity.whoami")
    assert status == 200
    assert body["scopes"] == ["data.*", "identity.*"]
    assert body["scopes_also"] == ["data.*", "identity.whoami"]


# --- auth.identify / auth.allowed ---

def _identify(monkeypatch, rec):
    digest = "sha256:" + hashlib.sha256(b"k").hexdigest()
    monkeypatch.setattr(auth, "_keys", lambda: {digest: rec})
    return auth.identify(FakeRequest(headers={"X-API-Key": "k"}))


def test_identify_reads_on_behalf(monkeypatch):
    rec = {"name": "a", "interface": "agent", "allow": ["data.read"],
           "on_behalf": {"allow": ["data.*"]}}
    assert _identify(monkeypatch, rec)["on_behalf_allow"] == ["data.*"]


def test_identify_without_on_behalf_is_none(monkeypatch):
    rec = {"name": "a", "interface": "agent", "allow": ["data.read"]}
    assert _identify(monkeypatch, rec)["on_behalf_allow"] is None


@pytest.mark.parametrize("bad", ["*", ["*"], {"allow": "*"}, {"allow": [["*"]]}, {}, True])
def test_malformed_on_behalf_disables_the_feature_not_the_key(monkeypatch, bad):
    rec = {"name": "a", "interface": "agent", "allow": ["data.read"], "on_behalf": bad}
    caller = _identify(monkeypatch, rec)
    assert caller is not None and caller["allow"] == ["data.read"]
    assert caller["on_behalf_allow"] is None


def test_allowed_requires_both_lists_when_also_is_set():
    caller = {"name": "a", "allow": ["*"], "also": ["data.*"]}
    assert auth.allowed(caller, "data.read")
    assert not auth.allowed(caller, "finance.refresh")
    assert not auth.allowed({"name": "a", "allow": ["data.read"], "also": ["*"]}, "data.write")


@pytest.mark.parametrize("bad", ["*", [1], [["*"]], {"allow": ["*"]}])
def test_allowed_fails_closed_on_a_malformed_also(bad):
    assert not auth.allowed({"name": "a", "allow": ["*"], "also": bad}, "data.read")
