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
on non-loopback binds, jails filesystem access in remote mode, binds stored
credentials to the origin they were configured for (clearing them when the
origin changes), rejects environment-variable references submitted through
API or backup imports, and treats book files, catalogue feeds, `.env` files
in downloaded folders, and model output as untrusted input.

## 1. Threat model

Abogen defends against these adversaries, in decreasing order of importance:

1. **A malicious or hostile book file or downloaded folder** (EPUB/PDF/text/
   subtitle downloaded from the internet, or a `.env` next to it):
   decompression bombs, XML entity tricks, script-bearing covers, metadata
   that breaks out of generated HTML/EPUB, text that prompt-injects an LLM
   normalizer, and environment files that try to redirect settings, plugins,
   storage, auth, or bind addresses.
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
   voice recordings, logs, or abusing loopback trust.

Out of scope, documented as residual risks in section 11: a fully malicious
local user who already runs code as the operator, DNS rebinding against
operator-configured hostnames, and compromise of the operator's own machine.

## 2. Deployment modes and trust levels

| Mode | Bind | Auth default | Filesystem jail |
|---|---|---|---|
| Local server (`abogen`) | `127.0.0.1` only | Token generated per launch unless configured; loopback browsers auto-sign-in | Off (local machine is trusted) |
| Standalone server (`abogen-server`) | `127.0.0.1` by default | No token invented; **non-loopback binds refuse to start without one** (or explicit `--no-auth`) | On when bind is non-loopback |
| Docker | `0.0.0.0` inside the container | Image starts with `--random-auth-token`: a token is generated once, persisted in the `/config` volume, and its sign-in URL printed in `docker compose logs` | On |

Important consequences:

- **Blank bind hosts normalize to loopback.** An empty or whitespace
  `ABOGEN_HOST` or `--host` value is normalized to `127.0.0.1` before the
  auth check, host allowlist, port probe, and Uvicorn bind. Blank is never
  treated as loopback for the auth bypass check and is never turned into
  `0.0.0.0`.
- **Startup environment loading.** An auto-discovered `.env` in the current
  working directory is treated as untrusted input: it can only add
  non-sensitive variables with `setdefault` (existing environment wins).
  Keys starting with `ABOGEN_`, `LD_`, `DYLD_`, `PYTHON`, or `XDG_`, plus
  `PATH`, `HOME`, `HF_HOME`, `HF_HUB_CACHE`, `TRANSFORMERS_CACHE`, `TMPDIR`,
  `TEMP`, `TMP`, `VIRTUAL_ENV`, `CONDA_PREFIX`, `SSL_CERT_FILE`,
  `REQUESTS_CA_BUNDLE`, and `CURL_CA_BUNDLE` are skipped. An explicit file
  named by `ABOGEN_ENV_FILE` is operator-controlled and loads normally
  (existing environment variables still take precedence).
- `local_machine` (jail off, host actions such as "reveal in file manager"
  enabled) is derived from the bind host being loopback. It is never derived
  from request headers: the server runs with `proxy_headers=False` and
  ignores `X-Forwarded-*`, so a same-host reverse proxy cannot make remote
  visitors look like loopback clients. If you terminate TLS in front of
  Abogen, expect remote visitors to authenticate with the token (loopback
  auto-login requires an actual loopback client *and* a loopback Host
  header), and allow your public hostname via `ABOGEN_ALLOWED_HOSTS` or
  `--no-host-check`.
- The local launcher (`abogen`) always binds loopback and needs no manual
  token handling. Its token appears in the launch URL opened in the
  browser (browser history) and in the sign-in URL printed at startup.
  On a multi-user host, treat the token as a local secret.

## 3. Authentication and session handling

