"""Meetings 6 (ORCH-1268): orch Companion sends a finished recording to our transcription service and keeps the
transcript with times and me/others; when the service is down the person sees a plain message and the recording is
kept for a retry. The service here is a fake that speaks contracts/transcription-api.md (encrypted jobs)."""

import base64
import hashlib
import json
import os
import shutil
import socket
import struct
import subprocess
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

import pytest
from conftest import as_helper, jrun
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.ciphers.aead import AESGCM
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

HERE = Path(__file__).parent
SWIFT_DIR = HERE.parents[2] / "companion" / "mac"
TEMPLATE = HERE.parent / "src" / "orch_personal" / "way_templates" / "companion"
TOKEN = "ort_" + "A" * 43
MAC = pytest.mark.skipif(
    sys.platform != "darwin" or not shutil.which("swiftc"), reason="needs macOS and swiftc"
)


def unb64(s):
    return base64.urlsafe_b64decode(s + "=" * (-len(s) % 4))


def result_key(job_key):
    return HKDF(hashes.SHA256(), 32, salt=None, info=b"orch-transcription result v1").derive(job_key)


def opf1_open(blob, key):
    plain = AESGCM(key).decrypt(blob[4:16], blob[16:], b"OPF1")
    n = struct.unpack(">I", plain[:4])[0]
    head = json.loads(plain[4 : 4 + n])
    body = plain[4 + n :]
    assert head["size"] == len(body)
    return head, body


def opf1_seal(head, body, key):
    iv = os.urandom(12)
    h = json.dumps(head).encode()
    return b"OPF1" + iv + AESGCM(key).encrypt(iv, struct.pack(">I", len(h)) + h + body, b"OPF1")


def tone(pcm_bytes):
    """Which fake tone a WAV piece holds (440 Hz = the fake microphone, 660 Hz = the fake call sound), and where."""
    import array

    a = array.array("h")
    a.frombytes(pcm_bytes)
    nz = [i for i, v in enumerate(a) if v]
    if not nz:
        return None, 0, 0
    first, last = nz[0], nz[-1]
    crossings = sum(1 for i in range(first + 1, last) if (a[i] >= 0) != (a[i - 1] >= 0))
    secs = (last - first) / 16000
    hz = crossings / 2 / secs if secs else 0
    return (
        (440 if abs(hz - 440) < 30 else 660 if abs(hz - 660) < 30 else round(hz)),
        first / 16000,
        last / 16000,
    )


