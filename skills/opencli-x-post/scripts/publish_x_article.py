#!/usr/bin/env python3
"""Publish an X Article package through OpenCLI on a logged-in Chrome box.

One file, two roles:

* Local driver (default): validates a local package directory, then ships
  this script plus the package to the box as base64 over the Instabox exec
  API (or a user-supplied --ssh command), starts the on-box runner in the
  background, and polls for its JSON result. No shell ever interpolates the
  article text, so ``$`` amounts cannot be shell-expanded.
* On-box runner (``--on-box --payload-file ...``, internal): drives
  ``opencli`` with argv lists only, following the flow verified live on
  2026-12-08..12 (see the opencli-x-post skill).

Modes: ``--dry-run`` (local validation only, no X touch), ``--check``
(doctor + Articles login check on the box, creates no draft), ``--publish``
(fill, publish, share post, Reply 1). With no mode flag it defaults to
``--dry-run`` so a bare invocation can never publish.

No credential is read or stored here. The Instabox key stays in the secure
connection behind the helper; an SSH command, if used, is supplied by the
user at run time and never hardcoded. Without ``--power-cycle`` the box is
left as found. With ``--power-cycle`` (the daily cron rule, owner
2026-12-12) the machine is turned on before box work -- resume if
suspended, start if stopped, leave if running, poll until ``running`` --
and suspended via the Instabox API after the result is retrieved, on
success or failure, then polled until ``suspended``. Dry-run never
touches the box or its power state.
"""

import argparse
import base64
import csv
import gzip
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import time
import uuid
from pathlib import Path

URL_RE = re.compile(r"https?://[^\s)\"'<>]+")
IMAGE_MARKER_RE = re.compile(r"^\s*\[IMAGE_[^\]]*\]\s*$")
ARTICLE_URL_RE = re.compile(r"(?:https://x\.com)?/([A-Za-z0-9_]+)/article/(\d+)")
STATUS_URL_RE = re.compile(r"(?:https://x\.com)?/([A-Za-z0-9_]+)/status/(\d+)")
EDIT_URL_RE = re.compile(r"/compose/articles/edit/(\d+)")


