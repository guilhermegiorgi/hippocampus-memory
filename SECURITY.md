# Security policy

## Reporting a vulnerability

Use [GitHub's private vulnerability form](https://github.com/guilhermegiorgi/hippocampus-memory/security/advisories/new)
if it is available. Otherwise, contact the [maintainer](https://github.com/guilhermegiorgi)
privately to arrange a reporting channel. Include the affected revision,
impact, and reproduction steps using fictional data. Keep vulnerability
details and credentials out of public issues and pull requests.

## Threat model

- **Bearer tokens carry an agent's identity.** REST and MCP enforce the
  `owner`, `curator`, or `collaborator` role. Anyone holding a token can act
  with that agent's permissions. Use a distinct collaborator for each
  integration, protect tokens in client configuration, and revoke access
  when an integration is retired or a token is exposed.
- **A base is a shared trust boundary.** Authenticated collaborators can read
  the base. The scope and persona headers are caller-declared routing and
  attribution metadata. Use separate instances or bases for data that must
  have separate access controls.
- **OAuth delegates the selected agent's role.** The consent page accepts
  an agent token and the authorization code flow requires PKCE S256.
  Access tokens expire in one hour and refresh tokens rotate. Reuse of a
  rotated refresh token revokes the grant. Revoking the underlying agent, or
  changing its token, also invalidates its grants. Use HTTPS and approve only a connection you
  initiated. OAuth is enabled by configuring the public URL.
- **Operators control storage and network exposure.** Keep the data volume,
  agent configuration, and Git backup private. Git retains historical
  content. Credential-pattern checks reduce accidental storage and cannot
  identify every secret. Keep authentication enabled on networked instances.
- **Notes are untrusted input to agents.** Review instructions or links found
  in notes before acting on them. Hippocampus records authorship and history.
  The MCP client controls which actions its agent may take elsewhere.

See the [server reference](server/README.md) for configuration and roles.
