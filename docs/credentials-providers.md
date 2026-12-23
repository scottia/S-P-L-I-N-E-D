# Credentials and Provider Setup

## V4 requirements under review on `dev-v4`

[AGENTS.md](../AGENTS.md) · [Policy register](POLICY-REGISTER.md) · [Policy index](POLICY-INDEX.md) · [Validation ledger](SCHEMA-VALIDATION.md)

Use each client's own [v4 credential directory](storage-architecture-v4.md).
Remove PostgreSQL coordination secrets from Windows. Keep secrets out of
profiles, logs and exports. Test optional Navidrome credentials and accessible
library scope with the [API](splined-v4-design.md#api-integration). Separately
offer [plugin installation](splined-v4-design.md#optional-splined-plugin-for-navidrome)
to the administrator. Declining or losing service preserves standalone
functionality. Never request provider credentials for local indexing.

## V3 reference

The instructions and evidence below apply to v3 only.

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [media-state](../schema/media-state-classification.json), [COMP](../schema/comp-report-policy.json), and `STATE-POLICY-001..003`, `LIFE-007..008`.

All supported S:P:L:I:N:E:D runtimes use Config v5 and the same
credential-directory contract. WebGUI and Windows Config v5 store only the
directory (Windows uses the active Configuration Path; legacy portable
`data/config.toml` remains discoverable):

```toml
[credentials]
credential_dir = "credentials"
```

The example above is the legacy file-backed schema default. With Storage v2,
Windows uses `_credentials/windows` and the shipped WebGUI container uses
`/splined/v2_common/_credentials/webgui`. **Settings → Connections →
Credentials Path** shows the resolved client directory. Existing portable or
packaged Config v5 remains supported through its existing resolver. Standard
provider filenames are fixed beneath the active directory.
[Config v5 credential settings](config-v5-reference.md#credentials)

| Provider | File | Normal artwork access |
| --- | --- | --- |
| Fanart.tv | `fanarttv.json` | API key required |
| Last.fm | `lastfm.json` | ⛔️<b style="color: red;">PRO 🔑 Required</b>⛔️ session optional  |
| Discogs | `discogs.json` | Personal access token required |
| MusicBrainz / Cover Art Archive | `musicbrainz.json` | Anonymous release authority and artwork; OAuth optional |
| Navidrome / OpenSubsonic | `navidrome.json` | Server URL plus either a dedicated API key or username/password |
| Album Coordination | `album-coordination.json` | Optional Windows artwork coordination connection to the WebGUI PostgreSQL instance in either SQLite mode |
| iTunes / Apple | none | Anonymous |
| Cover Art Archive | none | Anonymous |
| Deezer | none | Anonymous |
| Amazon Store | none | Anonymous, opt-in best-effort search |

Credential JSON is sensitive. Never commit it, attach it to an issue, or copy secrets into `config.toml`.

## Windows SQLite and Album Coordination

**Shared/network SQLite** selects the SQLite storage mode. **Coordinate with WebGUI PostgreSQL** is a separate opt-in in either local or shared SQLite mode.

- Local SQLite without coordination does not create external shared-policy files during Setup Save. The built-in media-state default is available when no local policy exists.
- Shared SQLite without coordination creates or adopts the local `media-state-classification.json` and `comp-report-policy.json` in the resolved Windows credential directory.
- PostgreSQL coordination requires successful authorization, connection and policy validation in Setup before saving the selected credential. The validated PostgreSQL media-state snapshot activates directly in memory; this PostgreSQL operation does not write a local media-state mirror. COMP policy mirroring remains a separate mechanism.

Use **Advanced → Connections → Artist & Album State Policy · JSON** and **Artist COMP Report Policy · JSON** for deliberate policy changes. The validated local media-state JSON (or built-in default if no file exists) remains the fallback until PostgreSQL policy validation succeeds. See [media-state policy delivery](media-state-classification-policy.md) and [COMP report policy](comp-report-policy.md). Never silently overwrite a conflicting local policy.

Config v5 persists the opt-in as `scan.postgres_coordination`; `scan.sqlite_shared` controls SQLite storage and journaling independently. Restart after changing coordination or saving its credential. Artwork coordination does not transfer Windows-owned synchronized catalog fields. Older shared-SQLite configurations retain their existing compatibility handling; new configurations do not infer coordination from an unused credential file.

## Filesystem protection

Credential writes are atomic. Windows applies a non-inherited ACL for the current user and Local System where supported; Unix-like runtimes request mode `0600`. Config and GUI-state files do not receive credential ACL rules.

If the selected filesystem cannot apply user-specific protection, SPLINED reports:

```text
Credential file created; user-specific filesystem ACL protection
is unavailable on this storage location.
```

Live provider files rely on filesystem protection. An optional password
encrypts a Full Settings backup independently of the protection applied to
the provider files. [Settings recovery](config-v5-reference.md#local-directories-and-settings-recovery)

## Fanart.tv v3.2

Fanart.tv uses the v3.2 album endpoint. The credential contract is:

```json
{
  "api_version": "v3.2",
  "api_key": "synthetic-api-key",
  "client_key": "synthetic-optional-client-key"
}
```

`api_version` must be `v3.2` for the canonical saved credential format. `client_key` is optional. The Windows credential editor always saves the v3.2 marker and validates against the v3.2 album endpoint.

WebGUI **Test Connection** is intentionally tolerant of legacy or manually created Fanart.tv files whose `api_version` marker is missing or stale. It prints `WARN`, then tests the saved API key and optional client key against the live v3.2 release-group album endpoint. A missing or stale marker alone is not treated as an authentication failure; the live request determines credential `PASS` or `FAIL`. New or rewritten credential files should still use `"api_version": "v3.2"`.

Operational provider discovery also always uses the v3.2 release-group album
endpoint and its `albums` response shape. A credential-file marker never
downgrades the runtime request to v3.

Last.fm

⛔️ Last.fm PRO Subscription 🔑 Required ⛔️

IMPORTANT NOTICE — Effective December 1, 2026

Last.fm will discontinue free API key access and require an active Last.fm Pro subscription for all new and existing API key holders.

Existing API keys associated with free accounts will cease functioning until the account holder upgrades to Last.fm Pro. Users supplying their own API credentials must maintain an active Pro subscription to continue retrieving artwork and metadata through Last.fm.

API Credentials

Standard album.getInfo artwork requests require only a valid api_key. A username and authorized session are not required for these read-only requests.

{
  "api_key": "synthetic-api-key",
  "shared_secret": "synthetic-shared-secret",
  "username": "synthetic-user",
  "session_key": "synthetic-session-key",
  "subscriber": false
}

Account Authorization

Account authorization remains a separate workflow:

1. Request a temporary token using auth.getToken.
2. Open the Last.fm browser authorization URL.
3. Exchange the authorized token using auth.getSession.
4. Retain username, session_key, and subscriber while preserving the existing API key and shared secret.

Windows: Save lastfm.json, select Authorize in Credentials, approve the browser authorization request, and select Complete.

Native Linux / Python / Docker: Use --lastfm-login to perform the equivalent account authorization sequence.

This subscription requirement is a Last.fm policy change, not an application-imposed restriction.

## Discogs

Discogs uses a personal access token:

```json
{
  "token": "synthetic-personal-access-token"
}
```

All runtimes send:

```text
Authorization: Discogs token=<token>
```

The Windows saved-credential test validates the token with the Discogs API v2 `/oauth/identity` endpoint. This is not a Python-only contract and does not require a Discogs application OAuth exchange.

## MusicBrainz

MusicBrainz is release authority and does not host image bytes. Its Artwork
Source Priority entry resolves Cover Art Archive images from MusicBrainz
release identity; anonymous requests remain available when OAuth is disabled.
The standard `musicbrainz.json` can contain:

```json
{
  "oauth_enabled": true,
  "client_id": "synthetic-client-id",
  "client_secret": "synthetic-client-secret",
  "callback_uri": "urn:ietf:wg:oauth:2.0:oob",
  "oauth_scope": "profile",
  "access_token": "synthetic-access-token",
  "refresh_token": "synthetic-refresh-token",
  "token_type": "Bearer",
  "expires_at_unix": 2000000000,
  "scope": "profile",
  "options": {
    "retry_max": 4,
    "min_delay": 1.05,
    "recording_timeout": 7
  }
}
```

The runtime supports OAuth2 authorization code with PKCE S256, token expiry tracking, refresh-token renewal, and non-destructive JSON updates. See [MusicBrainz OAuth](musicbrainz-oauth.md).

The native Windows runtime also applies `recording_timeout` to MusicBrainz/CAA
release-group and exact-release artwork discovery. This bounds the external
CAA redirect chain without changing source priority or candidate ranking.

WebGUI **Test Connection** refreshes an expired MusicBrainz
access token before checking `/oauth2/userinfo`, then performs one normal
metadata lookup. If a nominally current bearer token is rejected, it forces one
refresh and retries once. Successful renewal atomically updates only the
MusicBrainz credential while preserving its other fields.

## Navidrome / OpenSubsonic

Navidrome is supplemental library and current-server artwork enrichment. It
does not replace MusicBrainz release authority, the SPLINED media index, or
canonical path mapping. The shared credential contract is:

```json
{
  "server_url": "https://music.example.invalid",
  "auth_method": "api_key",
  "username": "",
  "password": "",
  "api_key": "synthetic-opensubsonic-api-key"
}
```

`server_url` must be an absolute HTTP or HTTPS URL. `auth_method` is either
`api_key` or `password`; the two methods are mutually exclusive on the wire.
API-key mode sends `apiKey` and deliberately omits the OpenSubsonic `u`
parameter. Password mode sends `u`, a fresh random `s`, and
`t = md5(password + salt)`; it never places the password in a request URL.

For current Navidrome servers, create a dedicated SPLINED key in **Settings >
Players & API keys**, choose or create the SPLINED player, select **Generate API
key**, copy the one-time value, and save the player. A native Navidrome Web-API
JWT/bearer token is a separate, unstable API surface and is neither requested
nor sent for normal OpenSubsonic library/artwork access. Older JSON files that
contain `bearer_token` remain readable, but that value is ignored by `/rest/*`
requests.

SPLINED uses compatible `ping`, library, `search3`, and `getCoverArt` endpoints.
Secrets are never copied into Config v5, SQLite, candidate references, logs, or
screenshots.

Windows **Credentials > Navidrome** masks the active secret field and performs
a live ping/library/artwork capability test. `SAVED` and `TESTED` are distinct:
only a successful request marks the credential tested. WebGUI creates the same fixed file through **Settings → Connections →
Source Provider Credentials → Navidrome**. Stored credentials enable the
provider lookup, while successful requests establish availability. The default
cache remains available and verified provider artwork can remain visible during
outages. Both clients prefer valid local artwork.
[Shared cache behavior](storage-architecture-v2.md#shared-artist-overview-profiles)

Candidate discovery prefers an exact MusicBrainz Release ID. Without that ID,
one and only one normalized exact Artist + Album result is accepted. Ambiguous
server matches return no candidate rather than guessing.

Navtagger's post-write targeted scan is intentionally separate. Navtagger
v15.8.5 calls its configured restricted Docker Engine endpoint
(`navidrome_docker_api`) and runs `navidrome scan -t <library>:<target>` inside
the configured container. SPLINED does not reinterpret that transport as an
OpenSubsonic credential and does not invent a second targeted-scan API.

## Windows authorization

Use **Credentials** to edit provider JSON. For MusicBrainz, save the application
fields, choose **Authorize**, approve the request, paste the returned code, and
choose **Complete**. The in-process Rust backend performs PKCE exchange and
atomically updates the same credential file. The supported Python/container
runtime exposes the corresponding `--mb-oauth-login` option.

## Moving or backing up credentials

Changing `credential_dir` does not move existing JSON files. Close SPLINED,
move the standard provider files plus the non-secret
`media-state-classification.json` policy deliberately, update Config v5,
verify filesystem permissions, then test provider status before deleting the
old copy.

Use **Back Up Settings (.SPL)** for settings and credentials. A password is
optional, and portable Settings exports omit credentials. Use a separate
[SQLite Database Backup](windows-guide.md#back-up) or
[PostgreSQL backup](browser-workspace-guide.md#data-recovery-and-deployment)
for the native catalog. The current v2 Windows database is
`_db/sqlite/splined.db`. Legacy catalog locations still resolve through the
existing Config v5 paths.

## Related documentation

- [API/OAuth credential validation](oauth-validation.md)
- [MusicBrainz OAuth](musicbrainz-oauth.md)
- [Config v5 reference](config-v5-reference.md)
- [Source policies and Range Types](source-policies-range-types.md)
- [Installation and first run](installation-first-run.md)
