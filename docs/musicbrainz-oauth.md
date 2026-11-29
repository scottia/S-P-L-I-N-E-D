# MusicBrainz OAuth

> **Policy traceability:** [AGENTS.md](../AGENTS.md) governs repository work; [POLICY-REGISTER.md](POLICY-REGISTER.md) and applicable canonical contracts define approved behavior; [POLICY-INDEX.md](POLICY-INDEX.md) maps implementation and tests; [SCHEMA-VALIDATION.md](SCHEMA-VALIDATION.md) records evidence and limitations. This document describes the relevant behavior or implementation, not independent approval.
>
> **Applicable references:** [Config v5 settings contract](../schema/settings-ui.json), [source policies](source-policies-range-types.md), [COMP](../schema/comp-report-policy.json), `LIFE-007`, and `AUDIO-INTEGRITY-001..006`. Provider lookup or authorization never authorizes audio metadata mutation.

All supported Config v5 runtimes use `musicbrainz.json` beneath the configured
`credential_dir`. MusicBrainz supplies release and recording authority while
Cover Art Archive supplies image bytes. The `musicbrainz` Artwork Source
Priority entry therefore uses the normal Minimum Range Type, adjacent fallback,
dimension, and primary-image policy controls. The separate request timing and
retry options remain in the credential JSON.

Anonymous metadata requests remain available while OAuth is disabled. Never
put OAuth tokens, client secrets, or authorization codes in `config.toml`,
logs, screenshots, commits, or support reports.

## Credential contract

The credential document may contain:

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

Secrets belong only in this credential JSON. File-backed Config v5—or the
equivalent internal Windows settings—contains the credential directory and
`[source_policies.musicbrainz]` values only.

## Authorization-code flow

The native Windows/root and Python runtimes implement OAuth2 authorization
code with PKCE S256 and a random state value:

1. create the verifier and S256 challenge;
2. open the MusicBrainz authorization URL;
3. receive or prompt for the returned authorization code;
4. exchange the code using the configured client ID, client secret, callback
   URI, and scope;
5. save the access token, refresh token, token type, scope, and expiry;
6. validate authenticated requests as required.

The default callback is `urn:ietf:wg:oauth:2.0:oob` and the default scope is
`profile`. A MusicBrainz application registration must agree with the callback.

Supported non-Windows login entry points are:

```text
./splined --mb-oauth-login          # Linux native
```

## Windows login

The Windows **Credentials** surface edits the JSON and performs the same
authorization exchange in-process. Save the client fields, choose **Authorize**,
approve the browser request, paste the authorization code, and choose
**Complete**. The token is written to the configured credential path.

## Credential validation and renewal

WebGUI uses **Settings → Provider Credentials → MusicBrainz**. Save client fields, choose **Authorize MusicBrainz**, open the authorization link, approve access, and paste the returned code into **Complete authorization**. The PKCE verifier and state stay in the server session and expire after ten minutes. **Test Connection** checks and refreshes the saved credential. No terminal login command is installed.

For MusicBrainz, the saved-credential test compares `expires_at_unix` with the current time,
refreshes an expired access token, validates the resulting bearer token against
`/oauth2/userinfo`, then performs one normal release metadata lookup using a
curated public release. If MusicBrainz rejects a nominally current token, the
validator forces one refresh and retries once. A successful refresh atomically
updates `musicbrainz.json` and advances `expires_at_unix`.

The command never prints the access token, refresh token, client secret, or
other saved credential values. See [API/OAuth credential validation](oauth-validation.md)
for the shared provider behavior and `PASS` / `FAIL` / `SKIP` semantics.

## Refresh and non-destructive updates

When an access token is expired or within the runtime safety window, SPLINED
uses the saved refresh token and client credentials to renew it. A response
that omits a new refresh token retains the current one. Updates use
read-modify-write behavior so authentication fields, `options`, and unknown
future fields are preserved, then the credential file is atomically replaced.

This automatic refresh behavior applies to both normal runtime MusicBrainz
access and `--oauth-validation`. Discogs, Fanart.tv, and Last.fm validation does
not rewrite their credentials.

Credential files receive the filesystem protection described in
[Credentials and provider setup](credentials-providers.md).

## Runtime options

| Option | Default | Meaning |
| --- | ---: | --- |
| `retry_max` | `4` | Recording lookup's maximum total attempts |
| `min_delay` | `1.05` | Minimum seconds between MusicBrainz requests |
| `recording_timeout` | `7` | Per-attempt Recording-query timeout; the native Windows runtime also uses it to bound MusicBrainz/CAA authority-art discovery |

When `[source_policies.musicbrainz].source_override` is `false`, the standard
defaults are active while saved custom options remain retained. When it is
`true`, the saved `options` values become active. `enabled = false` disables
MusicBrainz participation without deleting credentials.

The compilation track-art branch is stricter: it reads these three exact keys
from `musicbrainz.json` and does not use aliases or hard-coded fallbacks. It
loads them only after the local SQL lookup misses. `retry_max = 4` means four
total attempts, not one initial request plus four retries. A zero value disables
the remote attempt.

On Windows, MusicBrainz release-group artwork and exact-release Cover Art
Archive discovery follow the same configured timeout. CAA can redirect through
multiple `archive.org` hosts; SPLINED uses the Python-compatible HTTP/1.1 path
and does not allow that redirect chain to exceed `recording_timeout`.

No access token, refresh token, authorization header, client secret, or other
credential value is written to a runtime/debug log. Central log redaction is a
final safety boundary; callers must still avoid constructing secret-bearing log
messages.

## Recovery

- If the access token expires, normal runtime access and `--oauth-validation` automatically refresh it and advance `expires_at_unix`.
- If a nominally current token is rejected, `--oauth-validation` forces one refresh and retries before reporting failure.
- If refresh fails because consent or the refresh token was revoked,
  reauthorize; do not invent token values.
- If JSON is malformed, close SPLINED, make a private backup, repair only known
  data or reauthorize, then run the GUI credential test or an authenticated
  command.
- Securely remove obsolete credential backups after recovery.

## Related documentation

- [API/OAuth credential validation](oauth-validation.md)
- [Credentials and provider setup](credentials-providers.md)
- [Config v5 reference](config-v5-reference.md)
- [Source policies and Range Types](source-policies-range-types.md)