class FakeService:
    """contracts/transcription-api.md jobs, in memory. mode: ok | refuse (401) | fail (job failed) | overrun (the
    last segment ends 25 s past the piece, as whisper stamps a short piece up to its 30 s window).
    loading: polls a job stays `waiting` while the model loads, as our service does after an idle unload (ORCH-2644);
    `GET /v1/health` says `model_loaded` false until then."""

    def __init__(self, port=0, mode="ok", loading=0):
        self.mode = mode
        self.loading = loading
        self.loaded = loading == 0
        self.jobs = {}
        self.posts = 0
        self.tries = 0  # every request that reached the service, also refused ones
        self.deleted = []
        self.seen = []  # (name, tone, first, last) per uploaded piece
        svc = self

        class H(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def _send(self, code, body=b"", ctype="application/json"):
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _auth(self):
                svc.tries += 1
                if self.headers.get("Authorization") != f"Bearer {TOKEN}" or svc.mode == "refuse":
                    self._send(401, b'{"error":"unauthorized","message":"x"}')
                    return False
                return True

            def do_POST(self):
                body = self.rfile.read(int(self.headers.get("Content-Length") or 0))
                if not self._auth():
                    return
                if self.path.startswith("/v1/jobs") and self.path.count("/") == 2:
                    svc.posts += 1
                    key = unb64(self.headers["X-Orch-Job-Key"])
                    head, wav = opf1_open(body, key)
                    assert head["type"] == "audio/wav" and wav[:4] == b"RIFF" and wav[8:12] == b"WAVE"
                    hz, first, last = tone(wav[44:])
                    svc.seen.append((head["name"], hz, first, last))
                    jid = f"j{svc.posts}"
                    svc.jobs[jid] = {"key": key, "hz": hz, "first": first, "last": last, "polls": 0}
                    self._send(202, json.dumps({"id": jid, "status": "waiting"}).encode())
                else:
                    self._send(404, b'{"error":"not_found"}')

            def do_GET(self):
                if self.path == "/v1/health":  # no key, never loads the model
                    body = {"ok": True, "version": "0.2.0", "model_loaded": svc.loaded}
                    return self._send(200, json.dumps(body).encode())
                if not self._auth():
                    return
                parts = self.path.split("/")
                job = svc.jobs.get(parts[3]) if len(parts) > 3 else None
                if not job:
                    return self._send(404, b'{"error":"not_found"}')
                if len(parts) == 4:
                    if not svc.loaded and job["polls"] < svc.loading:
                        job["polls"] += 1
                        st = "waiting"  # the model loads first
                    else:
                        if not svc.loaded:
                            svc.loaded, job["polls"] = True, 0
                        job["polls"] += 1
                        st = "running" if job["polls"] < 2 else ("failed" if svc.mode == "fail" else "done")
                        if svc.mode == "stuck":  # a job that never leaves running (ORCH-3798)
                            st = "running"
                    out = {"id": parts[3], "status": st}
                    if st == "failed":
                        out["error"] = "transcription_failed"
                    return self._send(200, json.dumps(out).encode())
                segs = (
                    []
                    if job["hz"] is None
                    else [{"start": job["first"], "end": job["last"], "text": f" tone {job['hz']} "}]
                )
                if svc.mode == "overrun" and segs:
                    segs.append({"start": job["last"], "end": job["last"] + 25, "text": " Danke. "})
                res = json.dumps({"text": "", "language": "de", "duration": 1, "segments": segs}).encode()
                blob = opf1_seal(
                    {"name": "transcript.json", "type": "application/json", "size": len(res)},
                    res,
                    result_key(job["key"]),
                )
                self._send(200, blob, "application/octet-stream")

            def do_DELETE(self):
                if not self._auth():
                    return
                jid = self.path.split("/")[3]
                svc.jobs.pop(jid, None)
                svc.deleted.append(jid)
                self._send(204)

        self.server = ThreadingHTTPServer(("127.0.0.1", port), H)
        self.port = self.server.server_address[1]
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def stop(self):
        self.server.shutdown()
        self.server.server_close()


def free_port():
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


@pytest.fixture(scope="module")
def companion_exe(tmp_path_factory):
    out = tmp_path_factory.mktemp("companion-build")
    subprocess.run([str(SWIFT_DIR / "build.sh"), str(out)], check=True, capture_output=True, timeout=600)
    return out / "orch Companion.app" / "Contents" / "MacOS" / "orch-companion"


# The workspace in these runs is the way in template itself: its name in Companion's folder (companion_files.me).
WS = hashlib.sha256(str(TEMPLATE.resolve()).encode()).hexdigest()[:16]


YES_CALL = "0 com.microsoft.teams2 on\n3 answer yes\n9 com.microsoft.teams2 off\n"


class Companion:
    """orch Companion headless with a fake call (yes at 3 s, call app off at 9 s) and fake audio; the wanted file
    is renewed every second as the workspace would, with the transcription service."""

    def __init__(self, exe, home, port, others=None, call=YES_CALL, own=False, mic=False, env=None):
        self.home = home
        self.others = others or {}  # more workspaces that want calls: name -> service
        (home / "wanted").mkdir(parents=True)
        self.keys = home.parent / (home.name + "-keys")
        fake = home.parent / (home.name + ".txt")
        fake.write_text(call)
        self.service = {"url": f"http://127.0.0.1:{port}", "token": TOKEN}
        if own:  # orch Companion's own service (Settings), as its test store keeps it; no workspace at all
            self.keys.mkdir(parents=True)
            (self.keys / "transcription").write_text(json.dumps({"url": self.service["url"], "key": TOKEN}))
            self.service = None
        self.renew()
        env = {
            **os.environ,
            "ORCH_COMPANION_HOME": str(home),
            "ORCH_COMPANION_TEST_KEYS": str(self.keys),
            "ORCH_COMPANION_PIECE_SECONDS": "4",
            "ORCH_COMPANION_RETRY_SECONDS": "1",
            "ORCH_COMPANION_POLL_SECONDS": "0.1",
            **(env or {}),
        }
        argv = [str(exe), "--headless", "--fake-input", str(fake), "--fake-audio"]
        if mic:  # the real microphone path on a fake device; "<seconds> mic <hz>" lines switch it (ORCH-3031)
            argv.append("--fake-mic")
        self.p = subprocess.Popen(argv, env=env)
        self.stop_renew = threading.Event()
        threading.Thread(target=self._renew_loop, daemon=True).start()

    def renew(self):
        if self.service is None:  # no workspace on this Mac (ORCH-3045): no wanted file at all
            return
        for name, service in [(WS, self.service), *self.others.items()]:
            p = self.home / "wanted" / f"{name}.json"
            p.write_text(json.dumps({"v": 1, "jobs": ["calls"], "service": service}))
            os.chmod(p, 0o600)

    def _renew_loop(self):
        while not self.stop_renew.wait(1):
            self.renew()

    def transcript(self):
        for d in (self.home / "recordings").glob("*"):
            try:
                return d, json.loads((d / "transcript.json").read_text())
            except (OSError, ValueError):
                pass
        return None, None

    def wait(self, check, secs):
        end = time.time() + secs
        while time.time() < end:
            d, t = self.transcript()
            if t and check(t):
                return d, t
            time.sleep(0.3)
        raise AssertionError(f"waited {secs}s: {self.transcript()[1]}")

    def close(self):
        self.stop_renew.set()
        self.p.terminate()
        self.p.wait(timeout=10)


def digest(d):
    return {f.name: hashlib.sha256(f.read_bytes()).hexdigest() for f in d.iterdir() if f.suffix == ".ocr"}


@MAC
def test_after_the_call_the_transcript_comes_back_with_times_and_me_and_others(tmp_path, companion_exe):
    svc = FakeService()
    user = tmp_path / "user"  # the person's home: the way in finds Companion's folder there
    c = Companion(companion_exe, user / "Library" / "Application Support" / "orch Companion", svc.port)
    try:
        d, t = c.wait(lambda t: t["state"] == "done", 90)
    finally:
        c.close()
        svc.stop()
    lines = t["lines"]
    assert {x["who"] for x in lines} == {"me", "others"}
    for x in lines:
        assert x["text"] == ("tone 440" if x["who"] == "me" else "tone 660"), (
            x
        )  # each track keeps its speaker
        assert 0 <= x["start"] <= x["end"] <= t["minutes"] * 60 + 30
    assert [x["start"] for x in lines] == sorted(x["start"] for x in lines)
    assert any(x["start"] >= 4 for x in lines)  # later pieces moved onto the recording's timeline
    assert len(svc.seen) >= 4 and {s[0].split("-")[0] for s in svc.seen} == {"me", "others"}
    assert t["language"] == "de" and t["app"] == "Teams" and t["id"] == d.name and "problem" not in t
    assert sorted(svc.deleted) == sorted(f"j{i + 1}" for i in range(svc.posts))  # every job deleted after use
    assert oct((d / "transcript.json").stat().st_mode & 0o777) == "0o600"
    assert not list(d.glob("piece-*")) and (d / "me.ocr").exists() and (d / "others.ocr").exists()
    assert sorted(p.name for p in c.keys.iterdir()) == [d.name]  # job keys are gone, the recording key stays
    # the way in (step 7) lists it as a meeting with Me / Others lines
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(user)}
    run = lambda req: json.loads(
        subprocess.run(
            [sys.executable, "-B", "meetings.py"],
            cwd=TEMPLATE,
            env=env,
            input=json.dumps(req),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    (m,) = run({"action": "meetings", "values": {}})["meetings"]
    assert m["ref"] == d.name
    page = run({"action": "meeting", "values": {"ref": m["ref"], "rev": m["rev"], "cursor": None}})
    assert {x["who"] for x in page["transcript"]} == {"Me", "Others"}


@MAC
def test_a_last_line_stamped_past_the_piece_end_still_gives_the_transcript(tmp_path, companion_exe):
    """ORCH-3432: the owner's 56-minute call failed with 'The transcript could not be made'. Whisper stamps the last
    words of a short piece up to the end of its 30 s window; such a time is moved onto the piece's end, never a
    reason to refuse the piece three times."""
    svc = FakeService(mode="overrun")
    c = Companion(companion_exe, tmp_path / "home", svc.port)
    try:
        _d, t = c.wait(lambda t: t["state"] in ("done", "failed"), 90)
    finally:
        c.close()
        svc.stop()
    assert t["state"] == "done", t.get("problem")
    assert any(x["text"] == "Danke." for x in t["lines"])
    for x in t["lines"]:
        assert 0 <= x["start"] <= x["end"] <= t["minutes"] * 60 + 30
    assert svc.posts == len(svc.seen)  # every piece once: nothing was sent again


@MAC
def test_with_no_workspace_the_own_service_makes_the_transcript(tmp_path, companion_exe):
    """ORCH-3045: orch Companion records and transcribes on its own; no workspace hands anything over."""
    svc = FakeService()
    c = Companion(companion_exe, tmp_path / "home", svc.port, own=True)
    try:
        _d, t = c.wait(lambda t: t["state"] == "done", 90)
    finally:
        c.close()
        svc.stop()
    assert not list((tmp_path / "home" / "wanted").iterdir())  # really no workspace
    assert {x["who"] for x in t["lines"]} == {"me", "others"} and "problem" not in t
    assert len(svc.seen) >= 2


@MAC
def test_record_now_records_an_in_person_meeting_with_no_call(tmp_path, companion_exe):
    """ORCH-3045, owner: "i can click just record now and then it records just audio without teams call". No call
    app runs; Record now at 1 s, Stop at 7 s; only the microphone is kept and the own service transcribes it."""
    svc = FakeService()
    c = Companion(companion_exe, tmp_path / "home", svc.port, call="1 record\n7 stop\n", own=True)
    try:
        d, t = c.wait(lambda t: t["state"] == "done", 90)
    finally:
        c.close()
        svc.stop()
    info = json.loads((d / "info.json").read_text())
    assert info["app"] == "In person" and info["state"] == "done" and info["why"] == "you stopped it"
    assert {x["who"] for x in t["lines"]} == {"me"}  # no call sound: the room is on the microphone only
    assert svc.seen


def _tones_fit(lines):
    """Every line long enough to measure its tone (a last piece can be a few samples) keeps its speaker."""
    long = [x for x in lines if x["end"] - x["start"] >= 1]
    return bool(long) and all(x["text"] == ("tone 440" if x["who"] == "me" else "tone 660") for x in long)


def _now(home):
    try:
        return json.loads((home / "now.json").read_text())
    except (OSError, ValueError):
        return {}


@MAC
def test_a_microphone_switch_during_a_recording_goes_on_with_the_new_microphone(tmp_path, companion_exe):
    """ORCH-3031: the microphone changes 3 s into the recording (48 kHz -> 44.1 kHz device). The same recording
    goes on, ends with the call as done, and the transcript has my words from after the switch too."""
    svc = FakeService()
    call = "0 com.microsoft.teams2 on\n3 answer yes\n6 mic 44100\n9 com.microsoft.teams2 off\n"
    c = Companion(companion_exe, tmp_path / "home", svc.port, call=call, own=True, mic=True)
    try:
        d, t = c.wait(lambda t: t["state"] == "done", 90)
        now = _now(c.home)
    finally:
        c.close()
        svc.stop()
    info = json.loads((d / "info.json").read_text())
    assert info["state"] == "done" and info["why"] == "the call ended", info
    assert len(list((c.home / "recordings").iterdir())) == 1  # no second recording after the switch
    assert "problem" not in now, now
    me = [x for x in t["lines"] if x["who"] == "me"]
    assert me and _tones_fit(t["lines"]), t["lines"]
    assert max(x["end"] for x in me) >= 8, me  # the switch was about 3 s in: the new microphone is in it
    assert info["seconds"] >= 10, info  # no long hole: about 14 s of call, all but the moment of the switch


@MAC
def test_a_microphone_that_is_gone_ends_the_recording_and_the_part_so_far_is_transcribed(
    tmp_path, companion_exe
):
    """ORCH-3031: the microphone is gone 4 s into the recording and does not come back while the call goes on.
    The recording ends by itself (never left as "recording"), both tracks are ended, the part so far gets its
    transcript, the person is told why, and the same call does not start a second recording."""
    svc = FakeService()
    call = "0 com.microsoft.teams2 on\n3 answer yes\n7 mic 0\n40 com.microsoft.teams2 off\n"
    c = Companion(companion_exe, tmp_path / "home", svc.port, call=call, own=True, mic=True)
    try:
        d, t = c.wait(lambda t: t["state"] == "done", 90)
        now = _now(c.home)
        info = json.loads((d / "info.json").read_text())
        read = subprocess.run(
            [str(companion_exe), "--headless", "--read-recording", str(d)],
            env={**os.environ, "ORCH_COMPANION_HOME": str(c.home), "ORCH_COMPANION_TEST_KEYS": str(c.keys)},
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )
    finally:
        c.close()
        svc.stop()
    assert now.get("state") == "call", now  # the call still runs: the recording ended on its own
    assert info["state"] == "stopped" and info["why"] == "the microphone could not be recorded", info
    assert info["ended"] and 2 <= info["seconds"] <= 8, info
    assert now.get("problem") == "Recording stopped: the microphone could not be recorded", now
    tracks = json.loads(read.stdout)
    assert tracks["me"]["state"] == "complete" and tracks["others"]["state"] == "complete", tracks
    assert {x["who"] for x in t["lines"]} == {"me", "others"} and "problem" not in t
    assert _tones_fit(t["lines"]), t["lines"]
    assert len(list((c.home / "recordings").iterdir())) == 1  # not started again in this call


@MAC
def test_a_call_that_starts_during_record_now_is_not_recorded_on_its_own(tmp_path, companion_exe):
    """Record now runs; a Teams call starts and a Yes comes in: still one recording, the in-person one, with no
    call sound; after Stop nothing else starts for that call."""
    svc = FakeService()
    script = "0 record\n1 com.microsoft.teams2 on\n4 answer yes\n7 stop\n12 com.microsoft.teams2 off\n"
    c = Companion(companion_exe, tmp_path / "home", svc.port, call=script, own=True)
    try:
        _d, t = c.wait(lambda t: t["state"] == "done", 90)
        time.sleep(3)
    finally:
        c.close()
        svc.stop()
    assert [
        json.loads((x / "info.json").read_text())["app"] for x in (tmp_path / "home" / "recordings").iterdir()
    ] == ["In person"]
    assert {x["who"] for x in t["lines"]} == {"me"}


@MAC
def test_with_no_workspace_and_no_own_service_it_says_to_set_one_up(tmp_path, companion_exe):
    svc = FakeService()
    c = Companion(companion_exe, tmp_path / "home", svc.port)
    c.service = None
    for f in (tmp_path / "home" / "wanted").iterdir():
        f.unlink()
    try:
        _d, t = c.wait(lambda t: t["state"] == "waiting" and "Settings" in t.get("problem", ""), 60)
    finally:
        c.close()
        svc.stop()
    assert not svc.seen  # nothing was sent anywhere
    assert t["problem"].startswith("Transcript waits: set up the transcription service in Settings.")


def way_in(user, req):
    """The Personal Meetings way in (step 7) as the dashboard calls it, for the person whose home is `user`."""
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(user)}
    out = subprocess.run(
        [sys.executable, "-B", "meetings.py"],
        cwd=TEMPLATE,
        env=env,
        input=json.dumps(req),
        capture_output=True,
        text=True,
        check=True,
    )
    return json.loads(out.stdout)


@MAC
def test_a_service_that_first_loads_its_model_is_waited_for_without_a_problem(tmp_path, companion_exe):
    """ORCH-1195 c3 with ORCH-2644: our service drops its model when idle; the first job then waits while it
    loads. Companion waits (no problem shown, nothing sent twice), gets the transcript, and Meetings shows it."""
    svc = FakeService(loading=25)
    user = tmp_path / "user"
    c = Companion(companion_exe, user / "Library" / "Application Support" / "orch Companion", svc.port)
    seen = []
    try:
        end = time.time() + 120
        while time.time() < end:
            _, t = c.transcript()
            if t:
                seen.append((t["state"], t.get("problem")))
                if t["state"] == "done":
                    break
            time.sleep(0.2)
    finally:
        c.close()
        svc.stop()
    assert seen and seen[-1] == ("done", None), seen[-5:]
    assert all(p is None for _, p in seen), [x for x in seen if x[1]]  # loading is not a problem
    assert svc.loaded and svc.posts == len(svc.deleted)  # one job per piece, each deleted after use
    assert {x["who"] for x in t["lines"]} == {"me", "others"}
    (m,) = way_in(user, {"action": "meetings", "values": {}})["meetings"]
    page = way_in(user, {"action": "meeting", "values": {"ref": m["ref"], "rev": m["rev"], "cursor": None}})
    assert {x["who"] for x in page["transcript"]} == {"Me", "Others"}


@MAC
def test_without_yes_nothing_reaches_the_service_or_meetings(tmp_path, companion_exe):
    """Only after everyone agreed: a call with no answer (or no) is not recorded, the service never hears of it
    and Meetings lists nothing, though a workspace with a service wants calls the whole time."""
    svc = FakeService()
    user = tmp_path / "user"
    home = user / "Library" / "Application Support" / "orch Companion"
    c = Companion(
        companion_exe,
        home,
        svc.port,
        call="0 com.microsoft.teams2 on\n4 answer no\n9 com.microsoft.teams2 off\n",
    )
    try:
        end = time.time() + 30
        states = set()
        while time.time() < end:
            try:
                now = json.loads((home / "now.json").read_text())
            except (OSError, ValueError):
                now = {}
            states.add((now.get("state"), now.get("consent")))
            if ("idle", None) in states and ("call", "declined") in states:
                break
            time.sleep(0.3)
        time.sleep(6)  # more than one pass of the sender (every 5 s)
    finally:
        c.close()
        svc.stop()
    assert ("call", "declined") in states, states
    assert svc.tries == 0
    assert not (home / "recordings").exists() or not any((home / "recordings").iterdir())
    assert way_in(user, {"action": "meetings", "values": {}})["meetings"] == []


@MAC
def test_service_down_shows_a_plain_message_keeps_the_recording_and_retries(tmp_path, companion_exe):
    port = free_port()
    c = Companion(companion_exe, tmp_path / "home", port)
    svc = None
    try:
        d, t = c.wait(
            lambda t: t["state"] == "waiting" and "cannot be reached" in (t.get("problem") or ""), 60
        )
        assert "The recording is kept." in t["problem"] and "tries again at" in t["problem"]
        now = json.loads((c.home / "now.json").read_text())
        deadline = time.time() + 10
        while "transcript_problem" not in now and time.time() < deadline:
            time.sleep(0.3)
            now = json.loads((c.home / "now.json").read_text())
        assert "cannot be reached" in now["transcript_problem"]
        before = digest(d)
        assert set(before) == {"me.ocr", "others.ocr"} and (c.keys / d.name).exists()
        time.sleep(2.5)  # a few failed tries
        assert digest(d) == before and (c.keys / d.name).exists()  # kept, untouched
        svc = FakeService(port)  # the service is back
        d, t = c.wait(lambda t: t["state"] == "done", 60)
        assert {x["who"] for x in t["lines"]} == {"me", "others"} and "problem" not in t
    finally:
        c.close()
        if svc:
            svc.stop()


@MAC
def test_a_job_that_never_finishes_goes_back_to_the_line_and_says_so(tmp_path, companion_exe):
    # ORCH-3798: the wait for one piece's job has an end; the job is deleted on the service, the wait is shown
    svc = FakeService(mode="stuck")
    c = Companion(companion_exe, tmp_path / "home", svc.port, env={"ORCH_COMPANION_PIECE_WAIT_SECONDS": "2"})
    try:
        _, t = c.wait(lambda t: t["state"] == "waiting" and "is busy" in (t.get("problem") or ""), 60)
        assert "tries again at" in t["problem"] and "The recording is kept." in t["problem"]
        assert svc.deleted, "the stuck job was not deleted on the service"
        svc.mode = "ok"  # the service works again: the transcript comes
        _, t = c.wait(lambda t: t["state"] == "done", 60)
        assert {x["who"] for x in t["lines"]} == {"me", "others"}
    finally:
        c.close()
        svc.stop()


@MAC
def test_a_refused_key_is_said_plainly_and_not_tried_again_and_again(tmp_path, companion_exe):
    svc = FakeService(mode="refuse")
    c = Companion(companion_exe, tmp_path / "home", svc.port)
    try:
        d, t = c.wait(lambda t: "did not accept" in (t.get("problem") or ""), 60)
        n = svc.tries
        time.sleep(12)  # more than two passes of the sender (one every 5 s)
        assert svc.tries == n  # not asked again until the setting changes
        assert digest(d) and t["state"] == "waiting"
        svc.mode = "fail"  # a new key: tried again; the service then fails every job
        c.service = {"url": f"http://localhost:{svc.port}", "token": TOKEN}
        c.renew()
        d, t = c.wait(lambda t: t["state"] == "failed", 60)
        assert t["problem"] == (
            "The transcript could not be made: the transcription service could not transcribe a part. "
            "The recording is kept; Try Again in Recordings."
        )  # ORCH-3432: it says why
        assert digest(d)
    finally:
        c.close()
        svc.stop()


@MAC
def test_two_workspaces_with_different_services_never_pick_one_by_order(tmp_path, companion_exe):
    svc, other = FakeService(), FakeService()
    c = Companion(
        companion_exe,
        tmp_path / "home",
        svc.port,
        others={"ws2": {"url": f"http://127.0.0.1:{other.port}", "token": TOKEN}},
    )
    try:
        # two workspaces used Companion: nothing is sent until the person picks which get the call (ORCH-1269)
        d, t = c.wait(lambda t: "until you pick" in (t.get("problem") or ""), 60)
        assert svc.tries == 0 and other.tries == 0
        (d / "pick.json").write_text(json.dumps({"v": 1, "for": [WS, "ws2"], "at": "2026-11-22T12:00:00Z"}))
        _, t = c.wait(lambda t: "different transcription services" in (t.get("problem") or ""), 60)
        assert t["state"] == "waiting" and svc.tries == 0 and other.tries == 0  # nothing sent anywhere
    finally:
        c.close()
        svc.stop()
        other.stop()


# ---- the workspace side: the service setting and handing it to orch Companion -----------------------------------


@pytest.fixture
def companion_home(tmp_path, monkeypatch):
    home = tmp_path / "home"
    monkeypatch.setenv("HOME", str(home))
    return home / "Library" / "Application Support" / "orch Companion"


def test_only_the_person_sets_the_service_and_only_https_or_the_private_network(cli, ws, monkeypatch):
    from orch_personal import meetings_live

    assert jrun(cli, "meetings", "service")[1]["set"] is False
    with pytest.raises(meetings_live.Refused, match="Plain http"):
        meetings_live.check_service_url("http://example.com:8104")
    with pytest.raises(meetings_live.Refused, match="web address"):
        meetings_live.check_service_url("https://user:pw@example.com")
    assert meetings_live.check_service_url("http://127.0.0.1:8104/") == "http://127.0.0.1:8104"
    assert meetings_live.check_service_url("https://t.example:8104") == "https://t.example:8104"
    with pytest.raises(meetings_live.Refused, match="ort_"):
        meetings_live.set_service(ws, "https://t.example", "nope")
    r = meetings_live.set_service(ws, "https://t.example:8104", TOKEN)
    assert r == {"set": True, "url": "https://t.example:8104"}
    f = ws / ".orch" / "secrets" / "transcription.json"
    assert oct(f.stat().st_mode & 0o777) == "0o600"
    shown = jrun(cli, "meetings", "service")[1]
    assert shown["url"] == "https://t.example:8104" and TOKEN not in json.dumps(
        shown
    )  # the key is never shown
    as_helper(monkeypatch)
    assert jrun(cli, "meetings", "service", "--off")[0] != 0
    monkeypatch.delenv("ORCH_RUN")
    monkeypatch.delenv("ORCH_AGENT")
    monkeypatch.delenv("ORCH_TICKET")
    assert jrun(cli, "meetings", "service", "--off")[1]["set"] is False
    assert json.loads(f.read_text()) == {"off": True}  # the key is gone; off stays off (ORCH-2903)


def test_an_address_typed_with_capital_letters_is_really_set(cli, ws):
    """ "HTTPS://..." was answered with set: true, but the saved address then read as not in the agreed form:
    Meetings showed no service and orch Companion got none."""
    from orch_personal import meetings_live

    r = meetings_live.set_service(ws, "HTTPS://T.example:8104/", TOKEN)
    assert r == {"set": True, "url": "https://T.example:8104"}
    assert meetings_live.service(ws) == {"url": "https://T.example:8104", "token": TOKEN}
    assert jrun(cli, "meetings", "service")[1]["set"] is True
    assert meetings_live.check_service_url("HTTP://127.0.0.1:8104") == "http://127.0.0.1:8104"


@pytest.mark.skipif(
    "faketime" in os.environ.get("LD_PRELOAD", ""), reason="the way in sees the real clock, not libfaketime's"
)
def test_the_look_hands_the_service_to_companion_and_shows_its_problem(cli, ws, companion_home):
    from orch_personal import meetings_live

    companion_home.mkdir(parents=True)
    now = {
        "v": 1,
        "state": "idle",
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "instance": "a1",
        "transcript_problem": "Transcript waits: the transcription service cannot be reached.",
    }
    (companion_home / "now.json").write_text(json.dumps(now))
    assert jrun(cli, "add", "meetings")[0] == 0
    assert jrun(cli, "meetings", "companion")[0] == 0
    assert jrun(cli, "ways", "on", "companion")[0] == 0
    meetings_live.look(ws)
    (wanted,) = (companion_home / "wanted").glob("*.json")
    assert "service" not in json.loads(wanted.read_text())  # none set: nothing handed over
    meetings_live.set_service(ws, "https://t.example:8104", TOKEN)
    meetings_live.look(ws)
    assert json.loads(wanted.read_text())["service"] == {"url": "https://t.example:8104", "token": TOKEN}
    assert oct(wanted.stat().st_mode & 0o777) == "0o600"
    live = meetings_live.live(ws)
    assert live["transcript_problem"].startswith("Transcript waits")
    meetings_live.remove_service(ws)
    meetings_live.look(ws)
    assert "service" not in json.loads(wanted.read_text())  # turned off: Companion no longer gets it


# --- ORCH-2903: the relay admin gives this workspace the transcription service; nobody types an address or key ---
RELAY_SVC = {"url": "https://t.example:8104", "token": "ort_" + "R" * 43}


def relay_gives(monkeypatch, svc):
    """The relay admin's key orch-transcription as the last relay refresh stored it (keystore.admin_value is tested
    in the core: test_secret_store.py)."""
    from orch import keystore

    monkeypatch.setattr(
        keystore,
        "admin_value",
        lambda root, name: json.dumps(svc) if svc and name == "orch-transcription" else None,
    )


def test_the_relay_admins_service_reaches_companion_and_the_person_keeps_control(
    cli, ws, companion_home, monkeypatch
):
    from orch_personal import meetings_live

    companion_home.mkdir(parents=True)
    now = {
        "v": 1,
        "state": "idle",
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "instance": "a1",
    }
    (companion_home / "now.json").write_text(json.dumps(now))
    assert jrun(cli, "add", "meetings")[0] == 0
    assert jrun(cli, "meetings", "companion")[0] == 0
    assert jrun(cli, "ways", "on", "companion")[0] == 0
    f = ws / ".orch" / "secrets" / "transcription.json"

    def handed():
        meetings_live.look(ws)
        (wanted,) = (companion_home / "wanted").glob("*.json")
        return json.loads(wanted.read_text()).get("service")

    assert handed() is None  # the relay gives none
    with pytest.raises(meetings_live.Refused, match="relay admin gives this workspace no"):
        meetings_live.use_relay(ws)
    relay_gives(monkeypatch, RELAY_SVC)
    assert handed() == RELAY_SVC  # picked on the relay: Companion gets it with no address or key typed
    code, out, _ = cli("meetings", "service")
    assert code == 0 and "from your relay admin" in out and RELAY_SVC["token"] not in out
    st = jrun(cli, "meetings", "service")[1]
    st.pop("next", None)
    assert st == {"set": True, "url": RELAY_SVC["url"], "from": "relay", "off": False, "relay": True}
    # only the person turns it off, and off stays off while the relay still gives one
    as_helper(monkeypatch)
    assert jrun(cli, "meetings", "service", "--off")[0] != 0
    assert jrun(cli, "meetings", "service", "--relay")[0] != 0
    for k in ("ORCH_RUN", "ORCH_AGENT", "ORCH_TICKET"):
        monkeypatch.delenv(k)
    st = jrun(cli, "meetings", "service", "--off")[1]
    assert st["set"] is False and st["off"] is True and st["relay"] is True
    assert handed() is None and json.loads(f.read_text()) == {"off": True}
    st = jrun(cli, "meetings", "service", "--relay")[1]
    assert st["from"] == "relay" and not f.exists() and handed() == RELAY_SVC
    # the person's own service wins over the relay's
    meetings_live.set_service(ws, "https://own.example", TOKEN)
    assert handed() == {"url": "https://own.example", "token": TOKEN}
    assert meetings_live.service_status(ws)["from"] == "own"
    # an own setting that cannot be read never sends recordings to the relay's service instead
    f.write_text("{not json")
    assert handed() is None and meetings_live.service_status(ws)["set"] is False
    f.unlink()
    # unpicked on the relay (gone after its refresh): Companion no longer gets it
    relay_gives(monkeypatch, None)
    assert handed() is None and meetings_live.service_status(ws) == {
        "set": False,
        "url": None,
        "from": None,
        "off": False,
        "relay": False,
    }
    # a relay value in the wrong form or plain http outside the private network is not handed over
    meetings_live._RELAY_URL_OK.clear()
    for bad in ({"url": "http://example.com:8104", "token": RELAY_SVC["token"]}, {"url": RELAY_SVC["url"]}):
        relay_gives(monkeypatch, bad)
        assert handed() is None
    # off stays off: also when the relay gives a service only later (its refresh after the person turned it off)
    relay_gives(monkeypatch, None)
    meetings_live.set_service(ws, "https://own.example", TOKEN)
    assert jrun(cli, "meetings", "service", "--off")[1]["set"] is False
    assert json.loads(f.read_text()) == {"off": True} and TOKEN not in f.read_text()
    relay_gives(monkeypatch, RELAY_SVC)
    assert handed() is None and meetings_live.service_status(ws)["off"] is True


class WorkspaceCompanion(Companion):
    """orch Companion whose wanted file comes from the workspace's own look, as on the person's Mac."""

    def __init__(self, exe, home, port, root):
        self.root = root
        super().__init__(exe, home, port)

    def renew(self):
        from orch_personal import meetings_live

        meetings_live.look(self.root)


@MAC
def test_a_workspace_the_relay_admin_picked_gets_the_call_transcript_without_typing(
    cli, ws, tmp_path, companion_exe, monkeypatch
):
    """Done when of ORCH-2903: the relay admin picked this workspace; nobody typed an address or key; the call's
    transcript arrives in its Meetings."""
    from orch_personal import meetings_live
    from orch_personal import ways as ways_mod

    svc = FakeService()
    user = tmp_path / "user"
    monkeypatch.setenv("HOME", str(user))
    home = user / "Library" / "Application Support" / "orch Companion"
    home.mkdir(parents=True)
    now = {
        "v": 1,
        "state": "idle",
        "updated": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "instance": "a1",
    }
    (home / "now.json").write_text(json.dumps(now))
    assert jrun(cli, "add", "meetings")[0] == 0
    assert jrun(cli, "meetings", "companion")[0] == 0
    assert jrun(cli, "ways", "on", "companion")[0] == 0
    relay_gives(monkeypatch, {"url": f"http://127.0.0.1:{svc.port}", "token": TOKEN})
    assert not (ws / ".orch" / "secrets" / "transcription.json").exists()  # nothing typed
    shutil.rmtree(home / "wanted", ignore_errors=True)
    c = WorkspaceCompanion(companion_exe, home, svc.port, ws)
    try:
        _, t = c.wait(lambda t: t["state"] == "done", 90)
    finally:
        c.close()
        svc.stop()
    assert {x["who"] for x in t["lines"]} == {"me", "others"} and svc.posts >= 1
    way = ways_mod.folder(ws) / meetings_live.COMPANION_WAY
    env = {"PATH": os.environ.get("PATH", ""), "HOME": str(user)}
    run = lambda req: json.loads(
        subprocess.run(
            [sys.executable, "-B", "meetings.py"],
            cwd=way,
            env=env,
            input=json.dumps(req),
            capture_output=True,
            text=True,
            check=True,
        ).stdout
    )
    (m,) = run({"action": "meetings", "values": {}})["meetings"]
    page = run({"action": "meeting", "values": {"ref": m["ref"], "rev": m["rev"], "cursor": None}})
    assert {x["who"] for x in page["transcript"]} == {"Me", "Others"}