def sha256_text(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def word_count(text):
    return len(text.split())


# --------------------------------------------------------------------------
# Package loading and validation (local, also re-checked on the box)
# --------------------------------------------------------------------------

def strip_image_markers(body):
    lines = [ln for ln in body.splitlines() if not IMAGE_MARKER_RE.match(ln)]
    text = "\n".join(lines)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip("\n") + "\n"


def load_package(package_dir):
    pkg = Path(package_dir).expanduser()
    if not pkg.is_dir():
        raise ValueError(f"package dir not found: {pkg}")

    def read(name):
        path = pkg / name
        return path.read_text(encoding="utf-8") if path.is_file() else None

    article = read("article.md")
    title = read("title.txt")
    if title:
        title = title.strip()
    elif article:
        for line in article.splitlines():
            if line.startswith("# "):
                title = line[2:].strip()
                break
    body = read("body_for_editor.txt")
    if body is None and article is not None:
        lines = article.splitlines()
        if lines and lines[0].startswith("# "):
            lines = lines[1:]
        body = "\n".join(lines)
    share = read("share_post.txt")
    reply = read("reply_1.txt")
    if not title:
        raise ValueError("no title: need title.txt or a '# ' heading in article.md")
    if not body or not body.strip():
        raise ValueError("no body: need body_for_editor.txt or article.md")
    body = strip_image_markers(body)
    return {
        "dir": str(pkg),
        "title": title,
        "body": body,
        "share": share.strip("\n") if share else "",
        "reply": reply.strip() if reply else "",
    }


def validate_package(pkg, want_share=True, want_reply=True):
    errors = []
    title, body, share, reply = pkg["title"], pkg["body"], pkg["share"], pkg["reply"]
    if len(title) > 100:
        errors.append(f"title is {len(title)} chars, X Articles limit is 100")
    if "[IMAGE_" in body:
        errors.append("body still contains [IMAGE_...] markers after stripping")
    if not body.strip():
        errors.append("body is empty")
    share_lines = [ln for ln in share.splitlines() if ln.strip()] if share else []
    if want_share:
        if len(share_lines) != 3:
            errors.append(f"share post must be exactly 3 lines, got {len(share_lines)}")
        links = URL_RE.findall(share)
        if links:
            errors.append(f"share post must contain zero external links, got {links}")
    reply_links = URL_RE.findall(reply) if reply else []
    if want_reply and len(reply_links) != 1:
        errors.append(f"reply must contain exactly 1 link, got {len(reply_links)}")
    info = {
        "title": title,
        "title_chars": len(title),
        "body_chars": len(body),
        "body_words": word_count(body),
        "body_sections": len(re.findall(r"^## ", body, re.M)),
        "image_markers": body.count("[IMAGE_"),
        "share_lines": len(share_lines),
        "share_links": len(URL_RE.findall(share)) if share else 0,
        "reply_links": len(reply_links),
        "hashes": {
            "title": sha256_text(title),
            "body": sha256_text(body),
            "share": sha256_text(share),
            "reply": sha256_text(reply),
        },
    }
    return errors, info


def find_already_published(pkg, ledger_path=None):
    """Return {'article_url': ...} if this package was already published."""
    report = Path(pkg["dir"]) / "publish_report.txt"
    if report.is_file():
        text = report.read_text(encoding="utf-8", errors="replace")
        match = ARTICLE_URL_RE.search(text)
        # A BLOCKED report has no article URL; a published one does.
        if match and "PUBLISHED" in text:
            return {"article_url": match.group(0), "source": "publish_report.txt"}
    if ledger_path:
        ledger = Path(ledger_path).expanduser()
        if ledger.is_file():
            with ledger.open(newline="", encoding="utf-8") as fh:
                for row in csv.DictReader(fh):
                    if (row.get("status") or "").upper() != "PUBLISHED":
                        continue
                    if row.get("title") == pkg["title"] or (
                        row.get("path") and Path(pkg["dir"]).name in row["path"]
                    ):
                        return {
                            "article_url": row.get("published_url") or None,
                            "source": "ledger",
                        }
    return None


def update_ledger(ledger_path, pkg, result):
    ledger = Path(ledger_path).expanduser()
    fields = [
        "date", "slug", "title", "source_url", "draft_id", "status", "gate",
        "verify_flags", "published_url", "share_tweet_url", "reply_url", "path",
    ]
    rows = []
    if ledger.is_file():
        with ledger.open(newline="", encoding="utf-8") as fh:
            reader = csv.DictReader(fh)
            if reader.fieldnames:
                fields = reader.fieldnames
            rows = list(reader)
    slug = Path(pkg["dir"]).name
    row = next((r for r in rows if r.get("title") == pkg["title"]), None)
    if row is None:
        row = {f: "" for f in fields}
        rows.append(row)
    row.update({
        "slug": slug,
        "title": pkg["title"],
        "draft_id": result.get("draft_id") or "",
        "status": "PUBLISHED",
        "published_url": result.get("article_url") or "",
        "share_tweet_url": result.get("share_url") or "",
        "reply_url": result.get("reply_url") or "",
        "path": pkg["dir"],
    })
    if not row.get("date"):
        row["date"] = time.strftime("%Y-%m-%d")
    ledger.parent.mkdir(parents=True, exist_ok=True)
    with ledger.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


# --------------------------------------------------------------------------
# Transport: base64 payload over exec API argv (or user-supplied ssh)
# --------------------------------------------------------------------------

BOOTSTRAP = (
    "import base64,gzip,hashlib,json,os,subprocess,sys;"
    "run_dir,script_b64,payload_b64=sys.argv[1],sys.argv[2],sys.argv[3];"
    "os.makedirs(run_dir,exist_ok=True);"
    # Gzip before base64: the plain script crossed the exec API request"
    # size limit on 2026-12-13 (HTTP 400) once it grew past ~50KB.
    "script=gzip.decompress(base64.b64decode(script_b64));"
    "payload=gzip.decompress(base64.b64decode(payload_b64));"
    "sp=os.path.join(run_dir,'publish_x_article.py');"
    "pp=os.path.join(run_dir,'payload.json');"
    "open(sp,'wb').write(script);open(pp,'wb').write(payload);"
    "meta={'script_sha256':hashlib.sha256(script).hexdigest(),"
    "'payload_sha256':hashlib.sha256(payload).hexdigest(),"
    "'script_bytes':len(script),'payload_bytes':len(payload)};"
    "open(os.path.join(run_dir,'transport.json'),'w').write(json.dumps(meta));"
    "log=open(os.path.join(run_dir,'runner.log'),'ab');"
    "proc=subprocess.Popen([sys.executable,sp,'--on-box','--payload-file',pp,"
    "'--result-file',os.path.join(run_dir,'result.json')],"
    "stdout=log,stderr=subprocess.STDOUT,start_new_session=True);"
    "print(json.dumps({'started':True,'pid':proc.pid,'run_dir':run_dir,**meta}))"
)

POLL = (
    "import json,os,sys;"
    "run_dir=sys.argv[1];"
    "rp=os.path.join(run_dir,'result.json');"
    "print(open(rp).read() if os.path.exists(rp) else json.dumps({'status':'running'}))"
)


class Transport:
    """Run argv on the box. Exec API by default; --ssh is user-supplied."""

    def __init__(self, machine, helper, ssh_cmd=None):
        self.machine = machine
        self.helper = str(Path(helper).expanduser())
        self.ssh_cmd = ssh_cmd

    def run_argv(self, argv, timeout=90):
        if self.ssh_cmd:
            cmd = shlex.split(self.ssh_cmd) + argv
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
            if proc.returncode != 0:
                raise RuntimeError(
                    f"ssh transport failed rc={proc.returncode}: {proc.stderr[-500:]}"
                )
            return proc.stdout
        cmd = [sys.executable, self.helper, "exec", self.machine, "--"] + argv
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        if proc.returncode != 0:
            raise RuntimeError(
                f"instabox exec failed rc={proc.returncode}: "
                f"{(proc.stdout + proc.stderr)[-800:]}"
            )
        result = json.loads(proc.stdout)
        if result.get("exitCode") not in (0, None):
            raise RuntimeError(
                f"box command failed exitCode={result.get('exitCode')}: "
                f"{(result.get('stderr') or '')[-500:]}"
            )
        return result.get("stdout") or ""


def ship_and_run(transport, payload, timeout_secs):
    run_id = uuid.uuid4().hex[:12]
    run_dir = f"/tmp/xarticle-{run_id}"
    script_bytes = Path(__file__).resolve().read_bytes()
    payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    payload["transport"] = {
        "script_sha256": hashlib.sha256(script_bytes).hexdigest(),
        "payload_sha256": hashlib.sha256(payload_bytes).hexdigest(),
    }
    # Re-encode after adding transport info; the box verifies file hashes
    # against transport.json, and package hashes inside the payload.
    payload_bytes = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    out = transport.run_argv([
        "python3", "-c", BOOTSTRAP, run_dir,
        base64.b64encode(gzip.compress(script_bytes)).decode(),
        base64.b64encode(gzip.compress(payload_bytes)).decode(),
    ])
    started = json.loads(out.strip().splitlines()[-1])
    if started.get("script_sha256") != payload["transport"]["script_sha256"]:
        raise RuntimeError("script hash mismatch after transport to box")
    deadline = time.time() + timeout_secs
    while time.time() < deadline:
        time.sleep(4)
        out = transport.run_argv(["python3", "-c", POLL, run_dir])
        result = json.loads(out)
        if result.get("status") != "running":
            result.setdefault("run_dir", run_dir)
            result["transport_verified"] = {
                "script_bytes": started.get("script_bytes"),
                "payload_bytes": started.get("payload_bytes"),
                "script_sha256": started.get("script_sha256"),
            }
            return result
    raise RuntimeError(
        f"on-box runner did not finish within {timeout_secs}s; "
        f"inspect {run_dir}/runner.log on the box before retrying any write"
    )


# --------------------------------------------------------------------------
# Power cycle: turn the machine on before use, suspend it after use
# --------------------------------------------------------------------------

def helper_call(helper, *argv, timeout=90):
    cmd = [sys.executable, str(Path(helper).expanduser())] + list(argv)
    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
    if proc.returncode != 0:
        raise RuntimeError(
            f"instabox helper {' '.join(argv[:2])} failed rc={proc.returncode}: "
            f"{(proc.stdout + proc.stderr)[-800:]}"
        )
    try:
        return json.loads(proc.stdout)
    except json.JSONDecodeError:
        return {"raw": proc.stdout.strip()}


def machine_state(helper, machine):
    data = helper_call(helper, "get", machine)
    record = data.get("machine", data) if isinstance(data, dict) else {}
    return record.get("state"), record


def wait_machine_state(helper, machine, want, timeout_secs, power):
    deadline = time.time() + timeout_secs
    state = None
    while True:
        state, _ = machine_state(helper, machine)
        if state and (not power["transitions"] or power["transitions"][-1] != state):
            power["transitions"].append(state)
        if state == want:
            return state
        if time.time() >= deadline:
            raise RuntimeError(
                f"machine {machine} did not reach state {want!r} within "
                f"{timeout_secs}s (last state {state!r}, "
                f"transitions {power['transitions']})"
            )
        time.sleep(5)


def power_on(args, power):
    state, record = machine_state(args.instabox_helper, args.machine)
    power["initial_state"] = state
    power["machine_id"] = record.get("id")
    if state:
        power["transitions"].append(state)
    if state == "running":
        power["power_on_action"] = "none_already_running"
    elif state == "suspended":
        power["power_on_action"] = "resume"
        helper_call(args.instabox_helper, "resume", args.machine)
    elif state == "stopped":
        power["power_on_action"] = "start"
        helper_call(args.instabox_helper, "start", args.machine)
    else:
        # Unknown/transitional state: wait first, it may settle to running.
        power["power_on_action"] = f"wait_from_{state}"
    wait_machine_state(
        args.instabox_helper, args.machine, "running", args.power_timeout, power
    )
    power["running_before_work"] = True


def power_off(args, power):
    """Suspend after use. Never raises; records outcome in power dict."""
    try:
        state, _ = machine_state(args.instabox_helper, args.machine)
        if state and (not power["transitions"] or power["transitions"][-1] != state):
            power["transitions"].append(state)
        if state != "suspended":
            helper_call(args.instabox_helper, "suspend", args.machine)
            wait_machine_state(
                args.instabox_helper, args.machine, "suspended",
                args.power_timeout, power,
            )
        power["suspended"] = True
        power["final_state"] = "suspended"
    except Exception as exc:  # report, do not mask the main result
        power["suspended"] = False
        power["suspend_error"] = f"{type(exc).__name__}: {exc}"
        try:
            power["final_state"], _ = machine_state(args.instabox_helper, args.machine)
        except Exception:
            power["final_state"] = None


def local_main(args):
    mode = "publish" if args.publish else "check" if args.check else "dry-run"
    result = {"status": mode, "mode": mode, "incidents": []}
    pkg = None
    if args.package_dir:
        pkg = load_package(args.package_dir)
        errors, info = validate_package(
            pkg, want_share=not args.no_share, want_reply=not args.no_reply
        )
        result["validation"] = info
        result["already_published"] = find_already_published(pkg, args.ledger)
        if errors:
            result.update(status="validation_failed", errors=errors)
            print(json.dumps(result, ensure_ascii=False, indent=2))
            return 2
        result["validation"]["result"] = "PASS"
    elif mode != "check":
        result.update(status="error", errors=["--package-dir is required for this mode"])
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 2

    if mode == "dry-run":
        result["status"] = "dry_run_ok"
        if args.power_cycle:
            result["power_cycle"] = {
                "enabled": True, "machine": args.machine,
                "touched": False, "note": "dry-run never touches box power",
            }
        if result.get("already_published"):
            result["incidents"].append(
                "package already published; --publish would refuse without --force"
            )
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 0

    if mode == "publish" and result.get("already_published") and not args.force:
        result["status"] = "refused_already_published"
        print(json.dumps(result, ensure_ascii=False, indent=2))
        return 3

    payload = {
        "mode": mode,
        "session": args.session,
        "handle": args.handle,
        "package": pkg,
        "want_share": not args.no_share,
        "want_reply": not args.no_reply,
    }
    power = None
    if args.power_cycle:
        power = {
            "enabled": True,
            "machine": args.machine,
            "initial_state": None,
            "power_on_action": None,
            "running_before_work": False,
            "transitions": [],
            "suspended": None,
            "final_state": None,
        }
        result["power_cycle"] = power
    try:
        if power is not None:
            power_on(args, power)
        transport = Transport(args.machine, args.instabox_helper, args.ssh)
        box_result = ship_and_run(transport, payload, args.timeout)
        result.update(box_result)
        result["mode"] = mode
        if power is not None:
            result["power_cycle"] = power
        if mode == "publish" and result.get("article_url") and args.ledger:
            update_ledger(args.ledger, pkg, result)
            result["ledger_updated"] = args.ledger
    except Exception as exc:
        # Outcome may be unknown (e.g. runner timeout): record exact state,
        # never retry a write here. Power-off still runs in finally, after
        # this state is captured in the result.
        result["status"] = "error"
        result["mode"] = mode
        result.setdefault("errors", []).append(f"{type(exc).__name__}: {exc}")
        result["incidents"].append(
            "box work failed or outcome unknown; inspect X Drafts/Published/"
            "profile and the on-box runner log before any retry"
        )
        if power is not None:
            result["power_cycle"] = power
    finally:
        if power is not None:
            # Only after the result above is retrieved/recorded, never while
            # a publish is still in flight.
            power_off(args, power)
            result["power_cycle"] = power
            if power.get("suspended"):
                result["box_left_running"] = False
    print(json.dumps(result, ensure_ascii=False, indent=2))
    ok_statuses = {"check_ok", "published", "published_no_share"}
    ok = result.get("status") in ok_statuses
    if power is not None and not power.get("suspended"):
        ok = False
    return 0 if ok else 1


# --------------------------------------------------------------------------
# On-box runner: drive opencli with argv lists only
# --------------------------------------------------------------------------

class BoxError(RuntimeError):
    pass


class OpenCLI:
    def __init__(self, session):
        self.session = session
        self.binary = self._find_binary()
        self.incidents = []

    @staticmethod
    def _find_binary():
        import shutil

        for candidate in ("opencli", "/opt/npm/bin/opencli",
                          os.path.expanduser("~/.npm-global/bin/opencli"),
                          "/usr/local/bin/opencli"):
            found = shutil.which(candidate) if "/" not in candidate else (
                candidate if os.path.isfile(candidate) and os.access(candidate, os.X_OK)
                else None
            )
            if found:
                return found
        raise BoxError("opencli binary not found on box")

    def run(self, argv, timeout=120, session=True):
        cmd = [self.binary] + argv
        if session:
            cmd += ["--session", self.session]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout)
        except subprocess.TimeoutExpired:
            raise BoxError(f"opencli timed out (tab wedge?): {' '.join(argv[:3])}")
        text = (proc.stdout or "").strip()
        # Output is one JSON envelope; tolerate footer noise around it.
        start = text.find("{")
        if start < 0:
            raise BoxError(f"opencli gave no JSON for {argv[:3]}: {text[-300:]}")
        try:
            envelope, _ = json.JSONDecoder().raw_decode(text[start:])
        except json.JSONDecodeError as exc:
            raise BoxError(f"opencli JSON parse failed for {argv[:3]}: {exc}")
        if not envelope.get("ok"):
            error = envelope.get("error") or {}
            raise BoxError(
                f"opencli {argv[:3]} failed: {error.get('code')} "
                f"{error.get('message')} outcome={error.get('outcome')}"
            )
        return envelope.get("data")

    def doctor(self):
        data = self.run(["doctor"], session=False)
        if not data.get("extensionConnected"):
            raise BoxError(f"opencli extension not connected: {data}")
        return {
            "cli_version": data.get("cliVersion"),
            "extension_connected": True,
            "extension_version": data.get("extensionVersion"),
            "profiles": [p.get("contextId") for p in data.get("profiles") or []],
        }

    def open(self, url):
        return self.run(["browser", "open", url])

    def state(self):
        data = self.run(["browser", "state"])
        return data.get("url") or "", data.get("snapshot") or ""

    def find(self, **locator):
        argv = ["browser", "find"]
        for key, value in locator.items():
            argv += [f"--{key}", str(value)]
        data = self.run(argv)
        return data.get("entries") or []

    def click_ref(self, ref):
        return self.run(["browser", "click", str(ref)])

    def click_locator(self, **locator):
        # opencli browser click has no --css option (verified 2026-12-14:
        # commander.unknownOption), while find --css works and returns a
        # ref. Resolve a CSS locator through find, then click the ref.
        if "css" in locator:
            entries = visible_entries(self.find(**locator))
            if len(entries) != 1:
                raise BoxError(
                    f"css locator {locator['css']!r} matched "
                    f"{len(entries)} visible entries, expected 1"
                )
            return self.click_ref(entries[0]["ref"])
        argv = ["browser", "click"]
        for key, value in locator.items():
            argv += [f"--{key}", str(value)]
        return self.run(argv)

    def type_ref(self, ref, text):
        return self.run(["browser", "type", str(ref), text], timeout=180)

    def keys(self, key):
        return self.run(["browser", "keys", key])

    def get_text(self, ref):
        data = self.run(["browser", "get", "text", str(ref)])
        return (data or {}).get("value") or ""

    def get_value(self, ref):
        data = self.run(["browser", "get", "value", str(ref)])
        return (data or {}).get("value") or ""

    def get_url(self):
        data = self.run(["browser", "get", "url"])
        if isinstance(data, dict):
            return data.get("url") or data.get("value") or ""
        return str(data or "")

    def close(self):
        try:
            self.run(["browser", "close"], timeout=30)
        except Exception:
            pass