Relevant code: `abogen/adapters/http/auth_token.py`,
`abogen/adapters/http/security.py`, `abogen/adapters/http/server.py`,
`abogen/utils.py`.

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
- **Derived session cookie**: every minted cookie carries
  `HMAC-SHA256(token, "abogen-session-v1")`, never the token itself.
  Auto-login and cookie theft therefore do not disclose the master token,
  and the derived value is not accepted as a bearer token. Bearer auth
  (`Authorization: Bearer <token>`) always requires the master token.
  Rotating the token invalidates every cookie.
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
- **Startup logging and private logs**: the sign-in URL is printed to the
  console once at startup by design. The persistent rotating log file is
  created owner-only (`0600`) inside a `0700` log directory, redacts
  `?t=`/`&t=` tokens from formatted lines, and excludes `job.log` records
  that may contain book-text previews (those remain console-only). Uvicorn
  access logs also redact tokenized URLs. Treat the console and
  `docker compose logs` output as secret-bearing; the local log file does not
  contain the launch token or book-text snippets. There is no per-browser
  revocation short of rotating the token.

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
  not (the theme bootstrap ships as the same-origin file
  `theme-bootstrap.js`).
- `X-Content-Type-Options: nosniff`, `Referrer-Policy: no-referrer`,
  `Permissions-Policy: camera=(), microphone=(self), geolocation=()`. The
  same-origin microphone permission is required for browser voice capture
  features; camera and geolocation stay disabled.
- **Sensitive responses are not cached.** Cloned-voice audio, library
  audio/EPUB/cover streams, job artifacts, live chunks, job logs and covers,
  draft covers, settings exports, voice preview/processing responses, and
  Listen-Only sentence audio send `Cache-Control: private, no-store` or
  `Cache-Control: no-store` so browsers and shared proxies do not retain book
  audio, book text, or credentials.
- Unhandled exceptions return a generic `{"detail": "Internal server
  error"}`; details (paths, upstream bodies) stay in the server log.
  Integration endpoints return userinfo-stripped, length-capped error text,
  and provider errors scrub resolved keys, header secrets, and URL userinfo.

Cover images are never served with a caller-declared content type: uploads
are validated by magic bytes, stored with the sniffed type, and served with
an allowlisted image type (`abogen/domain/cover_image.py`).

## 5. Filesystem jail (remote mode)

Relevant code: `resolve_allowed_path` and upload helpers in
`abogen/adapters/http/security.py`, `runtime.fs_roots`, library/drafts/jobs/
progress/system routers, and `abogen/application/book_sidecar.py`.

- In remote mode (`local_machine=False`), every API-supplied path must
  resolve (symlinks included) inside `fs_roots`: the uploads dir, the
  outputs dir, and `ABOGEN_MEDIA_ROOTS`.
- **Settings cannot widen the jail.** `book_folders` and `output_folder` are
  validated against `fs_roots` on PATCH and on backup import in remote mode,
  library scans ignore folders outside the roots, and read endpoints
  re-check containment against jailed roots.
- **Draft commit and direct jobs.** Draft commit validates every candidate
  output folder (request overrides, draft options, saved default) through the
  jail and rejects `save_to_desktop` in remote mode; direct jobs do the same.
  Direct-text jobs without an explicit output folder route to the runtime's
  configured outputs root, never to the process working directory. In local
  mode the operator's own folder choices are trusted.
- **Progress writes** only target audio files inside configured, jailed book
  folders; a caller-supplied `audio_path` outside them is ignored rather than
  writing a sidecar next to arbitrary host files.
- **Book sidecars** (`.abogen.json` shipped with downloaded books) cannot
  point cover/subtitle/epub paths outside the book's own directory. A
  project layout with `audio/` may reference generated siblings under
  `subtitles/`, `metadata/`, and the project root EPUB only; symlinks are
  resolved and the library/reader endpoints revalidate paths before serving.
  A sidecar in a shared bundle is data, not a path oracle.
- **Upload cleanup and caps.** Uploads stream in 1 MiB chunks to a per-process
  `0700` temp directory (`abogen-uploads-*`), with size caps
  (`ABOGEN_MAX_UPLOAD_MB`, default 2048 MB; covers default 25 MB), HTTP 413
  on excess, and cleanup on every failure path. The directory and its files
  are removed on runtime close, and startup sweeps stale `abogen-uploads-*`
  directories older than 24 hours only when they are owned `0700`
  directories of the current user (never following symlinks and skipping the
  active directory). Retried or regenerated jobs share ownership of an
  ephemeral source so deleting one job never unlinks a file another job still
  needs.
