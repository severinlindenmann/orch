{{#connected}}
# Shared skills, MCP servers, keys and this workspace's profile

**Shared skills, MCP servers, credentials**

    orch relay refresh   # installs what the admin assigned and rewrites workspaces.json and this skill

Credentials go into orch's own key store outside this folder, never into the workspace. An inbox hint alone installs nothing.
A shared key no profile uses yet: the person turns it on for helpers with one click on the Skills page (Logins); then
`orch secret env <profile> -- <command>` (`orch secret list` names the profile; the key is in the variable of its
name in capitals). Never set up a profile yourself. A shared skill names the keys it needs in `metadata.requires-logins`.
Shared MCP servers reach every helper tool here at its next start (`orch mcp list` shows them as admin). A person
signs in to one once with `orch mcp signin <name>`, unless the admin shared its key. Listed as "signed in by your relay
admin": the relay makes each call with a team sign-in, so nobody signs in here. When an answer says the relay is away, a
tool is not allowed or the admin must sign in again, go on without it; "may already have happened" means check first,
never just repeat. `orch mcp block <name> <tool>` keeps more tools from helpers here; only a person takes that back.

**Describe this workspace (once, after connecting)**

    orch relay profile --description "Builds and tests the customer website" --tags web,frontend

Up to 280 characters, 2-4 tags. The owner approves it before it takes effect; `orch relay profile` shows what waits.
{{/connected}}
