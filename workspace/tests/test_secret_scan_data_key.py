"""ORCH-5094: `data-key` is the attribute a page names its elements with. A diff of a page or a script was
refused by `orch secret scan` because the element's name was read as a key. A name of plain words passes; a
value that looks like a real key, and every other secret name on the line, is still found. Secret-looking
values are built at run time."""

import time

import pytest

from orch import phone_view, secretscan

RANDOM = "x9Kq7" + "2LmPz8" + "1TrWv"
LETTERS = "qWzRtPlKjH" + "gFdSxCvBnM"


def _found(line: str) -> list[bool]:
    """The verdict of the full rule (`orch secret scan`), of a text that is sent, and of the phone view."""
    return [
        bool(secretscan.find(line)),
        bool(secretscan.find(line, shape=True)),
        phone_view._scrub_text(line) != line,
    ]


@pytest.mark.parametrize(
    "line",
    [
        """+      const box = page.locator('.ticket-page [data-key="ideas-shown-q1"]');""",
        """-<div class="nav-item" data-key="after-answer" title="Severin">""",
        """<button data-key="save">Save</button>""",
        """<button data-key='row-menu-x0' disabled>""",
        """document.querySelector('[data-key=device-link]')""",
        """+  return h('div', {className:'stack', 'data-key':'ideas-shown-' + q.id}, docBox({rows}),""",
        """    : h('a', {href:'#review', 'data-key':'card-go-' + q.id}, 'Look and answer');""",
        """h('a', {rel:'noopener', 'data-key':'card-link-' + q.id + '-' + i}, iconEl('link'))""",
        """{'data-key': 'question-' + q.id, 'data-question':q.id, 'data-ticket':t.id}""",
        """{"data-key": `task-check-${c.id}`, role: "row"}""",
        r"""html = "<li data-key=\"needs-notes-card\">";""",
        """'data-key':'settings-tabs-general'""",
        """h('button', {'data-key':key + '-send'}, 'Keep working')""",
        """h('div', {'data-key':key}, title)""",
        """page.locator('[data-key="ticket-chat-' + tid + '"]')""",
        # ORCH-6314: a part in brackets that only picks between variables and names
        """+  return h('div', {className:'card-row', 'data-key':'phone-ws-' + (w.id || w.name)},""",
        """{'data-key':'phone-rule-' + (start ? 'start-' : 'ask-') + w.id, disabled:busy === w.id}""",
        """{'data-key':'row-' + (!open ? name : 'closed')}""",
        """{'data-key':'row-' + (w.id ?? index), role:'row'}""",
    ],
)
def test_the_name_of_an_element_is_no_secret(line):
    assert _found(line) == [False, False, False]


@pytest.mark.parametrize(
    "line",
    [
        f'<div data-key="{RANDOM}">',
        f'<div data-key="{LETTERS}">',
        f'<div data-key="card-{RANDOM}">',
        f"<div data-key={RANDOM}>",
        f"[data-key={RANDOM}]",
        '<div data-key="' + 'hunter2">',
        '<div data-key="' + 'Ab3-x9-K7-q2-L8">',
        '<div data-key="' + 'ab-x9-k7-q2-l8">',
        f"""{{'data-key':'card-go-' + "{RANDOM}"}}""",
        f"{{'data-key':'card-go-' + {RANDOM}}}",
        f"data-key: 'card' {RANDOM}",
        f"{{'data-key':{RANDOM}}}",
        f"{{'data-key':{LETTERS}}}",
        "{'data-key':" + "hunter2}",
        "data-key: " + "sunshine",
        '<div data-key="' + 'mabelitorunasedo">',  # 16 letters in one run: no word of a name
        '<div data-key="card-' + 'mzkrtwqp">',  # eight consonants in a row
        "{'data-key':'card-' + " + LETTERS + "}",
        "{'data-key':" + "mzkrtwqpa}",
        "{'data-key':" + "aXbYcZdWeQ}",
        "[data-key=" + "mzkrtwqp]",
        "data-key: '" + "blue-river-stone'",  # a line of settings, no page and no script
        'data-key = "' + 'blue-river-stone"',
        f"""[data-key="card-' + {RANDOM} + '"]""",
        f"{{'data-key':'card', {RANDOM}}}",
        f"""{{'data-key':'card', "{RANDOM}"}}""",
        f'data-key="card"{RANDOM}',
        # ORCH-6314: brackets hide nothing
        f"""{{'data-key':'ws-' + (w.id || '{RANDOM}')}}""",
        f"{{'data-key':'ws-' + (w.id || {RANDOM})}}",
        f"{{'data-key':'ws-' + ({RANDOM} ? 'a' : 'b')}}",
        f"""{{'data-key':'ws-' + (on ? 'a-' : "{RANDOM}") + w.id}}""",
        "{'data-key':'ws-' + (w.id || '" + "hunter2')}",
        f"""{{'data-key':'ws-' + (w.id || w.name) + "{RANDOM}"}}""",
        f"{{'data-key':'ws-' + (w.id || w.name) {RANDOM}}}",
        f"""{{'data-key':'ws-' + (w.id, "{RANDOM}")}}""",
        f"data-key=\"card\"'{RANDOM}'",
        '<div data-key="card" data-token="' + 'hunter2x">',
        "{'data-key':'card-go-' + q.id, password: '" + "hunter2'}",
        "{'data-key': `card-${password='" + "hunter2'}`}",
    ],
)
def test_a_real_value_is_still_found(line):
    assert _found(line) == [True, True, True]


@pytest.mark.parametrize(
    "name", ["data-token", "data-password", "data-api-key", "data-secret", "my-data-key"]
)
def test_only_the_attribute_itself_is_read_this_way(name):
    assert secretscan.find(f'<div {name}="ideas-shown-q1">')


def test_a_minified_page_is_read_in_linear_time():
    line = "<i data-key=\"row-one\"></i>{'data-key':'card-' + q.id}, " * 8000
    start = time.monotonic()
    assert secretscan.find(line) == []
    assert time.monotonic() - start < 5