- **Clone reference uploads** are read in bounded chunks with a 50 MB cap,
  reject oversized payloads with HTTP 413 before reading them all, and always
  close the upload so its spool file is released immediately. OPDS imports
  also delete their temp file on any parse or metadata failure.
- **Path injection guards.** Model selectors must be catalogue/variant IDs,
  advertised repository IDs, or existing paths inside configured model
  folders; external paths are rejected for previews and jobs. Stored and
  HTTP-supplied provider parameters are filtered to drop path/file/dir keys
  (`clone_audio_path`, `clone_transcript`, `model_path`, `audio_path`,
  `reference_audio_path`, `voice_path`, and any `*_path`/`*_dir`/`*_file`/
  `*_directory` key), so saved provider params cannot smuggle host files into
  an engine. Voice specs reject filesystem paths; voice loading accepts voice
  IDs/formulas only.
- **Clear-cache safety.** `POST /api/system/clear-cache` is local-only and
  removes only app-owned ephemeral cache entries (`preview_cache`,
  `tts_preview_cache`, `voice_previews`, `ephemeral`, `ephemeral_cache`,
  `tmp`, `temp`, and temp/cover file patterns), plus the in-memory preview
  caches. Outputs, downloaded models/Hugging Face cache, uploads, and other
  user or cache-root files are preserved; symlinks are unlinked rather than
  followed.
- **Remote path redaction and root aliases.** In remote mode the capabilities
  and filesystem-root endpoints expose opaque root aliases derived from the
  root directory names (with numeric suffixes on collision) instead of
  absolute host paths; `fs/list` and `fs/mkdir` accept those aliases and
  return aliased or relative paths. Library, job, activity, provider,
  cloned-voice, and Hugging Face token responses redact host paths (relative
  paths, basenames, or omitted local path fields), and plugin load errors
  replace the original plugin directory with `<plugin>`. Local mode keeps
  real host paths for the operator.

## 6. Secrets: storage, origin binding, masking, export/import

- **At rest**: owner-only `0600` atomic writes (temp file plus replace, with
  fsync where supported) protect `config.json` (LLM key, Audiobookshelf
  token, Calibre password), `api_providers.json` (literal provider keys and
  headers), the generated auth token, `voice_profiles.json`,
  `speaker_configs.json`, `pronunciations`/`overrides.json`,
  `huggingface_token.json`, `designed_voices.json` plus anchor metadata/audio,
  cloned-voice `meta.json` and reference WAVs, `activity.json`, `config`
  backups, and `.abogen.json` book sidecars. Cloned and designed voice
  directories are `0700`; the log directory is `0700` with a `0600` log file;
  the ephemeral upload directory is `0700`. Failed atomic writes clean up
  their temp files. Recommended extra step on multi-user hosts: keep the
  settings directory itself private and prefer env references in local
  config files.
- **Credential origin binding**: API provider keys/headers, the LLM API key,
  Audiobookshelf tokens, and Calibre passwords are bound to the origin
  (scheme, host, port) of their configured `base_url`. Changing a base URL
  to a different origin clears the stored secret (provider upsert/import,
  settings PATCH, and backup import); same-origin path changes keep it, and
  empty/masked round-trips preserve the stored secret only on the same
  origin. Masked placeholders are cleared rather than stored literally on an
  origin change, and an explicitly entered new secret for the new origin is
  accepted.
- **Environment references**: supported syntax is a full anchored uppercase
  shell-style name matching `[A-Z_][A-Z0-9_]*`, either `{env:VAR}` or
  `$VAR`. Partial strings, lowercase names, and password-like literals such
  as `$ecret` or `$2y$...` are literal values and are masked as secrets, not
  resolved as references. Local operator-owned config files (`config.json`,
  `api_providers.json`) may use env references; they resolve server-side
  only for the configured provider. `ABOGEN_*` variables never resolve into
  provider secrets, so a provider config cannot exfiltrate the server's own
  sign-in token or settings. Environment references are rejected for secrets
  submitted through API writes, provider config imports, settings PATCH,
  connection tests, and backup imports, so untrusted input cannot point a
  provider or integration at arbitrary host environment variables. The
  provider test endpoint may use a saved env reference from local config only
  against that provider's configured origin.
