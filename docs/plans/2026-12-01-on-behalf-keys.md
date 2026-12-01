# Delegate keys: a machine key may act on behalf of a named person

**Goal:** a key record with `"on_behalf": {"allow": [...]}` may send `on_behalf_of: "<email>"` in a call body; the verb then runs only if both that list and the person's grant allow it, as that person.

**Design:** `docs/decisions/2026-12-01-on-behalf-keys.md`

**Branch:** `feat/on-behalf-keys`

**Verify the whole feature:** `./.venv/bin/python -m pytest -q`

Setup (already done in this worktree; from `docs/learnings.md`, the interpreter must be named): `/opt/homebrew/bin/python3.12 -m venv .venv && ./.venv/bin/pip install -e '.[dev]'`. Baseline: 251 tests pass.

Patterns followed: the dispatcher's existing gate style in `src/charter/main.py` (`actor_required`, `key_overrode_grant`: audit row, then a JSON refusal with `request_id`); record validation through `secret_map.allow_list` as `auth.identify` and `grants.grants_for` do; test style of `tests/test_bridge.py` (`FakeRequest`, `monkeypatch.setattr(main, "identify", ...)`, `record` captured into a list). Learnings applied from `docs/learnings.md`: list every test that asserts a changed call shape (improve-report); be strict on shape where an empty result changes who is authorised (cf-keys-grants-d1); never echo caller text into an audit row or log unbounded (mcp-sdk-v2).

## Task 1
**Engine: on-behalf authorisation in the dispatcher**

**Exists because:** without it a key's `allow` list alone decides scope, so an agent serving many people cannot run a verb under the asking person's grant.

**Model:** sonnet

**Files:** `src/charter/auth.py`, `src/charter/main.py`, `src/charter/identity_verbs.py`, new `tests/test_on_behalf.py`, and `tests/test_grants.py` (one expected dict, see step 4). Existing tests that capture `record` calls and may assert on the `denied` row's keyword arguments: `tests/test_bridge.py`, `tests/test_grants.py`, `tests/test_identity_verbs.py`, `tests/test_improve.py` (run them; adjust only an assertion that fails because the `denied` row gained an `on_behalf_of=None` keyword).

**Interfaces given to Task 2:** a key record may carry `"on_behalf": {"allow": [str, ...]}`. `auth.identify` returns the caller record with a new key `"on_behalf_allow"`: a list of globs, or `None` when the record has no usable `on_behalf`.

**Steps, test first:**

1. Create `tests/test_on_behalf.py` with exactly this content, run it, and see it fail:

```python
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
```

2. In `src/charter/auth.py`:

   a. Add `import re` beside the other stdlib imports, and `from charter.settings import get_settings` beside the other `charter` imports.

   b. In `identify`, compute the on-behalf list just before the final `return` and add it to the returned dict. The record's `on_behalf` is validated by the same `allow_list` helper; a malformed one is logged by that helper and disables the feature for this key only (the key keeps working under its plain `allow`):

```python
    on_behalf = rec.get("on_behalf")
    on_behalf_allow = (None if on_behalf is None
                       else allow_list(on_behalf, "charter keys on_behalf", digest))
    return {"name": name, "interface": rec.get("interface", "unknown"),
            "allow": allow,           # already a copy; see secret_map.allow_list
            "require_actor": bool(rec.get("require_actor")),
            "on_behalf_allow": on_behalf_allow}
```

   c. Replace the body of `allowed` after its docstring with this (same behaviour when the caller has no `"also"`):

```python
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
```

   Also add one sentence to the `allowed` docstring: `When the caller record carries "also" (a second allow-list), the verb must match both lists.`

   d. Add at module level, after `allowed`:

```python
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
```

3. In `src/charter/main.py`:

   a. Extend the auth import: `from charter.auth import identify, identify_by_actor, allowed, on_behalf_email, reload as reload_keys`.

   b. In `bridge`, find these existing lines:

```python
    if caller is None:
        return _json({"ok": False, "error": "unauthorized", "request_id": rid}, 401)
    if not _can(caller, verb):
        record(caller, verb, None, "denied", rid=rid)
```

   Insert the on-behalf block between the `unauthorized` return and the `_can` check, and add `on_behalf_of=delegated` to the `denied` row, so it reads:

```python
    if caller is None:
        return _json({"ok": False, "error": "unauthorized", "request_id": rid}, 401)
    # A delegate key naming the person this call is for. The identity is the key
    # holder's assertion, not verified here, so three things hold: only a key
    # whose record carries `on_behalf` may assert one; the verb must pass BOTH
    # that key's on_behalf list and the person's own grant; and from any other
    # caller the field is refused rather than ignored, so nobody can believe a
    # call ran as a person when it ran under some other scope.
    delegated = None
    if "on_behalf_of" in body:            # presence, not truthiness: an explicit null is a caller bug, refused below
        def _refuse(code, status, person=None):
            # Target dropped, the raw field never recorded, the verb bounded: all caller text.
            record(caller, _bounded_verb(verb), None, code, rid=rid, on_behalf_of=person)
            return _json({"ok": False, "verb": verb, "error": code, "request_id": rid}, status)
        if not from_key or caller.get("on_behalf_allow") is None:
            return _refuse("on_behalf_not_permitted", 403)
        if request.headers.get("X-Actor-Token"):
            return _refuse("on_behalf_conflict", 400)
        delegated = on_behalf_email(body.get("on_behalf_of"))
        if delegated is None:
            return _refuse("on_behalf_invalid", 400)
        person_allow = grants_for(delegated)
        if person_allow is None:
            return _refuse("on_behalf_no_grant", 403, person=delegated)
        # A new record: `caller` came from the process-wide key map's lookup.
        caller = {**caller, "allow": list(caller["on_behalf_allow"]), "also": person_allow}
    if not _can(caller, verb):
        record(caller, verb, None, "denied", rid=rid, on_behalf_of=delegated)
```

   The rest of the `denied` branch (its `return`) is unchanged.

   c. A few lines below, the existing `try: actor = actor_email(request)` block stays as it is. Immediately after that whole `try/except` block and BEFORE the `if caller.get("require_actor") and not actor ...` line, insert:

```python
    if delegated:
        actor = delegated              # no token on this path: on_behalf_conflict refused one above
```

   d. Change the `key_overrode_grant` condition from `if from_key and actor and grants_for(actor) is not None:` to `if from_key and actor and not delegated and grants_for(actor) is not None:` (on a delegated call the grant does govern, so there is no override to record).

   e. In `src/charter/identity_verbs.py`, `whoami` returns a dict with `"scopes": caller["allow"]`. On a delegated call that is only the key's on_behalf list, and the person's grant narrows it further. After that dict is built and before it is returned, add the second list when present: `if "also" in caller: <the dict>["scopes_also"] = caller["also"]` (assign the dict to a local name first if `whoami` returns it inline). Add to its docstring: `On a call a delegate key makes on behalf of a person, a verb must match both scopes and scopes_also.` If the whoami response in the test does not expose `scopes` at the top level of the JSON body, read `main._success` and `whoami` and adjust only where the test reads the two keys, keeping both assertions.

4. `tests/test_grants.py` has `test_identify_still_accepts_a_well_formed_record` (about line 209), which asserts the exact dict `identify()` returns. Add `"on_behalf_allow": None` to its expected dict. Then run `./.venv/bin/python -m pytest tests/test_on_behalf.py -q` until it passes, then `./.venv/bin/python -m pytest -q` for the whole suite. Beyond that one expected dict, fix only assertions that fail because the `denied` row gained the `on_behalf_of=None` keyword. Do not change any other behaviour; if a different test fails, stop and report it.

5. Commit: `git add -A && git commit -m "feat(auth): delegate keys act on behalf of a granted person"`.

**Verify:** `./.venv/bin/python -m pytest tests/test_on_behalf.py tests/test_bridge.py tests/test_grants.py tests/test_identity_verbs.py tests/test_improve.py -q`

