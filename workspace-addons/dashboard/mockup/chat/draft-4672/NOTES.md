# ORCH-4672: app card and allow card in Chat (draft, not the product)

`python3 make.py` writes the pages from the Chat and Skills mockups; `python3 make.py <folder>` also writes one-file copies to share.
- A: allow card with buttons, app in a framed card with icons; Open larger is a window.
- B: the question stands in the app's place, the app has no frame.
- C: the question is a list of three choices, the app is a tile that opens beside the chat.
- D: C's question, A's frame with worded buttons and orch's own words first ("App from CRM", the server's title second), C's place for Open larger.
- skills.html: Apps in Chat per service, the same for every draft.
States: `?state=ask|again|loading|ready|larger|no|blocked|failed|busy`, `?look=light` (light exists only in this draft).
Not drawn: the question before a link opens or a tool changes something (the frame code has the hooks); the build needs one.
When the owner picked: move the chosen looks to the master and delete this folder in the same pull request (DESIGN.md rule 3).
