# Design: upgrade the gateway's MCP and OAuth stack

Date: 2026-11-25. Decided with Jason. Do this after PR #10 (result offload removed) merges, because that PR deletes the gateway's only resource registration and so leaves less to port.

## Problem

The gateway runs `agents` 0.4.0, `@modelcontextprotocol/sdk` 1.26 (v1) and `@cloudflare/workers-oauth-provider` 0.10.3. The current releases are `agents` 0.34.1, `@modelcontextprotocol/server` 2.4.0 (v2) and the provider 1.4.0. On the old stack the gateway can't speak the 2026-07-28 spec, which three follow-ups need:
- Skills over MCP (`@modelcontextprotocol/server/ext/skills` supports it natively);
- connecting through URL elicitation (which runs without stored state as `inputRequired`/MRTR);
- `tokenExchangeCallback` writing rotated Google identity back to the grant.

Nothing is broken today. This is the step that unblocks those three, and none of them is part of this design.

## Chosen approach: two PRs, provider first, no behaviour change

**PR 1: workers-oauth-provider 0.10.3 → 1.4.0.** This is the risky one, because it touches live sessions.
- Set `resourceMetadata.resource` to `<gateway origin>/mcp`, computed from the same configured origin `gateway_url.ts` already uses. The provider is built at module scope, so it reads that origin through `import { env } from "cloudflare:workers"` (or the provider is built per request).
  - Prod check (2026-11-25): of 13 grants in `OAUTH_KV`, 12 carry `https://ops-bridge-gw.radicalcandor.com/mcp` and 1 carries the bare origin. With `/mcp`, that one session signs in again and the other 12 continue.
  - The headless hostname `ops-bridge.radicalcandor.com` serves only `/call` and holds no grants.
- Keep `clientRegistrationEndpoint: "/register"`, which 1.x turns off by default, and `clientIdMetadataDocumentEnabled: true`. Sign-in behaves exactly as today.
- Delete `allowPlainPKCE`, which no longer exists.
- Handle `CimdFetchError` where `lookupClient` and `parseAuthRequest` are called.
- Confirm that no `completeAuthorization` `userId` contains `:`.
- Decide whether the provider's own protected-resource metadata replaces `prm.ts`; take the provider's if it serves both well-known paths.
- Staging gate: carry one session from the 0.x deploy across the upgrade, then refresh it and make an API call. Prod deploys only after both succeed.

**PR 2: agents 0.34.1 + `@modelcontextprotocol/server` 2.4.0 + zod 4.** This changes the code's shape, not its behaviour.
- `createMcpHandler` from `agents/mcp/server`, given a factory: `() => buildServer(env, actorToken, …)`, still a fresh server per request.
- `legacy: "stateless"` (the default), so 2025-11-25 clients keep working.
- `McpServer` comes from `@modelcontextprotocol/server`. Handlers take `(args, ctx)`, and `traceparent` is read from `ctx.mcpReq._meta`.
- Zod 4 needs `z.record(z.string(), z.unknown())` in `tools.ts`.
- Remove `@modelcontextprotocol/sdk`.
- Tests pin the three contracts that matter: the 2-tool surface, `traceparent` reaching the audit header, and a 2025-11-25 client completing a tool call.
- Staging: one Claude Code session and one claude.ai session each run `verbs.list` and a write verb.

## Cut and why

- **Skills over MCP.** Jason left it out of this design; it gets a separate design, including where skills come from.
- **CIMD-only, a client allowlist, deleting `redirect_uri.ts`.** It needs claude.ai's client ID, captured from a live sign-in on the upgraded gateway. It also breaks clients that don't support CIMD. Follow-up.
- **Connecting through URL elicitation.** Whether claude.ai web offers URL mode is unconfirmed. The pasted-code flow works. Follow-up, after a live test.
- **`tokenExchangeCallback` write-back.** A real but rare failure (Google rarely rotates refresh tokens for web clients). It becomes possible after PR 1, but it is not needed for it. Follow-up.
- **MCP tasks.** 23 `finance.cash_flow.refresh` runs since the cutover, all ok, with no timeouts in the audit or in Sentry. The stateless handler doesn't support tasks anyway.
- **Upgrading wrangler and the compatibility date.** The current flags (`nodejs_compat`, `global_fetch_strictly_public`) and the 2026-07-01 date already meet the new packages' requirements.

## Open questions

- Does `server/discover` list extension capabilities on agents 0.34? Not needed until skills; check in PR 2's staging.
- `@cloudflare/vitest-pool-workers` 0.12 may need a bump to run the v2 packages. PR 2 finds out.