- **Masking**: settings and provider API responses mask literal secrets;
  provider custom headers are masked by header-name pattern (whole-token
  match on `authorization`, `auth`, `token`, `secret`, `password`,
  `credential`, `cookie`, `key`, `apikey`), which covers
  `x-goog-api-key`, `xi-api-key`, `Ocp-Apim-Subscription-Key`, and arbitrary
  `X-Custom-Auth` values. Saving a masked/empty value back preserves the
  stored secret on the same origin instead of overwriting it with the mask.
  Env references stay readable as references. Masks reveal a short
  prefix/suffix by design; treat API responses as operator-only.
- **Backups**: settings backup exports blank literal LLM/integration secrets
  and literal provider keys/sensitive header values; provider env references
  survive export because they are configuration rather than secret material.
  On import, literal provider keys and sensitive header values are stripped
  unconditionally (existing local values are preserved only when the provider
  stays on the same origin; new providers require re-entering the key), and
  any provider env references in an imported backup are rejected. LLM and
  integration secrets are never overwritten by a backup. Import is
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
| Configured TTS API provider (`api.openai.com`, `api.groq.com`, `api.elevenlabs.io`, `*.tts.speech.microsoft.com`, `texttospeech.googleapis.com`, `api.cartesia.ai`, `api.deepgram.com`, `api.replicate.com`, or any operator `base_url`, including `localhost` servers) | Conversion with that provider selected; connection tests | **Book text chunks** as the synthesis payload, model/voice/speed, the provider key in its provider-specific header. Discovery sends only the key. |
| Configured LLM endpoint (OpenAI-compatible / Ollama) | Only when apostrophe mode is `llm`; model list/preview on demand | Per sentence, only sentences containing an apostrophe character are sent (prefiltered locally). Custom prompts using `{{paragraph}}`/`{{text}}` send more context. Bearer key unless the key is the literal `ollama`. |
| Audiobookshelf server (operator `base_url`) | Test/folders on demand; manual send; auto-send if enabled | Bearer token; title search queries; on upload the audiobook file plus optional cover, subtitles, and metadata. |
| Calibre OPDS server (operator `base_url`) | Browsing/searching/importing | Basic-auth credentials (same-origin only, see section 8), search terms, feed/download GETs. Returns book bytes stored locally as a draft. |
| Hugging Face Hub | GGUF model downloads when not installed, plus audio.cpp runtime release downloads | Repository and file identifiers, IP, timing. No book text. Telemetry disabled (`HF_HUB_DISABLE_TELEMETRY=1`); Abogen downloads only curated registry files and verifies sizes and checksums. |
| spaCy model download | Only when a spaCy model is missing and offline mode is off | Model name, IP. Model names are fixed, never user input. |
| `static_ffmpeg` binary download | Only when no system ffmpeg exists and offline mode is off | Platform, IP. See residual risk in section 11. |
| GitHub raw `VERSION` file (legacy PyQt GUI only) | Startup/manual, only if the operator enables "Check for Updates" (off by default) | GET only: IP, user agent, timing. |
| Loopback health check | Local launcher | `http://127.0.0.1:<port>/api/health`, local only. |

**Strict Offline Mode** (`disable_kokoro_internet`): blocks Hugging Face,
spaCy, and FFmpeg downloads only. It does not block operator-configured
providers, LLM, OPDS, or Audiobookshelf endpoints: those are features the
operator explicitly configured, and their traffic contains book text.

Other privacy notes:

- Book text is processed in memory by the web runtime: the job and draft
  stores are non-persistent in-memory SQLite databases, and job list payloads
  omit full book/chapter text. Uploaded EPUB/PDF bytes live in the private
  ephemeral upload dir until the draft is deleted, committed, or expires, or
  until runtime close; startup removes stale private upload directories.