## Task 2
**CLI: `--on-behalf-allow` on `charter keys add` and `charter keys mint`**

**Exists because:** without it an operator must hand-edit the stored key map to create a delegate key, and `charter keys` has no in-place edit.

**Model:** sonnet

**Files:** `src/charter/cli/keys.py`, `tests/test_cli_keys.py`.

**Interface taken from Task 1:** the stored key record field is `"on_behalf": {"allow": [str, ...]}`; it is absent on an ordinary key.

**Steps, test first:**

1. Append these tests to `tests/test_cli_keys.py` (it already defines `_FakeSM`, `_env`, and imports `json`, `pytest`, `keys`); run and see them fail:

```python
def test_add_with_on_behalf_allow_stores_the_field(monkeypatch):
    fake = _FakeSM()
    _env(monkeypatch, fake)
    keys.main(["keys", "add", "--name", "agent", "--allow", "data.read",
               "--on-behalf-allow", "data.*,content.*"])
    rec = next(iter(fake.added[0][1].values()))
    assert rec["allow"] == ["data.read"]
    assert rec["on_behalf"] == {"allow": ["data.*", "content.*"]}


def test_add_without_on_behalf_allow_stores_no_field(monkeypatch):
    fake = _FakeSM()
    _env(monkeypatch, fake)
    keys.main(["keys", "add", "--name", "ci", "--allow", "data.read"])
    assert "on_behalf" not in next(iter(fake.added[0][1].values()))


def test_mint_prints_on_behalf_in_the_fragment(capsys):
    keys.main(["keys", "mint", "--name", "agent", "--allow", "data.read",
               "--on-behalf-allow", "data.*"])
    out = capsys.readouterr().out
    fragment = json.loads(out[out.index("{"):])
    assert next(iter(fragment.values()))["on_behalf"] == {"allow": ["data.*"]}


def test_rotate_carries_on_behalf_to_the_new_digest(monkeypatch):
    old = {"sha256:old": {"name": "agent", "interface": "api", "allow": ["data.read"],
                          "require_actor": False, "on_behalf": {"allow": ["data.*"]}}}
    fake = _FakeSM(json.dumps(old).encode())
    _env(monkeypatch, fake)
    keys._rotate("agent")
    stored = fake.added[0][1]
    new = [d for d in stored if d != "sha256:old"][0]
    assert stored[new]["on_behalf"] == {"allow": ["data.*"]}


def test_list_shows_on_behalf(monkeypatch, capsys):
    recs = {"sha256:a": {"name": "agent", "interface": "api", "allow": ["data.read"],
                         "on_behalf": {"allow": ["data.*"]}},
            "sha256:b": {"name": "ci", "interface": "api", "allow": ["*"]}}
    _env(monkeypatch, _FakeSM(json.dumps(recs).encode()))
    keys._list()
    lines = capsys.readouterr().out.splitlines()
    assert "on_behalf=['data.*']" in lines[0]
    assert "on_behalf" not in lines[1]
```

   If `keys.main` cannot be called with an argv list in a test because of how `run` handles the environment, read `run` and the existing tests in this file that call `keys.main`, and call it the same way they do; keep the assertions.

2. In `src/charter/cli/keys.py`:
   - `_add(name, interface, allow, require_actor=False, on_behalf_allow=None)`: build the record as today, then `if on_behalf_allow is not None: keys[digest]["on_behalf"] = {"allow": on_behalf_allow}` before `_store_keys`.
   - `_mint(name, interface="api", allow=None, require_actor=False, on_behalf_allow=None)`: the same, on `fragment[digest]`, before printing.
   - `_list`: append one space and then `on_behalf={rec['on_behalf']['allow']}` to the end of the printed line (after `allow=[...]`) only when `isinstance(rec.get("on_behalf"), dict)` and its `allow` is present (use `.get`; a hand-edited record must not crash `list`).
   - In `main`, add to both `add_cmd` and `mint_cmd`: `.add_argument("--on-behalf-allow", default=None, help="Comma-separated globs. Makes this a delegate key: it may send on_behalf_of=<email>, and such a call needs both this list and that person's grant")`, and pass `a.on_behalf_allow.split(",") if a.on_behalf_allow is not None else None` as the new last argument in both `set_defaults` lambdas.
   - `_rotate`: read it. If it copies the whole old record to the new digest, change nothing. If it builds the new record field by field, add `on_behalf` to what it carries over.
   - Add `[--on-behalf-allow <globs>]` to the `add` and `mint` lines of the module docstring's usage block.

