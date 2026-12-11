# Security and Privacy in Abogen

This document describes the security model, the privacy behavior, and the
known residual risks of Abogen. It is the reference for operators who expose
the web server beyond their own machine, and for contributors changing
anything that touches authentication, the filesystem, secrets, outbound
network calls, or untrusted file parsing.

Design summary, in one paragraph: Abogen is a local-first, single-operator
application. It makes no outbound connection for its core conversion work
unless the operator configured one (a remote TTS provider, an LLM endpoint,
an OPDS catalogue, Audiobookshelf, or a model/binary download). There is no
telemetry, no analytics, no crash reporting, and no account system. The web
server is hardened for LAN exposure: it fails closed without a sign-in token
on non-loopback binds, jails filesystem access in remote mode, sends stored
credentials only to the origins they were configured for, and treats book
files, catalogue feeds, and model output as untrusted input.

## 1. Threat model

Abogen defends against these adversaries, in decreasing order of importance:

1. **A malicious or hostile book file** (EPUB/PDF/text/subtitle downloaded
   from the internet): decompression bombs, XML entity tricks, script-bearing
   covers, metadata that breaks out of generated HTML/EPUB, and text that
   prompt-injects an LLM normalizer.
2. **An unauthenticated network peer** who can reach the web server on a LAN,
   a dorm network, a VPS, or through a misconfigured port forward.
3. **A malicious or compromised integration server** the operator pointed
   Abogen at (OPDS catalogue, Audiobookshelf-like server, TTS/LLM endpoint):
   steering server-side fetches to internal addresses, harvesting credentials
   via redirects or absolute links, and returning oversized or hostile
   payloads.
4. **A less-trusted holder of the shared sign-in token** (shared household or
   team token): API access is operator-equivalent by design, but it must not
   silently become OS code execution, host-secret theft, or writes outside
   the configured folders.
5. **Another local user or process on a multi-user machine**: reading
   secret-bearing settings files, uploaded books in shared temp directories,
   or abusing loopback trust.

Out of scope, documented as residual risks in section 11: a fully malicious
local user who already runs code as the operator, DNS rebinding against
operator-configured hostnames, and compromise of the operator's own machine.

## 2. Deployment modes and trust levels

| Mode | Bind | Auth default | Filesystem jail |
|---|---|---|---|
| Desktop app (`abogen`) | `127.0.0.1` only | Token generated per launch unless configured; loopback browsers auto-sign-in | Off (local machine is trusted) |
| Standalone web (`abogen-web`, `abogen-cli web`) | `127.0.0.1` by default | No token invented; **non-loopback binds refuse to start without one** (or explicit `--no-auth`) | On when bind is non-loopback |
| Docker | `0.0.0.0` inside the container | Image starts with `--random-auth-token`: a token is generated once, persisted in the `/config` volume, and its sign-in URL printed in `docker compose logs` | On |

Important consequences:

- `local_machine` (jail off, host actions such as "reveal in file manager"
  enabled) is derived from the bind host being loopback. It is never derived
  from request headers: the server runs with `proxy_headers=False` and
  ignores `X-Forwarded-*`, so a same-host reverse proxy cannot make remote
  visitors look like loopback clients. If you terminate TLS in front of
  Abogen, expect remote visitors to authenticate with the token (loopback
  auto-login requires an actual loopback client *and* a loopback Host
  header), and allow your public hostname via `ABOGEN_ALLOWED_HOSTS` or
  `--no-host-check`.
- The desktop launcher always binds loopback and needs no manual token
  handling. Its token still appears in the Chromium `--app=` command line
  (visible via `ps` to other local users) and in the sign-in URL printed at
  startup. On a multi-user host, treat the token as a local secret.

## 3. Authentication and session handling

Relevant code: `abogen/adapters/http/auth_token.py`,
`abogen/adapters/http/security.py`, `abogen/adapters/http/server.py`.

- **Token resolution precedence**: explicit `--auth-token`, then
  `ABOGEN_AUTH_TOKEN`, then a token file (`--auth-token-file` /
  `ABOGEN_AUTH_TOKEN_FILE`), then a generated-and-persisted token
  (`--random-auth-token`, stored `0600` in `<settings_dir>/auth_token`).
  A configured but missing/empty token file is a hard startup error, never
  a silent fall-back to no-auth.
