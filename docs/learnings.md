# Learnings

## improve-report (PR #4, 2026-09-10)

- Plan transcribed a full test file but not the `@lru_cache` on `get_settings()` → a helper that only sets env vars leaves stale settings, and any test that toggles config mid-test silently tests the wrong thing. Plans that hand a test file env vars must hand it the cache_clear too.
- Plan's "Files" list omitted a test that hardcodes the value being changed (`tests/test_bridge.py` asserts the literal `_ALWAYS_ALLOWED` set) → the implementer hit its file-scope stop condition and the task needed a round trip. When a task widens a registry or constant, grep for tests asserting that constant and list them.
- Repo has no `dev_scripts/setup-worktree.sh`, so a fresh worktree has no `.venv` and the plan's verify command cannot run until one is built by hand.
- Plan prose containing a shell command was transcribed into a skill unverified: `gh issue list --label a --label b` ANDs labels, so the triage skill's first step could never return a result. A command a human will paste needs its semantics checked at plan time, not just its spelling.
- Plan prose asserted what a constant's text says ("a `hint` field reminding you of this") without matching it against the constant it defined three sections earlier. When a plan fixes a literal string, later prose about that string must quote it.
- The plan fixed an issue-body template whose section order could not carry the property the design needed: free-form caller text was emitted before machine-read metadata, so a caller could forge an earlier copy of any heading that followed it. A template whose headings are a contract must put every caller-controlled section last, and the plan should say why the order is what it is.
- A size guard written as `len(s.encode())` is not total: a lone surrogate from JSON raises and turns bad input into a 500. Any encode on caller text needs an errors= policy.
- A skill that has an agent read and act on user-submitted text is a prompt-injection surface, and neither the design nor the plan named it. Worth a standing check whenever a skill consumes data a verb wrote.
- Reviewing the fix for a finding caught that the fix's own claim was false for one heading. The scoped re-review after a fix round earns its cost; a fix that documents a new invariant needs that invariant tested, not just asserted in a comment.

## cloudflare-core (PR #7, 2026-10-12)

- Plan's setup line `python3 -m venv .venv` → on this Mac `python3` is 3.14 and the package pins `<3.13`, so `pip install -e` fails and no pytest exists. Setup commands must name the interpreter (`python3.11 -m venv .venv`).
- Plan assumed `wrangler deploy --dry-run` needs no Docker → it builds the container image even in dry-run and fails without a running daemon. `--containers-rollout=none` validates the rest of the config without Docker; the image build itself only gets proven with Docker up.
- Plan's `/call` size guard checked only `content-length` → a chunked body has none, and the first fix (`arrayBuffer()` then check) still buffered the whole body before rejecting it. A body cap at a trust boundary must be a streaming cap that cancels the read.
- Plan's rotation design read the container env from the Durable Object's own `env` → during a deploy the Worker and the DO can run different versions, so a new-named DO could start a container with the old secrets and keep them for its life. Any state a Worker hashes into a DO name must be passed to the DO by that Worker, not re-read from the DO's env.
- Plan promised "old key 401 on the very next call" after `wrangler secret put` → Cloudflare rolls a secret change out over ~30 s, and old and new versions serve side by side meanwhile. A plan must not promise instant revocation on a platform with gradual rollout; state the measured window.
- The containers library answers an instance-cap hit with `500 text/plain`, not a throw → a gateway that only catches exceptions passes the platform's text through. Classify a non-JSON 5xx from the container as "core unavailable".
- `wrangler delete` leaves the container application and its image behind, and `CLOUDFLARE_API_TOKEN` in the shell silently overrides `wrangler login` (it needed Containers · Edit, and the account needed Workers Paid). Live smokes need a teardown that lists what remains.
- The operator twice put the wrong thing on the clipboard (a token ID, then nothing usable) → check a pasted credential with a harmless API call before a deploy depends on it.
- Plan made one `wrangler.jsonc` serve both deployment shapes and let a present binding beat an explicit URL → every GCP-origin adopter following the old gateway doc would silently deploy a container. When a config file gains a mode-switching block, the other mode's doc must say to remove it.
- Plan's runbook example `CORE_PACKS=charter` (the default) loads every pack in the `charter` distribution, including the GCP-only ones → in the new backend those verbs register and fail at call time with outbound credential attempts. A new backend needs its own pack default checked, not the old one inherited.
- A CLI whose state file defaults to a cwd-relative path, and whose next step pushes that file over the live secret, turns "ran it from the wrong directory" into "revoked every key". A missing state file must be an error for every command but the one that creates it.

## cf-keys-grants-d1 (PR #8, 2026-10-13)

