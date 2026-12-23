# Private browser worker

This is a separate, optional internal service for normal first-party Pinduoduo H5 login and read-only response capture. It does not implement or outsource `anti_content`, solve CAPTCHA, automatically send login SMS, or modify shopping orders. A runnable worker and synthetic tests do not establish real-account or NAS compatibility; those checks remain separate.

Run the synthetic tests without installing a browser:

```sh
node --test browser-worker/tests/*.test.mjs
```

The Docker image and npm package are both pinned to Playwright **1.64.0**. The image already supplies the matching browser; `npm install` installs its Node library. The worker lazily starts headless Chromium when an authorized account operation needs it. Each account has a separate nonpersistent `BrowserContext`; only encrypted, validated snapshots survive restarts. No CDP/debugging endpoint is enabled or published.

## Resource lifecycle

Saved PDD accounts load only their validated restore metadata. They do not own
permanently open pages. Each ordinary query restores that account in an isolated
context and closes it on success or failure; only already validated session
updates are persisted. A confirmed login closes its page after the encrypted
generation is committed, while its bounded confirmation proof remains available
for replay/ACK. Unconfirmed official login pages remain open until human
completion, replacement, expiry, or shutdown.

PDD and JD share one Chromium owner and a budget of **three active contexts**.
JD login and recent-order checks count toward that same budget. Context creation
and engine retirement are serialized so an idle sweep cannot interrupt a login
or query. With no live context, Chromium retires after 15 seconds of inactivity;
the 15-second maintenance tick bounds normal cleanup to about 15–30 seconds.
The next operation restores its existing encrypted session without requiring a
new login. Internal FIFO promises retain only completion, not prior response
bundles, screenshots, credentials, or closed page objects.

These are lifecycle guarantees, not a fixed memory or login-duration promise.
Container CPU/RAM/PID limits belong to deployment configuration. Synthetic local
Chrome tests and NAS resource measurements are recorded separately; neither
substitutes for authorized-account validation.

Create the two private host directories as the NAS user (UID/GID `1000:1000`) before starting Docker. They must be writable only by that owner. The worker runs as `1000:1000`, creates parent directories with mode `0700`, and creates its keys/snapshots with mode `0600`.

- `/control/rpc.key`: **32 raw random bytes**. The main app reads the shared control volume read-only and sends its lowercase `.hex()` value in `X-Parcel-Browser-Key`. Do not put the key in a URL, frontend response, command line, source package, or log.
- `/profiles/state.key`: a separate 32-byte AES key. Account snapshots are AES-256-GCM encrypted with a fresh nonce and account-bound authenticated data. They include `storageState({indexedDB:true})`, necessary official-origin session storage, generation, and stable browser metadata.
- `/profiles/<opaque-account-id>.state.enc`: encrypted snapshot; the account identifier must be an internal ID, never a phone number. Temporary login contexts cannot overwrite a verified snapshot before a valid official order-list response and generation CAS succeed.

Mount `./data/browser-control:/control` and `./data/browser-profiles:/profiles` into this worker. Mount the control directory **read-only** into the main application. Connect both services to a normal Docker bridge with official-site outbound access. **Do not publish port 18767 to the NAS host, expose browser/CDP ports, or share a browser profile with another account.** Recommended container settings include `restart: unless-stopped`, `shm_size: 512mb`, `no-new-privileges:true`, and dropped Linux capabilities. The main app contacts the Docker service name, such as `http://browser-worker:18767`.

## Internal RPC

Except `GET /healthz` (`{"ok":true}` only), every route requires the shared key header and rejects browser `Origin` requests. There is no Cookie export endpoint. Responses and screenshots use `Cache-Control: no-store`.

| Method and path | Input / result |
| --- | --- |
| `GET /v1/resources` | Fixed boolean/counter snapshot only: Chromium running, live/max contexts, idle budget, PDD/JD active work counts; no IDs, URLs, state, credentials, or new browser/platform operation |
| `POST /v1/accounts/{id}/login` | `{}` → opaque 48-hex `challenge_id`, `status`, message, `viewport:{width:390,height:844}`, `expires_in:900` |
| `GET /v1/auth/{challenge}/frame` | PNG bytes of the temporary official login page |
| `POST /v1/auth/{challenge}/input` | A human-requested bounded input, as below |
| `POST /v1/auth/{challenge}/check` | `{}` → `authenticated:false` and prompt, or `authenticated:true,status:'confirmed',generation` after valid official orders |
| `POST /v1/accounts/{id}/sync` | `{generation:<integer>}` → capture bundle below |
| `POST /v1/accounts/{id}/assistant-sync` | `{generation:<integer>}` → private sanitized logistics-assistant bundle; scopes validated again by main |