- **Fail-closed binds**: binding a non-loopback address without a token
  aborts startup unless `--no-auth` was passed explicitly (which logs a
  warning). Tokens shorter than 16 characters are rejected on non-loopback
  binds (32+ characters, or the generated token, recommended).
- **Sign-in exchange**: opening `/?t=<token>` once per browser exchanges the
  token for an `HttpOnly`, `SameSite=Lax`, one-year cookie and redirects to
  a validated relative path (open-redirects, including percent-encoded
  protocol-relative forms, are rejected). Failed exchanges are rate limited
  per client address (10 failures per 60 seconds, then HTTP 429).
- **Derived session cookie**: the cookie value is
  `HMAC-SHA256(token, "abogen-session-v1")`, never the token itself.
  Auto-login and cookie theft therefore do not disclose the master token,
  and the derived value is not accepted as a bearer token. Bearer auth
  (`Authorization: Bearer <token>`) always requires the master token.
  Rotating the token invalidates every cookie. Cookies minted before this
  change (raw token as value) are still accepted once for continuity.
- **Loopback auto-login** (default on, `--no-loopback-auto-login` /
  `ABOGEN_LOOPBACK_AUTO_LOGIN=0` to disable): a same-machine browser loading
  the app via a loopback address is re-issued the session cookie
  automatically, so clearing cookies never locks the operator out. Caveat:
  on a multi-user machine any local process can obtain a session this way;
  disable it there. LAN visitors never auto-sign-in.
- **Host validation**: every request (including `/api/health`) must carry an
  allowlisted `Host` header (bind host, `127.0.0.1`, `localhost`, plus
  `ABOGEN_ALLOWED_HOSTS`). This blocks DNS-rebinding style attacks.
- **CSRF**: mutating API requests with cookie auth must carry the custom
  `X-Abogen-Client: 1` header and, when an `Origin` header is present, a
  matching origin (`Origin: null` is rejected). Cross-origin pages cannot
  set the custom header without a failing CORS preflight, and no CORS
  policy is emitted, so cross-origin reads are blocked by the browser too.
- **Token comparisons** are constant-time (`hmac.compare_digest`).
- **Startup logging**: the sign-in URL (containing the token) is printed
  once at startup by design; access logs redact `?t=` values. Treat startup
  logs and `docker compose logs` output as secret-bearing. There is no
  per-browser revocation short of rotating the token.

## 4. HTTP response hardening

Every HTTP response gets, unless the handler set its own value
(`abogen/adapters/http/security.py`):

