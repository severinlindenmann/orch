# People (`orch people`)

For a workspace that several people share. The **people list** says who is who, which phone is whose, and what each
person may do. Without the list, only you work here and nothing changes.

The dashboard does the same under **Settings > People**.

## Add a colleague and their phone

You become the owner of the list. Run these in your own terminal on the computer orch runs on.

```sh
$ orch people on --name "Sam"  # skip
$ orch people add "Lea" --rights write,decide  # skip
$ orch people list
```

`list` shows each person, their rights, and the paired phones with their ids (`ph_...`). Phones are paired on the
relay admin page. Then say whose phone it is:

```sh
$ orch people tie <phone id> Lea  # skip
```

Lea can now write from her phone and answer questions. She cannot start helpers.

If Lea loses the phone, run `orch people cut <phone id>` and also remove it on the relay admin page.

When you add the first other person, helpers here stop getting your personal skills. To get them back:
`orch config set workspace.personal_skills on`.

## Rights

| Right | On screen | From a phone, it allows |
|---|---|---|
| `write` | Write | sending a text |
| `decide` | Decide | answering questions |
| `start` | Start work | starting helpers |

Merging, and allowing something for a helper, need both Decide and Start work.

- A new person has Write only.
- A text from someone without Start work starts no helper. It is kept: a helper already on the ticket reads it,
  else the next one someone with Start work starts. The phone only says "Got it".
- The owner has every right and cannot be removed.
- Once the list is on, a phone that is not tied to a person is refused. So is a cut phone, and the phone of a
  removed person.
- A browser signed in on the relay's own page is tied and cut like a phone.

The list is not a sign-in. Adding a person here does not let them into the dashboard: that is
[Settings > Sign-in](dashboard.md).

## Commands

Only the owner, at the computer orch runs on, can change the list. orch refuses a helper, a phone and a dashboard
opened from elsewhere. `<who>` is a person's name or id.

| Command | What it does | Who |
|---|---|---|
| `orch people` or `orch people list` | show people, rights and phones | anyone, also a helper |
| `orch people on [--name <name>]` | turn the list on, with you as owner. Without `--name`: your user name | owner |
| `orch people add <name> [--rights write,decide,start]` | add a person | owner |
| `orch people rename <who> <new name>` | change a name | owner |
| `orch people rights <who> <rights>` | set the rights, comma separated; `none` takes all away | owner |
| `orch people tie <phone id> <who>` | say whose phone it is | owner |
| `orch people cut <phone id>` | block one phone; helpers that may no longer start are stopped | owner |
| `orch people remove <who>` | remove a person and cut their phones; old history keeps the name | owner |

Names are 1 to 40 characters. A list holds at most 50 people. It stays on this computer and is not synced.

If orch says the list is damaged, no phone is let in. In your workspace folder, rename the file `.orch/local/people.json`, then run `orch people on`
and add the people again.
