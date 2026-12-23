# MCP sign-in: the https return address (ORCH-4620)

How orch is known to an MCP server's sign-in server when the person's browser does not come back to `127.0.0.1` but to
an https address. The rules are the MCP authorization spec 2025-11-25 (OAuth 2.1, PKCE S256). Vectors both sides
replay: `vectors/mcp-return-v1.json`.

## 1. Addresses

| Base | Return address | Client description |
|---|---|---|
| workspace: the https name of a gateway in front of the dashboard (`[dashboard] listen_url`) | `<base>/mcp/return/<server>` | `<base>/mcp/client/<server>` |
| relay: the relay's public https address | `<base>/mcp/return/<workspace>/<server>` | `<base>/mcp/client/<workspace>/<server>` |

- `<server>`: the first 32 lower-case hex characters of SHA-256 of the sign-in server's issuer, as orch keeps it (no
  trailing slash). One per sign-in server, so an answer of one never arrives at another's address (mix-up, RFC 9700
  4.4), and several MCP servers of one sign-in server (Google) share one address.
- `<workspace>`: the relay's workspace id (`ws_` and 10 of `a-z0-9`). Each workspace is its own client: a consent given
  to one is never used by another, and the answer's address says where it goes.
- Anything else in these places is a 404. The base comes from the server's own settings, never from the request's Host.
- The relay only fills in the form; it never says whether a workspace exists.

## 2. The client description

`GET`, no sign-in, status 200, never a redirect, `Content-Type: application/json`,
`Cache-Control: public, max-age=300`:

    {"client_id": "<its own address>", "client_name": "orch", "redirect_uris": ["<the return address>"],
     "grant_types": ["authorization_code", "refresh_token"], "response_types": ["code"],
     "token_endpoint_auth_method": "none"}

No secret and no name of a workspace. No https base: 404.

## 3. Which client a workspace uses for an https return address

1. The person's own client (an orch key), always first.
2. Relay: the client description when the sign-in server announces `client_id_metadata_document_supported: true`,
   else open registration (RFC 7591).
3. Workspace name: open registration first. The sign-in server fetches a description itself, and a name on a private
   network cannot be fetched; so the description is used only without open registration and only when the name's
   addresses are all public. (The spec's order is a SHOULD; this differs on purpose.)

A registration is kept per sign-in server and return address: a new address registers again, the `127.0.0.1` one stays.
It is dropped when its secret has run out or the sign-in server no longer knows the client; the next sign-in registers
again. A kept sign-in is always renewed with the client it was made with.

## 4. What the page at the return address must check (ORCH-4621)

The answer counts only for a pending sign-in with its `state`, at exactly the return address that sign-in was started
with, and with the `iss` of its sign-in server when present or announced. The workspace checks all three
(`mcpoauth.finish`); the relay only carries the answer. The pending sign-in is found by its `state`, not by the address
(several MCP servers share one).

Every workspace of a relay shows as "orch" on the provider's page. Someone with a workspace there could send a person a
link to sign in to theirs; no check at the return address stops that. The person must start a sign-in in their own
workspace, and the page says so.

## 5. Google

Google offers neither open registration nor client descriptions, so the person makes the client:
- Desktop client: only the way back on the same computer (`127.0.0.1`).
- **Web application** client: the https return address. Its "Authorized redirect URIs" must hold exactly the return
  address. Google shows its secret once; keep both as an orch key: `{"client_id": "...", "client_secret": "..."}`.
- One Web client can hold the addresses of several workspaces, but then they share its secret: one client per workspace
  is the safe default.
- Google takes only names with a public ending (not `.internal`, `.local`) and no IP addresses.
- An external app in "Testing" loses its sign-in after 7 days. "Internal" (only with a Google Workspace organisation)
  or a published app does not.