- `Content-Security-Policy` with `default-src 'self'`, `script-src 'self'`,
  `object-src 'none'`, `base-uri 'self'`, `form-action 'self'`, and
  `frame-ancestors 'none'` (plus `X-Frame-Options: DENY`): no clickjacking,
  no third-party scripts, and book content cannot load remote trackers.
  `img-src`/`media-src` allow `blob:`/`data:` for reader-generated object
  URLs (EPUB contents, audio previews) but no remote origins. Styles allow
  `'unsafe-inline'` because the SPA uses inline style attributes; scripts do
  not (the former inline theme snippet now ships as the same-origin file
  `theme-bootstrap.js`).
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(), geolocation=()`.
- Unhandled exceptions return a generic `{"detail": "Internal server
  error"}`; details (paths, upstream bodies) stay in the server log.
  Integration endpoints return userinfo-stripped, length-capped error text.

Cover images are never served with a caller-declared content type: uploads
are validated by magic bytes, stored with the sniffed type, and served with
an allowlisted image type (`abogen/domain/cover_image.py`).

## 5. Filesystem jail (remote mode)

Relevant code: `resolve_allowed_path` in
`abogen/adapters/http/security.py`, `runtime.fs_roots`, library/drafts/jobs/
progress routers.

- In remote mode (`local_machine=False`), every API-supplied path must
  resolve (symlinks included) inside `fs_roots`: the uploads dir, the
  outputs dir, and `ABOGEN_MEDIA_ROOTS`.
- **Settings cannot widen the jail.** `book_folders` and
  `default_output_folder` are validated against `fs_roots` on PATCH and on
  backup import in remote mode, library scans ignore folders outside the
  roots, and read endpoints re-check containment against jailed roots.
  (Regression history: configured folders used to be appended to
  `fs_roots` at scan time, and folder removal never shrank the jail again.
  Both behaviors are gone and covered by tests.)
- **Draft commit** validates every candidate output folder (request
  overrides, draft options, saved default) through the jail and rejects
  `save_to_desktop` in remote mode; direct jobs do the same. In local mode
  the operator's own folder choices are trusted.
- **Progress writes** only target audio files inside configured, jailed
  book folders; a caller-supplied `audio_path` outside them is ignored
  rather than writing a sidecar next to arbitrary host files.
- **Book sidecars** (`.abogen.json` shipped with downloaded books) cannot
  point cover/subtitle/epub paths outside the book's own directory, and
  the library endpoints re-validate resolved paths (symlinks included)
  before serving. A sidecar in a shared bundle is data, not a path oracle.
- Uploads stream to a per-process `0700` temp directory
  (`get_ephemeral_upload_dir`) with size caps (`ABOGEN_MAX_UPLOAD_MB`,
  default 2048 MB; covers default 25 MB), HTTP 413 on excess, and cleanup on
  every failure path. Filenames are basenamed and UUID-prefixed.

## 6. Secrets: storage, masking, export/import

- **At rest**: `config.json` (LLM key, Audiobookshelf token, Calibre
  password), `api_providers.json` (literal provider keys and headers), and
  the generated auth token are written owner-only (`0600`, atomic
  temp-file-plus-replace). Voice-profile and speaker-config files are also
  chmodded `0600` after writes. Recommended extra step on multi-user hosts:
  keep the settings directory itself private and prefer env references.
- **Env references**: provider keys and headers may be stored as
  `{env:VAR}` / `$VAR` references and are resolved server-side only.
  `ABOGEN_*` variables never resolve into provider secrets, so a provider
  config cannot exfiltrate the server's own sign-in token or settings to
  an attacker-controlled endpoint.
- **Masking**: settings and provider API responses mask secrets; provider
  *custom headers* are masked by header-name pattern (whole-token match on
  `authorization`, `auth`, `token`, `secret`, `password`, `credential`,
  `cookie`, `key`, `apikey`), which covers `x-goog-api-key`, `xi-api-key`,
  `Ocp-Apim-Subscription-Key`, and arbitrary `X-Custom-Auth` values. Saving
  a masked/empty value back preserves the stored secret instead of
  overwriting it with the mask. Masks reveal a short prefix/suffix by
  design; treat API responses as operator-only.
- **Backups**: settings backup exports blank all of the above secrets
  (env references survive, since they are not secret material). On import,
  literal provider keys and sensitive header values are stripped
  unconditionally (existing local values are preserved; new providers
  require re-entering the key) so a shared backup cannot silently repoint
  a provider at an attacker server with attacker keys. Import is
  transactional with rollback. Note exports still contain operational data
  (base URLs, usernames, library IDs, pronunciations including free-text
  notes/context): share backups only with people who may see that.

## 7. Outbound network behavior (privacy inventory)

Abogen itself has no telemetry, analytics, crash reporting, ads, or
account/phone-home code. The frontend loads no third-party resources (fonts
are self-hosted) and every fetch is same-origin. The only outbound calls
are the ones below; each happens only when the operator uses that feature.

| Destination | When | Data sent |
|---|---|---|
| Configured TTS API provider (`api.openai.com`, `api.groq.com`, `api.elevenlabs.io`, `*.tts.speech.microsoft.com`, `texttospeech.googleapis.com`, `generativelanguage.googleapis.com`, `api.cartesia.ai`, `api.deepgram.com`, or any operator `base_url`, including `localhost` servers) | Conversion with that provider selected; connection tests | **Book text chunks** as the synthesis payload, model/voice/speed, the provider key in its provider-specific header. Discovery sends only the key. |
| Configured LLM endpoint (OpenAI-compatible / Ollama) | Only when apostrophe mode is `llm`; model list/preview on demand | Per sentence, only sentences containing an apostrophe character are sent (prefiltered locally). Custom prompts using `{{paragraph}}`/`{{text}}` send more context. Bearer key unless the key is the literal `ollama`. |
| Audiobookshelf server (operator `base_url`) | Test/folders on demand; manual send; auto-send if enabled | Bearer token; title search queries; on upload the audiobook file plus optional cover, subtitles, and metadata. |
| Calibre OPDS server (operator `base_url`) | Browsing/searching/importing | Basic-auth credentials (same-origin only, see section 8), search terms, feed/download GETs. Returns book bytes stored locally as a draft. |
| Hugging Face Hub | Kokoro/Supertonic model and voice downloads when not cached | Repo/file identifiers, IP, timing. No book text. Telemetry disabled (`HF_HUB_DISABLE_TELEMETRY=1`); Abogen's own downloads are pinned to a Kokoro revision (section 9). |
| spaCy model download | Only when a spaCy model is missing and offline mode is off | Model name, IP. Model names are fixed, never user input. |
| `static_ffmpeg` binary download | Only when no system ffmpeg exists and offline mode is off | Platform, IP. See residual risk in section 11. |
| GitHub raw `VERSION` file (legacy PyQt GUI only) | Startup/manual, only if the operator enables "Check for Updates" (off by default) | GET only: IP, user agent, timing. |
| Loopback health check | Desktop launcher | `http://127.0.0.1:<port>/api/health`, local only. |

**Strict Offline Mode** (`disable_kokoro_internet`): blocks Hugging Face,
spaCy, and FFmpeg downloads only. It does not block operator-configured
providers, LLM, OPDS, or Audiobookshelf endpoints: those are features the
operator explicitly configured, and their traffic contains book text.

Other privacy notes:

- Book text is processed in memory by the web runtime (job/draft stores are
  non-persistent there); uploaded EPUB/PDF bytes live in the private
  ephemeral upload dir until the draft is deleted, committed, or expires.
- Playback progress is stored in `.abogen.json` sidecars next to the books.
- Pronunciation entries may contain free-text notes/context and are included
  in settings backups (see section 6).
- The original-EPUB reader view runs in a sandboxed iframe
  (`allow-same-origin` only, no scripts) under the app CSP, which also
  blocks remote subresources such as tracker pixels embedded in a book.

## 8. SSRF and credential-forwarding rules

Relevant code: `abogen/domain/url_guard.py`, the integration clients, and
the test-connection endpoints.

- Every outbound base URL must be `http`/`https` with a host. Cloud
  metadata and link-local addresses (`169.254.169.254`, `169.254.170.2`,
  `fd00:ec2::254`, `100.100.100.200`, `metadata.google.internal`,
  `169.254.0.0/16`, `fe80::/10`, unspecified addresses) are blocked for all
  integrations. Private/LAN and loopback addresses remain allowed because
  local TTS/LLM/Calibre servers are a headline feature.
- **Saved credentials are origin-locked.** The "test connection" endpoints
  accept a caller-supplied base URL; when the secret would come from saved
  settings (`use_saved_*` fallbacks, LLM key fallbacks), the target origin
  must match the configured origin or the request is rejected. Entering a
  key explicitly for that request remains allowed (it is the caller's own
  credential for that server).
- **OPDS**: feed/navigation hrefs (caller-supplied `?href=`, catalogue
  links, pagination, search crawling, OpenSearch templates) must stay on
  the configured catalogue origin. Book *download* hrefs may be
  cross-origin (public-domain archives), but downloads never carry
  catalogue credentials: the `Authorization` header is attached only to
  same-origin requests, redirects are followed manually hop-by-hop with
  re-validation, and responses are size-capped (feeds 10 MB, downloads
  2 GiB).
- **LLM client**: redirects strip credential headers on cross-origin hops,
  refuse https-to-http downgrades, block metadata targets, clamp timeouts
  (1-120 s), cap response size, and truncate error bodies. Provider clients
  similarly scrub resolved key *and* header secrets plus URL userinfo from
  error text.
- Audiobookshelf does not follow redirects at all, and its item/library/
  folder identifiers are URL-quoted before interpolation into paths.

Known limit: hostname-based checks cannot stop DNS rebinding (a public
hostname resolving to a private IP at connect time). Closing that would
require validating inside the transport at connect time; for a
local-first app this is documented residual risk (section 11). The
operator-configured origin lock does prevent a *different* host from being
substituted after configuration.

## 9. Untrusted input handling

- **EPUB**: archives are preflighted (`validate_epub_archive` in
  `abogen/utils.py`) before ebooklib loads them: entry count, per-entry
  size, and total decompressed size are capped (10k entries, 1 GiB/entry,
  4 GiB total). Library scanning caps entries scanned and OPF size (16 MB)
  so merely listing a folder cannot balloon memory. No code path extracts
  zip entries to disk, so there is no zip-slip surface.
- **XML**: OPDS feeds reject DTD internal subsets; NCX/OPF parsing keeps
  lxml/ElementTree defaults (external entities are not resolved) and inputs
  are now size-bounded.
- **PDF**: first-page cover rendering clamps the pixmap zoom to the page
  size, so a crafted giant mediabox cannot force a huge allocation.
  Encoding detection samples at most 1 MB.
- **Uploads**: streamed with caps and failure cleanup (section 5);
  corrupt archives produce clean 400s without leaking temp files.
- **Covers**: magic-byte sniffing only (section 4); filename extensions are
  not trusted.
- **LLM output**: model-returned regex replacements are capped (20 per
  sentence, 200-char pattern/replacement), catastrophic nested-quantifier
  patterns are rejected, matches must be token-sized (non-empty, at most
  64 chars), and flags are allowlisted. A prompt-injected model can still
  waste API quota, but cannot hang the process with unbounded regexes or
  rewrite whole sentences.
- **Generated files**: ffmpeg/ffmetadata and EPUB3 export escape all
  book-derived values; output filenames are sanitized (separators, control
  characters, Windows reserved names, length) and collision-uniquified.
- **Subprocess calls** are argv-list form everywhere (no shell). Finite
  ffmpeg helper invocations have timeouts with kill-on-expiry; the
  streaming audio sink bounds only its finalization wait (an in-progress
  conversion is legitimately long-lived). Legacy PyQt speed/cover paths
  format numbers from floats and contain the `<<METADATA_COVER_PATH>>`
  book tag to image files next to the book.

## 10. Plugins and supply chain

- **Plugins are fully trusted code.** A plugin's `__init__.py` executes
  in-process with the operator's privileges at discovery time; there is no
  sandbox and no signing. Only install plugins from sources you trust.
  Search locations: the shipped `plugins/` directory (package-relative
  only: a `plugins/` folder in the current working directory is *never*
  loaded implicitly, so launching Abogen inside a downloaded folder cannot
  execute planted code), the settings-dir `plugins/` folder, and
  `ABOGEN_PLUGINS_DIR`. User-loaded plugins are logged at INFO.
- The **scaffold endpoint** (`POST /api/providers/scaffold`) generates a
  starter plugin from operator-supplied name/description/author. Values are
  embedded exclusively via `repr()` with length and control-character
  validation, so scaffolded fields cannot break out of string literals
  into code. (This closed a verified code-injection path in the 2026
  hardening pass; regression tests pin the templating with hostile inputs.)
- **Models**: Supertonic is pinned to a fixed Hugging Face revision.
  Abogen's own Kokoro downloads (model manager, voice cache, PyQt
  pre-download, and a pinned pre-fetch before `KPipeline` starts) use the
  pinned revision in `abogen/domain/model_paths.py`
  (`KOKORO_REPO_REVISION`). Residual: upstream `KPipeline` itself has no
  revision parameter and resolves the repo's main branch for its internal
  downloads when no cached file is found; weights are loaded with
  `weights_only=True` upstream, so a swapped weights file cannot achieve
  pickle code execution, but a swapped config/weights set would not be
  detected. Bump the pin deliberately when upgrading.