- **Listen-Only** sessions are RAM-only and write no WAV, temp, or sidecar
  files. Sessions expire after 30 minutes idle, cap active sessions at 8 and
  total active text at 2,000,000 characters (HTTP 429/413 beyond the limits),
  and clear their audio buffers on close. The page player closes the session
  on `pagehide` and route unmount with an authenticated `DELETE` using
  `keepalive` (`same-origin` cookie plus `X-Abogen-Client: 1`); switching
  tabs does not stop playback.
- **Ephemeral caches and activity**: voice preview WAVs live in a bounded
  in-memory cache (32 entries, 32 MB, 600-second TTL); designed-voice
  audition takes live in a bounded in-memory cache (24 entries, 600-second
  TTL). Preview/take activity records are marked ephemeral, never persisted to
  `activity.json`, and expire after 300 seconds; runtime close clears both
  caches, preview/take activity, pending activity temp files, and the upload
  directory. Persistent activity history uses allowlisted metadata only (no
  book text or audio content), writes atomically owner-only, and throttles
  progress persistence to at most once per 2 seconds.
- Playback progress is stored in `0600` `.abogen.json` sidecars next to the
  books (atomic writes, unchanged payloads skipped).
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
  must match the configured origin or the request is rejected. A saved
  secret with a missing, empty, or invalid configured origin is also rejected
  instead of being sent to a caller-supplied URL. Entering a key explicitly
  for that request remains allowed (it is the caller's own credential for
  that server), but env references in request bodies are rejected.
- **Provider clients do not follow redirects.** Connection tests and the
  shared API-provider HTTP client use `follow_redirects=False`, so an
  upstream redirect cannot replay custom secret headers to another origin or
  steer a request to a metadata/link-local target. Provider error text scrubs
  resolved keys and header secrets plus URL userinfo.
- **Replicate poll URLs are guarded.** A prediction's poll URL comes from
  the remote response; it must stay on the configured provider origin
  (`assert_fetch_url(poll_url, cfg.base_url)`) and pass the metadata/
  link-local guard, otherwise synthesis fails before any authenticated poll
  request is made. Downloaded audio URLs also pass `validate_base_url`, so
  metadata/link-local targets are blocked.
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
  (1-120 s), cap response size, and truncate error bodies.
- **Audiobookshelf** does not follow redirects at all, and its item/library/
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
  are size-bounded.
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
- **Generated files and cleanup**: ffmpeg/ffmetadata and EPUB3 export escape
  all book-derived values; output filenames are sanitized (separators,
  control characters, Windows reserved names, length) and collision-
  uniquified. Audio sinks write hidden temp files and atomically replace the
  destination only on success. On conversion failure, cancellation, sink
  abort, or finalization failure, files created by that run (audio,
  subtitles, metadata, cover, sidecar, EPUB, chapter files) are removed
  while pre-existing files are preserved; subtitle conversion cleans up its
  audio and subtitle outputs on failure or cancellation.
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
  Search locations: the settings-dir `plugins/` folder and
  `ABOGEN_PLUGINS_DIR` only. A `plugins/` folder in the current working
  directory is never loaded implicitly, so launching Abogen inside a
  downloaded folder cannot execute planted code. Built-in local engines are
  synthesized from bundled/verified audio.cpp model specs and do not execute
  files from any `plugins/` folder. User-loaded plugins are logged at INFO.