def visible_entries(entries):
    visible = [e for e in entries if e.get("visible")]
    return visible or entries


def check_login(cli, handle):
    cli.open("https://x.com/compose/articles")
    url, snapshot = "", ""
    # Poll: after a box resume the Articles page can render before the
    # account sidebar (which carries the handle) appears. A single
    # 3-second state read false-failed check on 2026-12-16.
    for _ in range(15):
        time.sleep(2)
        url, snapshot = cli.state()
        if "/i/jf/onboarding" in url or "mode=login" in url or "/login" in url:
            raise BoxError(f"X is not logged in on this box (landed on {url})")
        if not handle or handle in snapshot:
            break
    if handle and handle not in snapshot:
        excerpt = " ".join((snapshot or "").split())[:300]
        raise BoxError(
            f"expected handle @{handle} not found in Articles page state "
            f"after 30s poll; wrong account or not logged in; url={url}; "
            f"snapshot_excerpt={excerpt!r}"
        )
    return {"articles_url": url, "handle_verified": handle,
            "drafts_list": "Your drafts live here" in snapshot or "Drafts" in snapshot}


WORD_COUNT_LABEL_RE = re.compile(r"([\d][\d,]*)\s+words?\b", re.I)


def editor_word_counts(snapshot):
    """All '<n> words' labels in a page snapshot, as ints."""
    counts = []
    for raw in WORD_COUNT_LABEL_RE.findall(snapshot or ""):
        try:
            counts.append(int(raw.replace(",", "")))
        except ValueError:
            pass
    return counts