- **Python dependencies** are declared in `pyproject.toml`;
  `static_ffmpeg` is capped `<4.0`. Its first-run binary download is the
  documented residual risk in section 11.
- **Frontend**: `npm audit` is clean; `@xmldom/xmldom` (transitive via
  epubjs, used to parse EPUB XML in the reader) is forced to a patched
  release via `overrides` in `frontend/package.json`. The epubjs iframe is
  sandboxed without script execution.
- **CI/Docker**: GitHub Actions are pinned by full commit SHA with
  least-privilege `permissions:` and `persist-credentials: false`; the
  publish workflow pushes only on explicit input and uses the root
  `Dockerfile`. The Docker image runs as a non-root user with
  `no-new-privileges`. Base images and pip installs in the `Dockerfile`
  are tag/version based rather than digest pinned; treat rebuilds as
  fetching current upstream packages, and consider pinning digests for
  high-assurance deployments.

## 11. Known residual risks (honest list)

1. **Startup logs contain the sign-in URL.** Anyone with the logs (or the
   desktop Chromium command line via `ps`) can sign in until the token is
   rotated. Mitigated by derived cookies for everything *after* sign-in,
   but the initial URL is the credential by design.
2. **Plain HTTP on the LAN is sniffable.** Cookie flags include `Secure`
   only when the effective scheme is https. For untrusted networks,
   terminate TLS in a reverse proxy or use a VPN/Tailscale-style overlay.
   The one-year cookie is a bearer session: a stolen cookie works until
   expiry or token rotation, though it no longer reveals the master token.