- The **scaffold endpoint** (`POST /api/providers/scaffold`) generates a
  starter plugin from operator-supplied name/description/author. Values are
  embedded exclusively via `repr()` with length and control-character
  validation, so scaffolded fields cannot break out of string literals
  into code. (This closed a verified code-injection path in the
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
  release via `overrides` in `frontend/package.json`. The unused generated
  OpenAPI schema file and its `openapi-typescript` dev dependency were
  removed. The epubjs iframe is sandboxed without script execution.
- **CI/Docker**: GitHub Actions are pinned by full commit SHA with
  least-privilege `permissions:` and `persist-credentials: false`; the
  workflow `.github/workflows/test_pip.yml` runs the backend pytest matrix
  plus frontend install, tests, typecheck, and build. The publish workflow
  pushes only on explicit input and uses the root `Dockerfile`. The
  `Dockerfile` copies `abogen/` (including `VERSION`, built static assets and
  bundled audio.cpp model specs) and the frontend build output before package install,
  and the container runs as a non-root user with `no-new-privileges`. Base
  images and pip installs in the `Dockerfile` are tag/version based rather
  than digest pinned; treat rebuilds as fetching current upstream packages,
  and consider pinning digests for high-assurance deployments.

## 11. Known residual risks (honest list)

1. **Console startup logs contain the sign-in URL.** Anyone with the
   console output or `docker compose logs` can sign in until the token is
   rotated. The local rotating file log redacts `?t=` values and drops
   book-text job snippets, but the console is the credential by design.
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
7. **TLS verification toggles**: Audiobookshelf/Calibre settings allow
   disabling certificate verification (for self-signed LAN servers). With
   verification off, credentials and catalogue content are MITM-exposed.
   Prefer fixing the certificate; use the toggle only on trusted LANs.
8. **Legacy PyQt GUI** shares the hardened core for conversion but is not
   the default shell; its preview HTML now escapes metadata, its
   update check is opt-in (off by default), and its book-embedded cover
   tag is contained. It has no network server of its own.

## 12. Operator checklist

- Bind loopback unless you need LAN access; if you bind beyond loopback,
  use a long token (or `--random-auth-token`) and never share startup logs
  or `docker compose logs`.
- In Docker: keep the generated token in the `/config` volume, publish the
  port on a specific interface when possible
  (`127.0.0.1:8808:8808` for local-only), and set `ABOGEN_AUTH_TOKEN` if you
  manage the token yourself. Do not override the command with `--no-auth`
  on any network you do not fully trust.
- Put book folders under `ABOGEN_MEDIA_ROOTS`, uploads, or outputs when
  running in remote mode; the jail cannot be widened from the UI.
- Prefer `{env:VAR}` or `$VAR` references in local operator config files
  over pasted keys on multi-user hosts; API/import writes deliberately reject
  env references.
- Use an explicit `ABOGEN_ENV_FILE` file when you need a `.env` to set
  `ABOGEN_*` or other sensitive variables; auto-discovered `.env` files in
  the current folder ignore those keys.
- Moving a provider or integration to another host clears its saved secret;
  re-enter the credential for the new origin deliberately.
- Treat settings backups as operationally sensitive (section 6).
- Disable loopback auto-login on shared machines.
- Use TLS (reverse proxy or overlay VPN) for any non-LAN exposure, and
  re-check `ABOGEN_ALLOWED_HOSTS` for your public hostname.
- Only add plugin directories and integration servers you trust; plugins
  are code, integrations receive book text or credentials by design.

## 13. Reporting a vulnerability

Please report suspected vulnerabilities privately through GitHub's private
vulnerability reporting on the project repository rather than opening a
public issue with exploit details. Include the deployment mode (local server,
LAN web, Docker), the affected endpoint or file, and a minimal reproduction.

---

*Hardening history: the controls above were introduced or verified in the
December 2026 security audit and follow-up hardening pass (scaffold code
injection, fail-open LAN binds, filesystem-jail bypasses via
settings/draft-commit/progress/sidecars, OPDS SSRF and credential forwarding,
unmasked provider headers, secret-file permissions, parser/upload resource
limits, plugin CWD loading, epubjs xmldom advisories, missing response
headers, credential origin binding, env-reference write restrictions,
provider redirect and poll-URL guards, CWD `.env` filtering, blank bind host
normalization, private logs, Listen-Only limits, upload cleanup, ephemeral
activity caches, remote path redaction, model/provider path guards, and
partial artifact cleanup). Regression coverage lives in
`tests/test_security_hardening.py`, `tests/test_credential_origin_binding.py`,
`tests/test_runtime_privacy.py`, `tests/test_privacy_paths_and_permissions.py`,
`tests/test_listen_only_privacy.py`, `tests/test_upload_limits.py`, and
`tests/test_artifact_cleanup.py`, plus the existing security suites
(`tests/test_security_loopback_login.py`, `tests/test_http_api_contract.py`,
`tests/test_auth_token_resolution.py`).*