def word_count_matches(snapshot, expected_words):
    tolerance = max(5, round(expected_words * 0.02))
    return any(
        abs(count - expected_words) <= tolerance
        for count in editor_word_counts(snapshot)
    )


def body_preview_snippet(body):
    """A distinctive plain-text snippet a Drafts-list preview would show."""
    for line in body.splitlines():
        text = line.strip().lstrip("#").strip()
        if len(text) >= 25:
            return text[:40]
    return body.strip()[:40]


def autosave_proof(snapshot, pkg, body_ok, in_drafts_list=False):
    """Which autosave proof a snapshot carries, or None.

    The literal 'Last saved' label is not always rendered in the current
    UI: on 2026-12-13 it never appeared while the draft had in fact
    persisted across suspend/resume (1,246 words, correct title in the
    Drafts list). Accept, in order: the Last saved label, an editor
    word-count label matching the expected body, or (only when looking
    at the Drafts list) the draft persisting there with its title and a
    body preview. body_ok must already be true: a matching label never
    rescues a body that does not match the source.
    """
    if not body_ok:
        return None
    snapshot = snapshot or ""
    if "Last saved" in snapshot:
        return "last_saved_label"
    if word_count_matches(snapshot, word_count(pkg["body"])):
        return "editor_word_count"
    if in_drafts_list and pkg["title"] in snapshot and (
        body_preview_snippet(pkg["body"]) in snapshot
        or word_count_matches(snapshot, word_count(pkg["body"]))
    ):
        return "drafts_list_persisted"
    return None


def publish_dialog_present(snapshot):
    snapshot = snapshot or ""
    return "Publish Article" in snapshot or "Everyone can reply" in snapshot


def publish_live_evidence(url, snapshot, handle):
    """Article URL if the page proves the article is live, else None.

    Snapshot links are usually relative (/handle/article/<id>), so the
    regexes accept relative paths; only the expected handle counts.
    A status link inside a snapshot only counts next to the live
    banner, so unrelated status links never prove publication.
    """
    snapshot = snapshot or ""
    for text in (url or "", snapshot):
        for match in ARTICLE_URL_RE.finditer(text):
            if match.group(1) == handle:
                return f"https://x.com/{handle}/article/{match.group(2)}"
    status_match = STATUS_URL_RE.search(url or "")
    if status_match and status_match.group(1) == handle:
        return f"https://x.com/{handle}/article/{status_match.group(2)}"
    if "Your Article is live" in snapshot:
        for match in STATUS_URL_RE.finditer(snapshot):
            if match.group(1) == handle:
                return f"https://x.com/{handle}/article/{match.group(2)}"
    return None


def _normalize_text(text):
    return re.sub(r"[^a-z0-9]+", " ", (text or "").lower()).strip()


def _normalized_positions(snapshot, needle):
    """Original-snapshot offsets where needle occurs, punctuation-blind."""
    chars, index = [], []
    for i, ch in enumerate(snapshot or ""):
        if ch.isalnum():
            chars.append(ch.lower())
            index.append(i)
        elif chars and chars[-1] != " ":
            chars.append(" ")
            index.append(i)
    norm = "".join(chars)
    target = _normalize_text(needle)
    positions, start = [], 0
    while target:
        pos = norm.find(target, start)
        if pos < 0:
            break
        positions.append(index[pos])
        start = pos + len(target)
    return positions


def article_link_candidates(snapshot, handle):
    """Distinct article/status links for handle in a snapshot."""
    candidates, seen = [], set()
    for regex, kind in ((ARTICLE_URL_RE, "article"),
                        (STATUS_URL_RE, "status")):
        for match in regex.finditer(snapshot or ""):
            if match.group(1) != handle or match.group(2) in seen:
                continue
            seen.add(match.group(2))
            candidates.append({
                "id": match.group(2),
                "pos": match.start(),
                "kind": kind,
                "url": f"https://x.com/{handle}/article/{match.group(2)}",
            })
    return sorted(candidates, key=lambda c: c["pos"])


def extract_published_article(snapshot, handle, title, draft_id="",
                              exclude_ids=()):
    """(article_url, proof) from a Published-tab snapshot, or (None, proof).

    The published entry links to /handle/article/<article_id>, and the
    article id differs from the draft id (2026-12-15: draft
    2132642414900686848, article 2132642690508398980), so matching on
    edit/<draft_id> can never recover it. Anchor on the title instead
    (exact, then punctuation/case-normalized) and take the closest
    article/status link for the handle; a status id is the article id.
    """
    snapshot = snapshot or ""
    candidates = [c for c in article_link_candidates(snapshot, handle)
                  if c["id"] not in set(exclude_ids)]
    anchors, proof = [], None
    exact = [m.start() for m in re.finditer(re.escape(title), snapshot)] \
        if title else []
    if exact:
        anchors, proof = exact, "title_exact"
    elif title:
        normalized = _normalized_positions(snapshot, title)
        if normalized:
            anchors, proof = normalized, "title_normalized"
    if draft_id and draft_id in snapshot:
        anchors.append(snapshot.index(draft_id))
        proof = f"{proof}+draft_id" if proof else "draft_id"
    if not candidates:
        return None, f"{proof}_only" if proof else "no_match"
    if anchors:
        best = min(candidates,
                   key=lambda c: min(abs(c["pos"] - a) for a in anchors))
        distance = min(abs(best["pos"] - a) for a in anchors)
        if distance <= 3000 or len(candidates) == 1:
            return best["url"], f"{proof}+{best['kind']}_link"
        return None, f"{proof}_link_too_far"
    return None, "links_without_title"