## Deviations

- T1 commit 60a6270 — deviation: none (review p3 "no garbage-bearer 401 assertion" folded into T2) — parked: none
- T2 commit 7608cd7 (+ 79c3b46 review comment/doc fixes) — deviation: added garbage-bearer 401 test (T1 review p3); prm.ts stale comment and whole-sentence remote-mcp.md rewrite; CIMD local-400 test failed pre-bump (plan did not predict it; 0.10.3 echoed the URL). Accepted unfixed p3s: lazy provider construction moves a hypothetical constructor error from deploy to first request; a client sending resource=<bare origin> at /authorize sees the generic redirect_uri preamble before the invalid_target message (the one expected re-sign-in) — parked: none
- T3 (no commit) — deviation: the 0.x session was created in the build session itself (charter-staging authenticated here via the human browser sign-in), so steps 6/7 calls were made by the build agent rather than the human; tail pretty-format shows outcome "Ok", not the HTTP status — refreshTokenId rotation is the proof the refresh succeeded — parked: none
- review commit 03d3786, 853cfe6 — deviation: with no usable CHARTER_GATEWAY_URL origin (unset, invalid, or refused by the provider constructor) the provider is not built; provider routes answer 503 temporarily_unavailable and PRM 500 (replaces the planned UNCONFIGURED_ORIGIN placeholder, which signed users out on refresh); docs now state /mcp works only on the canonical origin and that cutting off a grant needs its token: keys deleted too — parked: https://github.com/jasonrr/charter/issues/12 https://github.com/jasonrr/charter/issues/13 https://github.com/jasonrr/charter/issues/14 https://github.com/jasonrr/charter/issues/15 https://github.com/jasonrr/charter/issues/16

PR 2 (mcp-sdk-v2, PR #17):

- T1 commit de3be1c — deviation: none. Accepted unfixed p3s from review: the Origin test asserts only status 200 (the v2 failure it guards is a 403, so status is the signal), and `rpc()` does not assert the response id (one request per call) — parked: none
- T2 commit 9b6fdd1 (+ 8c22f75 review fixes) — deviation: two handler options beyond the plan's two. `maxSubscriptions: 0` refuses 2026-07-28 `subscriptions/listen` (review p2: the stream opened by POST and could never deliver, because the handler and its bus live for one request), pinned by a test; `onerror` logs handler-level failures that were a silent 500. A plain `npm audit fix` (lockfile only) was taken: `agents` has a non-optional peer on vite, so npm put vite 8 beside vitest's vite 5 and `npm ls esbuild` exited non-zero; `npm audit --omit=dev` now reports 0, not the 1 moderate the plan expected. `docs/remote-mcp.md` needed three more passages rewritten than the plan listed. Accepted unfixed p3s: tools/list `inputSchema` is now JSON Schema 2020-12 with no `additionalProperties: false` (unknown keys are stripped, not rejected); `server/discover` still advertises `tools.listChanged`; the GET-405 test asserts status only — parked: none
- T2 follow-up commit 7d8e2e4 — deviation: the server is built with `capabilities.tools.listChanged: false`. Staging showed Claude Code 2.1.332 (a 2026-07-28 client) asking for a subscription stream on every connection because the capability was advertised, then retrying the refusal up to four times; with the bit off it sends `server/discover`, `tools/list` and the calls, and no `subscriptions/listen`. This replaces the "still advertises `tools.listChanged`" p3 accepted above — parked: none
- T3 (no commit) — deviation: the Claude Code half ran as a fresh headless session (`claude -p`) on the sign-in `charter-staging` already held, instead of remove, re-add and a new Google sign-in; the fresh connection is what the step needed and the tail shows its `server/discover` and `tools/list`. `charter_call` with `verbs.list` exercises the call tool's gateway path with no side effect; it does not exercise a real write or the act-as path, which live in core and are untouched here. claude.ai registers nothing: it uses a client ID metadata document, so step 7's "delete the `client:` key" had no target, and its grant and token keys were deleted from staging KV instead. Both real clients speak 2026-07-28, so the legacy stateless leg is covered by the tests only — parked: https://github.com/jasonrr/charter/issues/18
- review commit c5c1e14 — deviation: two more behaviour changes accepted and documented, found by review rather than the plan: a request body over 4 MiB is answered 413 (the handler's default; the old stack had no cap), and `DELETE /mcp` answers 405 (was 200). `onerror` logs the error name and the first 500 characters of the message, because the message can echo client input. New tests pin `read_only: true` from `charter_read` (and its absence from `charter_call`) at core, and the capped log line — parked: none