Input is restricted to `{kind:'click',x,y}`, `{kind:'drag',from:{x,y},to:{x,y}}`, `{kind:'type',text}` (1–256 characters), or `{kind:'key',key}`. Supported keys are Backspace, Delete, Tab, Enter, Escape, arrows, Home, End, Control+A, and Meta+A. There are no arbitrary URL, JavaScript, selector, filesystem, or browser-control arguments. Inputs are never logged. Verification is completed by the account holder on the official page; the worker supplies no automatic answer.

The sync bundle is private RPC data, never a public API response:

```text
{schema_version:1, provider:'pdd', account_id, generation, captured_at,
 authenticated:true, status:'ready'|'partial', complete,
 orders:[rawOrder], details:[{order_sn,raw}],
 shipments:[{order_sn,kind:'shipping'|'split',raw}],
 pages:[{endpoint,page,request_page,observation_page,offset,next_offset,next_offset_source,count,terminal,success}],
 warnings:[controlledMessage]}
```

The browser opens the official `orders.html?type=0`, scrolls normally, and observes first-party list/detail/shipping responses. It navigates only recognized official read-only pages and the official logistics links; it never manufactures API signatures. `page` and `request_page` both preserve the real request value (official cursor pagination may keep it at one); only `observation_page` is a capture sequence. `offset` is the real request cursor. `next_offset` preserves the official response cursor: the last raw order's `offset` for v4, or response `offset`/last `order_sn` for the documented v3 fallback. It is never inferred from the next request. The first page must be real page one with an initial empty or official-zero cursor; later pages require actual page progression or a matching, advancing response cursor. An isolated later empty page cannot prove complete empty history. A short page, timeout, maximum page count, repeated cursor, or scrolling without a new response never proves completion. Only a successful explicit empty `orders` page after that valid sequence currently supplies terminal evidence; contradictory or unknown `has_more`/`hasMore` flags are rejected. Additional official end-state shapes require separate verification before enabling them. Incomplete details or package expansion remain partial. The Python provider independently validates and parses this raw data.

Errors are sanitized `{kind,message}` with non-2xx HTTP status: `auth_expired` 401, `verification_required`/`stale_generation` 409, `rate_limited` 429, and schema/upstream failures 502. They do not delete another account or overwrite a prior verified snapshot. Authentication or verification returns promptly from sync instead of waiting for human action while holding the main app's query queue.

Account login challenges expire after 15 minutes. New login challenges supersede older challenges for that same account. The per-account generation is checked before a temporary context can replace the encrypted snapshot. A restart restores only the most recently validated encrypted state; normal successful queries save renewed state. This persistence does not guarantee permanent login or fixed platform session duration.

All `control`, `profiles`, keys, screenshots, browser state, raw responses, and real account fixtures are private runtime material and must remain outside source packages. No GPL source was copied; protocol facts were independently recorded from the official public H5 assets in the research notes.

## Scoped logistics assistant (worker 0.1.24)

The assistant reads only the two fixed official H5 search/pickup pages and four confirmed read-only business POSTs. It creates a fresh service-worker-blocked context after successfully closing any old owned context; closing failures retain their resource lease and refuse another context. Captured response bodies drain before a generation fence, clone and coverage assessment. A current pickup inventory requires strict SSR membership, explicit count and unique complete waybills. First-screen receive results are always partial.

Assistant mode deliberately does not take or save a new storage snapshot. Existing login and shopping snapshot paths remain separate. This avoids an old asynchronous save overwriting newer authorization, and provides no automatic-renewal or permanent-session promise. Declared logistics and product text is preserved up to 300 characters; invalid or longer declared text is a controlled schema failure rather than silently dropping a possible physical terminal. Private scope and inventory markers are not public snapshot fields.