def choose_dialog_click(css_matches, dialog_present):
    """First dialog-click method to try, or None if no dialog is open.

    The CSS submit selector is preferred: on 2026-12-13 two dialog
    Publish clicks by ref failed stale_ref (refs renumber), while
    button[type="submit"] matched exactly one element and worked. Only
    use it when it matches exactly one element inside a confirmed
    Publish Article dialog; otherwise fall back to a fresh find.
    """
    if not dialog_present:
        return None
    if css_matches == 1:
        return "css_submit_selector"
    return "fresh_find_publish_ref"


def wait_for_autosave(cli, pkg, result, timeout_secs=35):
    """Poll for autosave proof; return the proof name or raise BoxError."""
    started = time.time()
    body_info = result["verification"]["body"]
    proof = None
    while True:
        _, snapshot = cli.state()
        body_info["editor_word_count_labels"] = editor_word_counts(snapshot)
        proof = autosave_proof(snapshot, pkg, body_ok=True)
        if proof or time.time() - started >= timeout_secs:
            break
        time.sleep(5)
    if not proof:
        # Last resort: the draft persisting in the Drafts list is proof
        # autosave worked even with no label in the editor. Navigating
        # there and back also reloads the editor from the saved draft.
        cli.open("https://x.com/compose/articles")
        time.sleep(3)
        _, snapshot = cli.state()
        proof = autosave_proof(snapshot, pkg, body_ok=True, in_drafts_list=True)
        cli.open(
            f"https://x.com/compose/articles/edit/{result['draft_id']}"
        )
        time.sleep(3)
        if proof:
            fresh = visible_entries(cli.find(role="textbox", name="Article body"))
            editor_text = cli.get_text(fresh[0]["ref"]) if fresh else ""
            if len(editor_text) < 0.97 * len(pkg["body"].rstrip()) or (
                "[IMAGE_" in editor_text
            ):
                raise BoxError(
                    "draft persisted in Drafts list but reloaded editor "
                    f"body does not match ({len(editor_text)} chars); "
                    "not publishing"
                )
            body_info["reloaded_editor_chars"] = len(editor_text)
    body_info["autosave_proof"] = proof
    body_info["autosave_wait_secs"] = round(time.time() - started, 1)
    body_info["last_saved_seen"] = proof == "last_saved_label"
    if not proof:
        raise BoxError(
            "no autosave proof (no 'Last saved' label, no matching editor "
            "word count, draft not persisted in Drafts list); not publishing"
        )
    return proof


def wait_publish_outcome(cli, handle, timeout_secs=45):
    """Poll after a dialog click. Returns (article_url, url, snapshot).

    article_url is set only on live evidence. Callers must not click
    again while this is still undecided or once it is set.
    """
    deadline = time.time() + timeout_secs
    url, snapshot = "", ""
    while True:
        try:
            url = cli.get_url()
        except BoxError:
            url = ""
        try:
            _, snapshot = cli.state()
        except BoxError:
            snapshot = ""
        article_url = publish_live_evidence(url, snapshot, handle)
        if article_url or "Your Article is live" in snapshot:
            return article_url, url, snapshot
        if time.time() >= deadline:
            return None, url, snapshot
        time.sleep(3)


def recover_published_article(cli, pkg, handle, result, timeout_secs=90):
    """Poll for the just-published article; return its URL or None.

    The dialog click can publish while the editor page never shows live
    evidence (2026-12-14 and 2026-12-15). Reload the editor once, then
    poll the Published tab for up to timeout_secs, matching by title
    (article id != draft id). A recovered URL is verified by opening
    it and checking title + handle before it is trusted, so the caller
    can continue with share post and Reply 1 in the same run. Never
    clicks Publish.
    """
    started = time.time()
    draft_id = result.get("draft_id") or ""
    attempts, excluded = [], set()

    def verified(article_url):
        cli.open(article_url)
        time.sleep(3)
        _, snapshot = cli.state()
        return pkg["title"][:40] in snapshot and handle in snapshot

    def finish(article_url, proof):
        result["verification"]["publish_recovery"] = {
            "attempts": attempts,
            "proof": proof,
            "article_url": article_url,
            "waited_secs": round(time.time() - started, 1),
        }
        if article_url:
            result["incidents"].append(
                "no live evidence on editor page; article recovered "
                f"via {proof}, not clicking Publish again"
            )
        return article_url

    # One editor reload: the live banner / article link may only render
    # on a fresh load. Dialog is already gone on this path.
    if draft_id:
        try:
            cli.open(f"https://x.com/compose/articles/edit/{draft_id}")
            time.sleep(3)
            url, snapshot = cli.state()
            article_url = publish_live_evidence(url, snapshot, handle)
            if not article_url and "Your Article is live" in snapshot:
                article_url, _ = extract_published_article(
                    snapshot, handle, pkg["title"], draft_id)
            attempts.append({
                "where": "editor_reload",
                "elapsed_secs": round(time.time() - started, 1),
                "article_url": article_url,
            })
            if article_url and verified(article_url):
                return finish(article_url, "editor_reload")
            if article_url:
                excluded.add(article_url.rsplit("/", 1)[-1])
        except BoxError as exc:
            attempts.append({"where": "editor_reload", "error": str(exc)})

    attempt = 0
    while time.time() - started < timeout_secs:
        attempt += 1
        try:
            cli.open("https://x.com/compose/articles?tab=published")
            time.sleep(4)
            url, snapshot = cli.state()
            if pkg["title"] not in snapshot:
                # ?tab=published may not switch tabs; click Published.
                for role in ("tab", "button"):
                    entries = visible_entries(
                        cli.find(role=role, name="Published"))
                    if entries:
                        cli.click_ref(entries[0]["ref"])
                        time.sleep(3)
                        url, snapshot = cli.state()
                        break
            article_url, proof = extract_published_article(
                snapshot, handle, pkg["title"], draft_id,
                exclude_ids=excluded)
            attempts.append({
                "where": "published_tab",
                "attempt": attempt,
                "elapsed_secs": round(time.time() - started, 1),
                "proof": proof,
                "candidates": len(article_link_candidates(snapshot, handle)),
                "article_url": article_url,
            })
            if article_url:
                if verified(article_url):
                    return finish(article_url, f"published_tab:{proof}")
                excluded.add(article_url.rsplit("/", 1)[-1])
                attempts[-1]["verify"] = "title/handle mismatch, excluded"
        except BoxError as exc:
            attempts.append({
                "where": "published_tab", "attempt": attempt,
                "elapsed_secs": round(time.time() - started, 1),
                "error": str(exc),
            })
        if time.time() - started + 8 < timeout_secs:
            time.sleep(8)
    return finish(None, "not_found_after_poll")


