"""ORCH-4672: writes a.html to d.html (Chat) and skills.html from the mockup pages beside them. Run: python3 make.py"""
import pathlib, re
here = pathlib.Path(__file__).parent
fix = lambda s: s.replace('../../../../workspace/', '../../../../../workspace/').replace('../../src/', '../../../src/')
Q = 'How do our open deals look this month?'
src = fix((here.parent / 'chat-connect.html').read_text())
src = re.sub(r'<!-- ORCH-4590.*?-->', '<!-- ORCH-4672: draft, not the product. The Chat page around it is chat-connect.html; draft.js draws the answer. Written by make.py. -->', src, flags=re.S)
src = src.replace('I need to see the screen of the test machine. Can you set that up for me?', Q)
a = src.index('<article class="chat-answer chat-message"'); b = src.index('<div class="chat-composer-area"')
src = src[:a] + '<div data-draft-answer></div></div>' + src[b:]
KIT = '../../../../../workspace/src/orch_ui/static/'
tail = f'<link rel="stylesheet" href="draft.css">\n<script src="{KIT}icons.js" defer></script><script src="draft.js" defer></script></head>'
src = src.replace('</head>', tail, 1)
for v in 'abcd':
    (here / f'{v}.html').write_text(src.replace('<body class="has-shell"', f'<body class="has-shell d4672" data-draft="{v}"', 1))
sk = fix((here.parent.parent / 'skills' / 'skills.html').read_text())
sk = re.sub(r'href="\.\./(?!\.\.)', 'href="../../', sk)
sk = re.sub(r'<script src="[^"]*(skills\.js|frame\.js)" defer></script>|<script src="[^"]*frame\.js"></script>', '', sk)
sk = re.sub(r'<!--.*?-->', '', sk, flags=re.S)
sk = re.sub(r'<div id="view-region".*?</div>\s*<p id="local', '<div class="area-body stack" data-draft-skills></div>\n<p id="local', sk, flags=re.S)
sk = sk.replace('</head>', tail, 1).replace('<body class="has-shell"', '<body class="has-shell d4672" data-draft="skills"', 1)
(here / 'skills.html').write_text(sk)

# One file per page for looking at it by link: styles and scripts inside, so a slow or dropped file cannot break the page.
import sys
if len(sys.argv) > 1:
    out = pathlib.Path(sys.argv[1]).expanduser(); out.mkdir(parents=True, exist_ok=True)
    read = lambda ref: (here / ref).resolve().read_text()
    for f in ('a', 'b', 'c', 'd', 'skills'):
        s = (here / f'{f}.html').read_text()
        s = re.sub(r'<link rel="stylesheet" href="([^"]+)">', lambda m: '<style>' + read(m[1]) + '</style>', s)
        s = re.sub(r'<script src="([^"]+)" defer></script>', lambda m: '<script>document.addEventListener("DOMContentLoaded",()=>{' + read(m[1]).replace('</script', '<\\/script') + '\n});</script>', s)
        (out / f'{f}.html').write_text(s)
    (out / 'index.html').write_text('<!doctype html><meta http-equiv="refresh" content="0;url=d.html"><a href="d.html">Drafts</a>')