3. **Shared token = shared operator.** Anyone with the token (or a minted
   session via loopback auto-login on a shared host) can run jobs, spend
   configured provider credits, and change settings within the jail. The
   hardening in this document keeps that from becoming host code execution
   or secret exfiltration, but it is still full application access.
4. **DNS rebinding** against operator-configured hostnames is not closed
   (section 8). Literal metadata/link-local targets are blocked.
5. **`static_ffmpeg` downloads an unsigned executable zip** from a mutable
   upstream branch when no system ffmpeg exists and offline mode is off.
   Prefer a system ffmpeg, or enable Strict Offline Mode (which also
   requires you to provide ffmpeg yourself). This is upstream behavior
   Abogen cannot checksum without a vendored binary.
6. **Kokoro `KPipeline` main-branch resolution** (section 10): Abogen pins
   its own downloads and pre-fetches the pinned revision, but upstream's
   internal unpinned lookup remains. Weights-only loading prevents pickle
   RCE from a swapped file.
7. **Provider redirect forwarding**: TTS providers use a shared HTTP client
   with redirect following; cross-origin redirects strip `Authorization`
   (httpx default) but custom secret headers are not stripped per-hop.
   Exploiting this requires the configured provider endpoint itself to
   redirect cross-origin, at which point it already received the key on
   the first hop. OPDS and LLM clients do not have this residual.