def click_publish_dialog(cli, pkg, handle, result):
    """Click the confirmation dialog's Publish exactly as needed.

    CSS submit selector first (verified matches_n 1 inside the dialog),
    fresh-find ref as fallback. A second click happens only if the
    dialog is still provably open and there is no live evidence.
    Returns (article_url, url, snapshot).
    """
    methods_tried = []
    for _attempt in range(2):
        url, snapshot = cli.state()
        article_url = publish_live_evidence(url, snapshot, handle)
        if article_url or "Your Article is live" in snapshot:
            result["verification"]["publish_dialog"] = {
                "methods_tried": methods_tried,
                "method_used": methods_tried[-1] if methods_tried else None,
            }
            return article_url, url, snapshot
        if not publish_dialog_present(snapshot):
            break
        css_matches = None
        if "css_submit_selector" not in methods_tried:
            try:
                entries = cli.find(css='button[type="submit"]')
                css_matches = len(visible_entries(entries))
            except BoxError:
                css_matches = None
        method = choose_dialog_click(css_matches, True)
        if method in methods_tried:
            method = "fresh_find_publish_ref"
        if method in methods_tried:
            break
        methods_tried.append(method)
        try:
            if method == "css_submit_selector":
                cli.click_locator(css='button[type="submit"]')
            else:
                # Re-find immediately before the click; never reuse a ref.
                dialog = visible_entries(cli.find(role="button", name="Publish"))
                if not dialog:
                    raise BoxError(
                        "publish confirmation dialog has no Publish button"
                    )
                labelled = [e for e in dialog
                            if (e.get("attrs") or {}).get("aria-label") == "Publish"]
                cli.click_ref((labelled or dialog)[-1]["ref"])
        except BoxError as exc:
            # The click may still have submitted (navigation, stale ref
            # after submit). Inspect outcome before any further click.
            result["incidents"].append(
                f"dialog click via {method} raised: {exc}; "
                "inspecting outcome before any retry"
            )
        article_url, url, snapshot = wait_publish_outcome(cli, handle)
        if article_url or "Your Article is live" in snapshot:
            result["verification"]["publish_dialog"] = {
                "methods_tried": methods_tried,
                "method_used": method,
            }
            return article_url, url, snapshot
        if not publish_dialog_present(snapshot):
            # Dialog gone but no live evidence: unknown, do not click again.
            break
        # Dialog still open and nothing live: one more method may run.
    # Dialog gone, no live evidence on the editor page: the article may
    # still have published (2026-12-14 and 2026-12-15: editor URL never
    # changed, Published tab listed it minutes later). Poll recovery
    # before reporting unknown; never click Publish again. If the
    # dialog is still provably open, nothing was submitted: report
    # unknown without navigating away from it.
    try:
        url, snapshot = cli.state()
    except BoxError:
        url, snapshot = "", ""
    article_url = publish_live_evidence(url, snapshot, handle)
    recovered_via = None
    if not article_url and not publish_dialog_present(snapshot):
        article_url = recover_published_article(cli, pkg, handle, result)
        if article_url:
            recovered_via = result["verification"]["publish_recovery"]["proof"]
            url, snapshot = cli.state()
    result["verification"]["publish_dialog"] = {
        "methods_tried": methods_tried,
        "method_used": methods_tried[-1] if methods_tried else None,
        "recovered_via": recovered_via,
    }
    return article_url, url, snapshot


def publish_article(cli, pkg, handle, result):
    check_login(cli, handle)
    cli.click_locator(role="button", name="Write")
    time.sleep(3)
    url = cli.get_url()
    match = EDIT_URL_RE.search(url)
    if not match:
        _, snapshot = cli.state()
        match = EDIT_URL_RE.search(snapshot)
    if not match:
        raise BoxError(f"Write did not open an editor, current url: {url}")
    result["draft_id"] = match.group(1)

    title_entries = visible_entries(cli.find(role="textbox", name="Article Title"))
    if not title_entries:
        raise BoxError("title field (aria-label 'Article Title') not found")
    cli.type_ref(title_entries[0]["ref"], pkg["title"])
    time.sleep(1)
    fresh = visible_entries(cli.find(role="textbox", name="Article Title"))
    title_value = cli.get_value(fresh[0]["ref"]) if fresh else ""
    if title_value.strip() != pkg["title"]:
        raise BoxError(f"title verify failed: editor has {title_value!r}")

    body_entries = visible_entries(cli.find(role="textbox", name="Article body"))
    if not body_entries:
        raise BoxError("body editor (aria-label 'Article body') not found")
    # ONE type call into the empty editor. Chunked typing corrupts the
    # document and fill mangles it; both are proven failures.
    cli.type_ref(body_entries[0]["ref"], pkg["body"])
    time.sleep(4)
    fresh = visible_entries(cli.find(role="textbox", name="Article body"))
    editor_text = cli.get_text(fresh[0]["ref"]) if fresh else ""
    _, snapshot = cli.state()
    headings = re.findall(r"^## .+$", pkg["body"], re.M)
    missing = [h for h in headings if h.replace("## ", "") not in editor_text]
    result["verification"]["body"] = {
        "source_chars": len(pkg["body"]),
        "editor_chars": len(editor_text),
        "source_words": word_count(pkg["body"]),
        "editor_words": word_count(editor_text),
        "sections_expected": len(headings),
        "sections_missing": missing,
        "image_markers_in_editor": editor_text.count("[IMAGE_"),
        "last_saved_seen": "Last saved" in snapshot,
    }
    if "[IMAGE_" in editor_text or missing:
        raise BoxError(f"body verify failed: missing={missing} markers present")
    if len(editor_text) < 0.97 * len(pkg["body"].rstrip()):
        raise BoxError(
            f"body verify failed: editor {len(editor_text)} chars vs "
            f"source {len(pkg['body'])} chars"
        )
    # Body text already verified above. Autosave proof may be the
    # 'Last saved' label, a matching editor word count, or the draft
    # persisting in the Drafts list; the label alone is not required.
    wait_for_autosave(cli, pkg, result)

    publish_entries = visible_entries(cli.find(role="button", name="Publish"))
    if not publish_entries:
        raise BoxError("Publish button not found")
    try:
        cli.click_ref(publish_entries[0]["ref"])
    except BoxError as exc:
        # A stale ref must not become a blind second click: only re-find
        # and retry if no dialog and no live evidence appeared.
        time.sleep(2)
        url, snapshot = cli.state()
        if publish_dialog_present(snapshot) or publish_live_evidence(
            url, snapshot, handle
        ):
            result["incidents"].append(
                f"header Publish click raised ({exc}) but dialog/live "
                "state followed; not clicking again"
            )
        else:
            result["incidents"].append(
                f"header Publish click raised ({exc}); re-finding once"
            )
            publish_entries = visible_entries(
                cli.find(role="button", name="Publish")
            )
            if not publish_entries:
                raise BoxError("Publish button not found on re-find")
            cli.click_ref(publish_entries[0]["ref"])
    time.sleep(3)
    url, snapshot = cli.state()
    if publish_dialog_present(snapshot):
        article_url, url, snapshot = click_publish_dialog(
            cli, pkg, handle, result)
    else:
        article_url, url, snapshot = wait_publish_outcome(cli, handle)
        result["verification"]["publish_dialog"] = {
            "methods_tried": [], "method_used": None,
            "note": "no confirmation dialog observed",
        }
        if not article_url and not publish_dialog_present(snapshot):
            article_url = recover_published_article(
                cli, pkg, handle, result)
    if not article_url:
        # 'Your Article is live' without a URL in state: look for the
        # article/status link once, still without clicking anything.
        article_url = publish_live_evidence(url, snapshot, handle)
    if not article_url:
        raise BoxError(
            f"publish outcome unknown, url={url}; inspect the page "
            "before any retry, do not click Publish again blindly"
        )
    result["article_url"] = article_url
    cli.open(article_url)
    time.sleep(3)
    _, snapshot = cli.state()
    result["verification"]["article_live"] = (
        pkg["title"][:40] in snapshot and handle in snapshot
    )
    if not result["verification"]["article_live"]:
        raise BoxError(f"article URL opened but title/handle not verified: {article_url}")
    return article_url


