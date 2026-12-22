# Launch pictures and demo video

The sources of the launch kit (ORCH-4637): social preview, LinkedIn carousel, numbers card, before/after picture and
the demo video (79 s wide, 30 s vertical). The finished files are on the ticket; only the social preview is kept in the
repo, as `docs/images/social-preview.png`.

The one idea: a check box that fills only with evidence. Colours come from `brand/tokens.css`, words are typed here,
and every screen in it is a real picture of the dashboard on a made-up demo ticket (no private data).

| File | What it does |
| --- | --- |
| `kit.html` | All pictures. Open `kit.html?piece=slide-1`; the words to change are in `TEXT` at the top |
| `video.html` | The video. Open it in a browser to watch it, `?cut=tall` for the vertical one |
| `parts.js`, `kit.css` | What both share |
| `render.cjs`, `video.cjs` | Write the pictures, the carousel PDF and the videos with captions (`.srt`) |
| `capture.py`, `shoot.cjs` | Take the dashboard pictures in `shots/` again, in a throwaway home |
| `numbers.py` | Count the numbers for the numbers card from a workspace's tickets |

```bash
export PLAYWRIGHT=/path/to/node_modules/playwright     # only when it is not in node_modules here
node brand/launch/render.cjs out                       # all pictures and carousel.pdf
node brand/launch/render.cjs out numbers               # one picture
FFMPEG=/path/to/ffmpeg node brand/launch/video.cjs wide out    # or: tall
python brand/launch/numbers.py ~/my-workspace          # then change TEXT.numbers in kit.html
```

The text uses the computer's own font: San Francisco on a Mac. The first videos were made on Linux with Inter and
JetBrains Mono instead, which look nearly the same.

GitHub has no command for the social preview: a person uploads `docs/images/social-preview.png` in the repository
under Settings, General, Social preview.