8. **TLS verification toggles**: Audiobookshelf/Calibre settings allow
   disabling certificate verification (for self-signed LAN servers). With
   verification off, credentials and catalogue content are MITM-exposed.
   Prefer fixing the certificate; use the toggle only on trusted LANs.
9. **Legacy PyQt GUI** shares the hardened core for conversion but is not
   the default shell; its preview HTML now escapes metadata, its
   update check is opt-in (off by default), and its book-embedded cover
   tag is contained. It has no network server of its own.

## 12. Operator checklist

- Bind loopback unless you need LAN access; if you bind beyond loopback,
  use a long token (or `--random-auth-token`) and never share startup logs.
- In Docker: keep the generated token in the `/config` volume, publish the
  port on a specific interface when possible
  (`127.0.0.1:8808:8808` for local-only), and set `ABOGEN_AUTH_TOKEN` if you
  manage the token yourself. Do not override the command with `--no-auth`
  on any network you do not fully trust.
- Put book folders under `ABOGEN_MEDIA_ROOTS`, uploads, or outputs when
  running in remote mode; the jail cannot be widened from the UI.
- Prefer `{env:VAR}` references over pasted keys on multi-user hosts.
- Treat settings backups as operationally sensitive (section 6).
- Disable loopback auto-login on shared machines.
- Use TLS (reverse proxy or overlay VPN) for any non-LAN exposure, and
  re-check `ABOGEN_ALLOWED_HOSTS` for your public hostname.
- Only add plugin directories and integration servers you trust; plugins
  are code, integrations receive book text or credentials by design.

## 13. Reporting a vulnerability

Please report suspected vulnerabilities privately through GitHub's private
vulnerability reporting on the project repository rather than opening a
public issue with exploit details. Include the deployment mode (desktop,
LAN web, Docker), the affected endpoint or file, and a minimal reproduction.

---

*Hardening history: the controls above were introduced or verified in the
December 2026 security audit (scaffold code injection, fail-open LAN binds,
filesystem-jail bypasses via settings/draft-commit/progress/sidecars, OPDS
SSRF and credential forwarding, unmasked provider headers, secret-file
permissions, parser/upload resource limits, plugin CWD loading, epubjs
xmldom advisories, and missing response headers). Regression coverage lives
in `tests/test_security_hardening.py` plus the existing security suites
(`test_security_loopback_login.py`, `test_http_api_contract.py`,
`test_auth_token_resolution.py`).*