def status_urls(snapshot, handle):
    urls = []
    for user, status_id in STATUS_URL_RE.findall(snapshot):
        if user == handle:
            url = f"https://x.com/{handle}/status/{status_id}"
            if url not in urls:
                urls.append(url)
    return urls


def type_into_composer(cli, aria_name, text):
    """Type into a tweet/reply composer, trying each matching textbox.

    The live composer is not reliably the higher ref, and get text on it
    returns empty, so verify via the state snapshot.
    """
    entries = visible_entries(cli.find(role="textbox", name=aria_name))
    if not entries:
        raise BoxError(f"composer (aria-label {aria_name!r}) not found")
    first_line = text.splitlines()[0][:40]
    for entry in reversed(entries):
        try:
            cli.type_ref(entry["ref"], text)
        except BoxError:
            continue
        time.sleep(1)
        _, snapshot = cli.state()
        if first_line in snapshot:
            return True
    return False


def post_share(cli, pkg, handle, result):
    first_line = pkg["share"].splitlines()[0]
    cli.open(f"https://x.com/{handle}")
    time.sleep(3)
    _, snapshot = cli.state()
    if first_line in snapshot and status_urls(snapshot, handle):
        result["incidents"].append(
            "share post already on profile; not posting a duplicate"
        )
        result["share_url"] = status_urls(snapshot, handle)[0]
        return result["share_url"]
    cli.open("https://x.com/compose/post")
    time.sleep(3)
    if not type_into_composer(cli, "What's happening?", pkg["share"]):
        raise BoxError("share text never stuck in the composer")
    cli.keys("Control+Enter")
    time.sleep(4)
    cli.open(f"https://x.com/{handle}")
    time.sleep(3)
    _, snapshot = cli.state()
    if first_line not in snapshot:
        raise BoxError("share post not found on profile after submit; "
                       "check for a duplicate before retrying")
    urls = status_urls(snapshot, handle)
    if not urls:
        raise BoxError("share post visible but no status URL found on profile")
    share_url = urls[0]
    cli.open(share_url)
    time.sleep(3)
    _, snapshot = cli.state()
    missing = [ln for ln in pkg["share"].splitlines() if ln.strip() and ln not in snapshot]
    result["verification"]["share"] = {"missing_lines": missing}
    if missing:
        raise BoxError(f"share post verify failed, missing lines: {missing}")
    result["share_url"] = share_url
    return share_url


def post_reply(cli, pkg, handle, share_url, article_url, result):
    reply_text = pkg["reply"]
    for attempt, text in enumerate([reply_text, None]):
        if text is None:
            # External link likely flagged harmful (postiz.com precedent):
            # substitute the article URL, same line, and flag it.
            link = URL_RE.search(reply_text).group(0)
            text = reply_text.replace(link, article_url)
            result["substituted_link"] = True
            result["incidents"].append(
                f"reply link {link} did not post; substituted article URL"
            )
            cli.open(share_url)
            time.sleep(3)
        else:
            cli.open(share_url)
            time.sleep(3)
        if not type_into_composer(cli, "Post your reply", text):
            if attempt == 0:
                continue
            raise BoxError("reply text never stuck in the reply composer")
        cli.keys("Control+Enter")
        time.sleep(4)
        cli.open(share_url)
        time.sleep(3)
        _, snapshot = cli.state()
        urls = [u for u in status_urls(snapshot, handle) if u != share_url]
        reply_line = text.split("http")[0].strip()
        if urls and (reply_line[:30] in snapshot or "1 Reply" in snapshot):
            result["reply_url"] = urls[0]
            result["verification"]["reply"] = {"attempt": attempt + 1}
            return urls[0]
    raise BoxError("reply did not appear under the share post after substitution")