- A Worker secret/var is capped at 5.1 kB and nothing before a live `wrangler secret put` sees it: `--dry-run`, tests and a 1-person smoke all pass. Any per-person map in a platform secret needs its ceiling computed at design time (bytes per entry × team size) and stated in the doc.
- A mode check that reads `os.environ` before the `.env` loader runs makes the documented `.env` flow silently take the other mode's path → load `.env` at the top of the mode check, and test the `.env`-only invocation, not just exported vars.
- `python-dotenv`'s `find_dotenv()` walks up from the calling *file*, not the cwd → for a tool/site-packages install it finds a stranger's `.env`. Pass `find_dotenv(usecwd=True)`.
- Moving a map from store A to store B with "B wins once it exists" turns the first write to B into a lockout of everything still only in A → the first write must seed from A, and the doc must say to delete A afterwards (while A exists, a cold start during a B outage serves it, stale).
- A lenient response parse at an auth boundary (`(result or [{}])[0].get(...) or []`) turned four malformed "success" shapes into "no row", and "no row" meant "serve the fallback map" → be strict on shape where an empty result changes who is authorized.
- Three reviewers on one 870-line diff all found the same p1 and p2 in 70 s; the author's own self-review missed both because they live in the operator flow (`.env`, migration), not the engine path the tests cover. Execute the documented runbook, not just the tests.

## gateway-stack-upgrade (PR #11, 2026-11-26)

- A plan that claims "fixed library strings" for an echoed e.message → check the library throw sites; provider errors echo caller query values, and upgrades add new error classes (CimdFetchError) carrying fetched-URL detail.
- Library upgrade plans that list "tests expected to fail before the bump" → also predict tests for new error handling; the CIMD local-400 test failed on 0.10.3 unannounced.
- A provider that binds tokens to a configured resource, given a placeholder when config is invalid → refresh 4xx makes clients discard tokens and can permanently rebind resource-less grants; with no usable config, 5xx the provider routes instead of running a stand-in.
- Library 1.x audience check compares the request origin, not just the resource → multi-host deploys (extra origins, wrangler dev loopback) lose /mcp; check request-origin coupling before pinning one resource.

## mcp-sdk-v2 (PR #17, 2026-11-29)

- A plan that accepts "GET answers 405, so no SSE stream" after reading only the legacy leg of a dual-era handler → the modern era reached the same stream by POST (`subscriptions/listen`). When a library serves two protocol eras, check each accepted behaviour change against both.
- A docs step verified by an `rg` for the old package names → it passes while whole paragraphs still describe the old stack in other words. Have the implementer read the section, not grep it.
- A probe that reports only "tests pass, tsc clean, npm audit" → it missed that a non-optional peer (`agents` → vite) left the lockfile in a state where `npm ls` fails. Add `npm ls` to the probe for any dependency swap.
- Refusing a request a client makes because of a capability the server still advertises → the real client retried the refusal four times per connection, which no hand-written test showed. Turn off the advertisement, not just the endpoint, and watch a real client in the tail before calling a transport fix done.
- A cleanup step written for dynamic client registration ("delete the `client:` key") → claude.ai uses a client ID metadata document and leaves a grant and token keys, no client row. Write OAuth cleanup in terms of the grant.
- An "accepted behaviour changes" list built from the library's changelog and options doc → review still found two more by request (body cap 413, DELETE 405). For a transport swap, probe every HTTP method and a body-size edge against old and new before writing the list.
- Two tools that differ only by a name constant passed to one shared function → swapping the constants kept the suite green, although one tool promises read-only. When a rewrite touches such lines, assert the distinguishing effect at the downstream boundary.
- A log line added to make failures visible, fed an error whose message echoes request fields → an unbounded client-controlled log write. Cap anything logged from a library error at a trust boundary.
- Parallel reviewers on one working tree, with briefs that invite source mutations and a reinstall → they would break each other's test runs. Give each a private copy, or forbid in-place edits in the brief from the start.

## on-behalf-keys (PR #19, 2026-12-01)

- Plan added a key to the dict `auth.identify()` returns and told the implementer to stop on any unexpected test failure → `tests/test_grants.py` asserts that exact dict, so the plan's own change would have stopped the build. An adversarial plan reviewer that applied the plan's code to a scratch copy and ran the suite caught it; a read-only review would not have. When a plan changes a return shape, grep the tests for the literal shape, and have the plan review run the code.
- A gate written `if body.get("field") is not None` treats an explicit JSON null as "field absent" → on an authorisation field that silently runs the call under the other scope. Gate on presence (`"field" in body`) and let validation refuse the null.
- `value.lower()` before validating an identity folds some non-ASCII letters into ASCII ones (the Kelvin sign becomes `k`) → check `isascii()` first.
- The gateway forwards a tool call's arguments to core unchanged → any body field core gives meaning to is settable by a model wherever a front end holds a key that field works with. A new privileged body field needs a sentence in the docs saying which callers must never hold such a key.
