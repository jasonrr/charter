# Delegate keys: a machine key may act on behalf of a named person

Date: 2026-12-01. Status: approved by Jason 2026-12-01 (as piece 3 of RC-Data-Tools `docs/decisions/2026-12-01-charter-slack-agent.md`).

## Problem

A machine caller (an agent in Slack) serves many people through one API key. Today a key's `allow` list alone decides what a call may do: a person's grant is consulted only when there is no key, and the only way to name a person on a key call is their own Google ID token in `X-Actor-Token`, which an agent does not hold. So the agent either runs every request with one shared scope, or cannot run person-specific verbs at all, and per-user provider connections (HubSpot, Google) are never used.

## Chosen approach

An opt-in field on a key record, `"on_behalf": {"allow": [globs]}`. Only a key that carries it may send a body field `on_behalf_of: "<email>"`. For such a call core:

1. checks the email is in the allowed domain (exact domain, strict local part), lower-cased;
2. looks up that person's grant (`grants_for`); no grant is a 403;
3. authorises the verb only when BOTH the key's `on_behalf.allow` list AND the person's grant allow it;
4. treats the email as the actor for the rest of the request: `identity_context`, the `require_actor` gate, and `on_behalf_of` on every audit row.

The key's plain `allow` list is unchanged and governs calls that name nobody. `on_behalf_of` from any caller that is not such a key (a key without the field, or the OAuth path) is refused with 403, never ignored, so a caller can never believe it acted for a person when it did not. `on_behalf_of` together with `X-Actor-Token` is a 400.

It is a body field, not a header, because the reference gateway's `/call` passthrough forwards the body verbatim and only two headers; a header would need a gateway change.

Trust statement, to be written in the docs: the identity is asserted by the key holder, not verified by charter. Whoever holds a delegate key can act as any granted person, within `on_behalf.allow`. Keep that list narrow and keep such keys off machines people share.

## Cut and why

- **A second audit marker row for delegated calls.** The audit `actor` column already holds the key's name and `on_behalf_of` the person, and a delegate key is identifiable by name.
- **A header (`X-On-Behalf-Of`).** Needs a gateway change for no gain.
- **Verifying the person through a provider (Slack, Google) inside charter.** The engine stays provider-neutral; the caller that owns the chat connection is the only party that knows who spoke.

## Open questions

None.

## Deviations

- T1 commit 8288d34 — deviation: none — parked: none
- T2 commit 3243c0a — deviation: none — parked: none
- T3 commit 162cf8a — deviation: none — parked: none
- review — deviation: INSTALL.md gained three sentences the plan did not have (no delegate key for the gateway or any front end that forwards model-chosen arguments; verbs.list and improve.report are open to a delegate key whatever its list; grant keys must be lower-case), from the branch review's p2 and two p3 findings — parked: none