def on_box_main(args):
    payload = json.loads(Path(args.payload_file).read_text(encoding="utf-8"))
    result = {
        "status": "error",
        "mode": payload.get("mode"),
        "draft_id": None,
        "article_url": None,
        "share_url": None,
        "reply_url": None,
        "substituted_link": False,
        "verification": {},
        "incidents": [],
        "box_left_running": True,
    }
    cli = None
    try:
        pkg = payload.get("package")
        if pkg:
            errors, info = validate_package(
                pkg, want_share=payload.get("want_share", True),
                want_reply=payload.get("want_reply", True),
            )
            result["verification"]["package"] = info
            if errors:
                raise BoxError(f"package validation failed on box: {errors}")
            for key in ("title", "body", "share", "reply"):
                if sha256_text(pkg[key]) != info["hashes"][key]:
                    raise BoxError(f"hash mismatch for {key} after transport")
        cli = OpenCLI(payload.get("session") or "xarticle")
        result["verification"]["doctor"] = cli.doctor()
        handle = payload.get("handle") or "MingluL19015"
        if payload.get("mode") == "check":
            result["verification"]["login"] = check_login(cli, handle)
            result["status"] = "check_ok"
            result["draft_created"] = False
        elif payload.get("mode") == "publish":
            article_url = publish_article(cli, pkg, handle, result)
            if payload.get("want_share", True):
                share_url = post_share(cli, pkg, handle, result)
                if payload.get("want_reply", True):
                    post_reply(cli, pkg, handle, share_url, article_url, result)
                result["status"] = "published"
            else:
                result["status"] = "published_no_share"
        else:
            raise BoxError(f"unknown on-box mode: {payload.get('mode')}")
    except Exception as exc:  # report exact state, never claim success
        result["status"] = "partial" if result.get("article_url") else "error"
        result["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if cli is not None:
            result["incidents"].extend(cli.incidents)
            cli.close()
        Path(args.result_file).write_text(
            json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
        )
    print(json.dumps(result, ensure_ascii=False))
    return 0 if result["status"] in ("check_ok", "published", "published_no_share") else 1


def self_test():
    """Local unit tests for autosave-proof and dialog-click logic.

    No box, no X, no draft: fake state snapshots only.
    """
    pkg = {
        "title": "Dec 12: x86Sim boots real iOS 27 on Linux, 85 devices, 45GB disk",
        "body": "## 1. Title\n\n" + " ".join(["word"] * 1240) + "\n",
    }
    expected_words = word_count(pkg["body"])
    cases = []

    def check(name, got, want):
        cases.append({"case": name, "got": got, "want": want, "ok": got == want})

    check("last_saved_label",
          autosave_proof("Draft Last saved just now", pkg, True),
          "last_saved_label")
    check("editor_word_count",
          autosave_proof(f"Editor {expected_words:,} words Publish", pkg, True),
          "editor_word_count")
    check("editor_word_count_within_tolerance",
          autosave_proof(f"{expected_words - 3} words", pkg, True),
          "editor_word_count")
    check("word_count_mismatch_is_no_proof",
          autosave_proof("12 words", pkg, True), None)
    check("no_label_no_count_is_no_proof",
          autosave_proof("Editor Publish", pkg, True), None)
    check("body_mismatch_never_proves",
          autosave_proof("Last saved just now", pkg, False), None)
    drafts_snapshot = (
        "Your drafts live here Draft " + pkg["title"] + " "
        + body_preview_snippet(pkg["body"])
    )
    check("drafts_list_persisted",
          autosave_proof(drafts_snapshot, pkg, True, in_drafts_list=True),
          "drafts_list_persisted")
    check("drafts_snapshot_not_proof_in_editor",
          autosave_proof(drafts_snapshot, pkg, True, in_drafts_list=False),
          None)
    check("dialog_css_submit_first",
          choose_dialog_click(1, True), "css_submit_selector")
    check("dialog_css_ambiguous_falls_back",
          choose_dialog_click(2, True), "fresh_find_publish_ref")
    check("dialog_css_missing_falls_back",
          choose_dialog_click(0, True), "fresh_find_publish_ref")
    check("no_dialog_no_click",
          choose_dialog_click(1, False), None)
    check("dialog_present_detection",
          publish_dialog_present("Publish Article Everyone can reply"), True)
    check("live_evidence_article_url",
          publish_live_evidence(
              "https://x.com/MingluL19015/article/123", "", "MingluL19015"),
          "https://x.com/MingluL19015/article/123")
    check("live_evidence_status_url",
          publish_live_evidence(
              "https://x.com/MingluL19015/status/456", "", "MingluL19015"),
          "https://x.com/MingluL19015/article/456")
    check("live_evidence_none_in_editor",
          publish_live_evidence(
              "https://x.com/compose/articles/edit/789",
              "Publish Article", "MingluL19015"),
          None)
    check("live_evidence_relative_article_link",
          publish_live_evidence(
              "https://x.com/compose/articles/edit/789",
              "View post /MingluL19015/article/321", "MingluL19015"),
          "https://x.com/MingluL19015/article/321")
    check("live_evidence_other_handle_ignored",
          publish_live_evidence(
              "", "/someoneelse/article/321", "MingluL19015"),
          None)
    # Published-tab recovery: article id differs from draft id, entry
    # links relative, title is the anchor (2026-12-15 evidence).
    title = "Dec 14: Lead plus cheap partner beat model routing by 12 points"
    published_snapshot = (
        "Published " + title + " 5m ago "
        "/MingluL19015/article/2132642690508398980 "
        "Older piece /MingluL19015/article/111"
    )
    check("recover_title_exact_id_mismatch",
          extract_published_article(
              published_snapshot, "MingluL19015", title,
              draft_id="2132642414900686848"),
          ("https://x.com/MingluL19015/article/2132642690508398980",
           "title_exact+article_link"))
    check("recover_title_normalized_status_link",
          extract_published_article(
              "published dec 14 lead plus cheap partner beat model "
              "routing by 12 points /MingluL19015/status/222",
              "MingluL19015", title),
          ("https://x.com/MingluL19015/article/222",
           "title_normalized+status_link"))
    check("recover_closest_link_wins",
          extract_published_article(
              "/MingluL19015/article/111 " + "x" * 500 + " " + title
              + " /MingluL19015/article/222",
              "MingluL19015", title)[0],
          "https://x.com/MingluL19015/article/222")
    check("recover_no_title_no_guess",
          extract_published_article(
              "/MingluL19015/article/111 /MingluL19015/article/222",
              "MingluL19015", title),
          (None, "links_without_title"))
    check("recover_title_only_no_link",
          extract_published_article(
              "Published " + title, "MingluL19015", title),
          (None, "title_exact_only"))
    check("recover_excluded_id_skipped",
          extract_published_article(
              published_snapshot, "MingluL19015", title,
              exclude_ids={"2132642690508398980"})[0],
          "https://x.com/MingluL19015/article/111")
    ok = all(case["ok"] for case in cases)
    print(json.dumps(
        {"status": "self_test_ok" if ok else "self_test_failed",
         "cases": cases},
        ensure_ascii=False, indent=2,
    ))
    return 0 if ok else 1


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--package-dir", help="article package directory")
    parser.add_argument("--machine", default="android", help="Instabox machine name/id")
    parser.add_argument("--session", default="xarticle", help="OpenCLI session name")
    parser.add_argument("--handle", default="MingluL19015", help="expected X handle")
    parser.add_argument(
        "--instabox-helper",
        default="~/workspace/custom-connectors/custom.instabox/bin/instabox.py",
        help="path to instabox.py helper (exec API transport)",
    )
    parser.add_argument(
        "--ssh",
        help="user-supplied ssh command for transport instead of exec API, "
             "e.g. 'ssh -p 2222 user@host'; never hardcoded",
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="validate only, no X touch")
    mode.add_argument("--check", action="store_true",
                      help="doctor + Articles login check, creates no draft")
    mode.add_argument("--publish", action="store_true",
                      help="fill, publish, share post, Reply 1")
    mode.add_argument("--self-test", action="store_true",
                      help="local unit tests for autosave/dialog logic, "
                           "no box or X touch")
    parser.add_argument("--no-share", action="store_true")
    parser.add_argument("--no-reply", action="store_true")
    parser.add_argument("--ledger", help="optional draft_ledger.csv to check/update")
    parser.add_argument("--force", action="store_true",
                        help="publish even if the package looks already published")
    parser.add_argument("--timeout", type=int, default=900,
                        help="seconds to wait for the on-box runner")
    parser.add_argument("--power-cycle", action="store_true",
                        help="turn machine on before box work (resume if "
                             "suspended, start if stopped) and suspend it "
                             "via the Instabox API after use, success or "
                             "failure; check/publish only, dry-run untouched")
    parser.add_argument("--power-timeout", type=int, default=300,
                        help="seconds to wait for running/suspended states")
    parser.add_argument("--on-box", action="store_true", help=argparse.SUPPRESS)
    parser.add_argument("--payload-file", help=argparse.SUPPRESS)
    parser.add_argument("--result-file", help=argparse.SUPPRESS)
    args = parser.parse_args(argv)
    if args.self_test:
        return self_test()
    if args.on_box:
        return on_box_main(args)
    try:
        return local_main(args)
    except Exception as exc:
        print(json.dumps(
            {"status": "error", "error": f"{type(exc).__name__}: {exc}"},
            ensure_ascii=False, indent=2,
        ))
        return 1


if __name__ == "__main__":
    sys.exit(main())
