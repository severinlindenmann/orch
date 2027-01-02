# People and phones (`orch people`)

A workspace has one person: its **owner**, you. There is nothing to turn on and nobody to add.

To work with others, connect the workspace to a [relay](relay.md). The relay's admin adds the people there, says which
workspaces each one may open, and as what. Each person signs in with their relay name, in the browser and in the
phone app.

| On the relay | In the workspace, they may |
|---|---|
| Owner | everything |
| Member | write, answer questions, merge and start helpers; not allow another workspace |
| no right here | nothing; their phone is refused |

The relay says whose phone it is, so a text or an answer from a phone shows that person's name on the ticket. An older
relay does not say it: then a paired phone counts as yours.

## A lost phone

**Settings > People** lists the phones and browsers that reach this workspace. **Cut off** stops one at once. Also
remove it on the relay admin page. **Let in again** undoes a cut; what the phone sent before the cut still starts
nothing.

| Command | What it does | Who |
|---|---|---|
| `orch people` or `orch people list` | show the owner and the phones | anyone, also a helper |
| `orch people cut <phone id>` | block one phone; helpers it started are stopped | owner |
| `orch people let-in <phone id>` | let a cut phone in again | owner |

Only the owner, at the computer orch runs on, can cut a phone. orch refuses a helper, a phone and a dashboard opened
from elsewhere.

## Workspaces that had more people

Earlier versions let you add people in the workspace itself. They stay in the history with their name and "(removed)",
and their tickets and answers stay. Their password sign-in and the phone tied to them no longer work here. To let them
back in, the relay's admin adds them on the relay. What each one may do is set there too: a limit you once set in the
workspace (only Write, for example) no longer counts. While the relay is an older one that does not say whose phone it
is, such a workspace lets in only the phone that was tied to you.

If orch says the list is damaged, no phone is let in. In your workspace folder, rename the file
`.orch/local/people.json`. Phones you had cut off need to be cut off again.