3. Commit: `git add -A && git commit -m "feat(cli): --on-behalf-allow on keys add and mint"`.

**Verify:** `./.venv/bin/python -m pytest tests/test_cli_keys.py -q`

## Task 3
**Docs: delegate keys in INSTALL.md and remote-mcp.md**

**Exists because:** the trust this feature places in the key holder is invisible in the code path an operator reads; without the doc, someone mints a delegate key with `*` and hands it to a shared machine.

**Model:** sonnet

**Files:** `docs/INSTALL.md`, `docs/remote-mcp.md`.

**Steps:**

1. In `docs/INSTALL.md`, find the heading line that starts with `## Step 5`. Immediately before that heading (so it becomes the last part of Step 4, after the `CHARTER_KEYS` env var bullet), add a section with exactly this text, followed by one blank line:

```markdown
### Delegate keys: acting on behalf of a person

A machine caller that serves several people through one key, such as an agent in a chat channel, can name the person each call is for. Mint the key with a second list:

    charter keys mint --name chat-agent --allow "data.*.read" --on-behalf-allow "data.*,content.*.draft*"

The stored record gains `"on_behalf": {"allow": [...]}`. Such a key may send `"on_behalf_of": "<email>"` in the call body. Charter then runs the verb only if **both** the key's `on_behalf` list and that person's own grant allow it, uses that person's connected provider accounts, and writes their email in the audit row's `on_behalf_of` (the `actor` column keeps the key's name).

- A call with no `on_behalf_of` runs under the key's plain `--allow` list, as before.
- The email must be in the allowed domain and the person must hold a grant: otherwise `400 on_behalf_invalid` or `403 on_behalf_no_grant`.
- `on_behalf_of` from a key without `on_behalf`, or from a signed-in human, is `403 on_behalf_not_permitted`. It is refused, never ignored.
- `on_behalf_of` together with `X-Actor-Token` is `400 on_behalf_conflict`.

**Charter does not verify this identity.** The key holder asserts it. Whoever holds a delegate key can act as any granted person, within the `on_behalf` list. So: keep that list narrow, leave out anything you would not want run unattended, set the field in code from an identity your caller has verified itself (never from model or user text), and keep the key off machines people share.
```

2. In `docs/remote-mcp.md`, find the bullet that begins `- Both paths coexist. An API key still wins when present` (about line 155). It is one item in a bullet list. Add a new bullet directly after that bullet's last line and before the next bullet (the one beginning `- **Therefore the gateway sends`), starting with `- ` and containing this text: `A delegate key is the one exception to "the key's list alone decides": a key whose record carries \`on_behalf\` may name a person in the body field \`on_behalf_of\`, and that call needs both the key's \`on_behalf\` list and the person's grant. See "Delegate keys" in docs/INSTALL.md. Core refuses the field from a signed-in human (`403 on_behalf_not_permitted`); the gateway forwards a body as it is and does not strip it.`

3. Read both edited sections once top to bottom and confirm nothing nearby now contradicts them (for example a sentence saying a key call can never use a person's grant). If one does, fix that sentence.

4. Commit: `git add -A && git commit -m "docs: delegate keys"`.

**Verify:** `grep -q "on_behalf_not_permitted" docs/INSTALL.md && grep -q "on_behalf" docs/remote-mcp.md`

## Not in this plan

- No gateway change: `/call` already forwards the body verbatim.
- No audit schema change.
- Deploying, or bumping any downstream pin of this repo.
