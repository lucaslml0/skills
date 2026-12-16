---
name: opencli-x-post
description: Post, reply, and publish X Articles through the logged-in Chrome via OpenCLI. Covers single posts, threads, replies, and the full Article publish flow (fill, publish, share post, Reply 1) with a reusable script, plus connection recovery for the Browser Bridge extension.
allowed-tools: Bash(opencli:*), Bash(python3:*), Read, Edit, Write
---

# Post, reply, and publish X Articles with OpenCLI

Drive the user's logged-in Chrome to post on X. All page commands need
`--session <name>`; reuse one session name for the whole task because
different sessions isolate page work. Use a dedicated `xarticle` session
for Article work so another round on session `xpost` cannot steal the tab
(that collision lost a typed title on 2026-12-08). `--profile <name>`
selects a Chrome profile when more than one is connected.

Verified live: OpenCLI 2.1.0 (earlier 2.0.3), Node v22, Google Chrome on
an Instabox box with the Browser Bridge extension, X logged in as
@MingluL19015. Articles published and verified 2026-12-08 (Grok Bot
TikTok), 2026-12-09 (MFlashKV), 2026-12-10 (Gemini Decisions),
2026-12-12 (Qwen4-35B, on the android box). The first publish was
supervised; unattended publish has been allowed since 2026-12-09. There
is no long-form permission block on this account: no paywall, no disabled
Publish. Do not pivot to threads on permission grounds unless the editor
actually blocks, or the owner prefers a thread.

## Where the box is now

The old gemini box and its Instabox account are gone (account banned, API
key revoked 2026-12-10). Current box: Instabox machine `android`
(`m_agqzukf34tl6keuckrd5wtyqm4`), hostname `instabox-android`, Chrome
logged in to X, OpenCLI 2.1.0, extension connected.

Preferred transport is the Instabox exec API through the stored secure
connection, no SSH token needed:

```sh
python3 ~/workspace/custom-connectors/custom.instabox/bin/instabox.py machines
python3 ~/workspace/custom-connectors/custom.instabox/bin/instabox.py exec android -- hostname
python3 ~/workspace/custom-connectors/custom.instabox/bin/instabox.py resume android
```

The key lives in the secure connection; never put a key, token, or SSH
access string in a script, skill, commit, or log. An SSH command may be
supplied by the user at run time as an alternative transport.

Power-cycle rule (owner, 2026-12-12): scheduled box work turns the
machine on before use and suspends it via the API after use. The script
does this with `--power-cycle`: resume if suspended, start if stopped,
leave if already running, poll `get` until `state` is `running`; after
the result is retrieved (success or failure, never while a publish is
in flight) call `suspend` through the helper and poll until `state` is
`suspended`. Even a machine that was already running gets suspended
after a power-cycle run. Without `--power-cycle` the box is left as
found; dry-run never touches box power.

## Install and connect

```sh
node --version  # >= 20.18.1
npm install -g @jackwener/opencli
opencli doctor
```

OpenCLI reaches Chrome through the Browser Bridge extension plus a local
daemon on `127.0.0.1:19825`. `opencli doctor` reports
`extensionConnected` and the connected profiles. Run commands with
`bash -lc` on the box if plain `opencli` is not on the default PATH.

If `extensionConnected` is false, the extension service worker is asleep.
Wake it by opening the extension popup page in Chrome
(`chrome-extension://ildkmabpimmkaediidaifkhjpohdnifk/popup.html`), or
`opencli daemon restart` and check again.

Discover commands with `opencli list <query>`; exact arguments with
`opencli browser <command> --help`. Default output is one JSON envelope
`{"ok": true, "data": ...}`; failures return `ok: false` with an error
object and a nonzero exit. When `error.outcome` is `unknown`, inspect the
affected state before retrying a write. A wedged tab (open/state hanging)
is fixed by a fresh session name, not by retrying the same tab.

## Publish an X Article: use the script

`scripts/publish_x_article.py` (stdlib-only Python) is the reusable form
of the verified flow. It validates the package locally, ships itself plus
the package to the box as base64 over the exec API (no shell ever
interpolates article text), runs on the box in the background, and polls
for one JSON result. A package directory holds `article.md`,
`share_post.txt`, `reply_1.txt`, and optionally `title.txt` /
`body_for_editor.txt`.

```sh
# Validate only, no X touch. Also the default with no mode flag.
python3 scripts/publish_x_article.py --package-dir runs/2026-12-13/my-article --dry-run

# Doctor + Articles login check on the box. Creates no draft.
# --power-cycle: turn the box on first, suspend it via API after.
python3 scripts/publish_x_article.py --check --machine android --power-cycle

# Fill, publish, share post, Reply 1. Refuses an already-published
# package unless --force. This is the daily cron form.
python3 scripts/publish_x_article.py --package-dir runs/2026-12-13/my-article \
  --publish --machine android --power-cycle --ledger draft_ledger.csv
```

Options: `--session xarticle`, `--handle MingluL19015`,
`--instabox-helper PATH`, `--ssh 'ssh -p 2222 user@host'` (user-supplied
transport instead of the exec API), `--no-share`, `--no-reply`,
`--timeout SECONDS`, `--power-cycle`, `--power-timeout SECONDS`
(default 300, wait for `running`/`suspended`). The result JSON carries a
`power_cycle` object with `initial_state`, `power_on_action`
(`resume`/`start`/`none_already_running`), state `transitions`,
`suspended` true/false and `final_state`; a failed suspend makes the
exit code nonzero without masking the publish result. Validation enforces title at most 100 chars, share
post exactly 3 lines with zero external links, Reply exactly 1 link, and
strips `[IMAGE_...]` marker lines from the body. The result JSON carries
`status`, `draft_id`, `article_url`, `share_url`, `reply_url`,
`substituted_link`, verification details, and incidents; it never claims
published without a verified article URL.

Tested 2026-12-12: `--dry-run` on the Qwen4-35B package PASS (title 64
chars, body 7,166 chars / 1,301 words / 11 sections, share 3 lines 0
links, reply 1 link) with an already-published warning, `--publish` on
that package refused as already published, and live `--check` returned
`check_ok` (OpenCLI 2.1.0, extension connected, handle verified, no
draft created).

First scripted live publish, 2026-12-13, failed before publishing and
taught two fixes, both now in the script. The draft was created, title
verified, body typed in one call (6,907/6,908 chars, 11 sections, 0
markers), then the script demanded a literal `Last saved` label that
the current UI never rendered, although the draft had persisted across
suspend/resume (1,246 words, correct title in the Drafts list). Manual
fallback published that same draft; two dialog Publish clicks by ref
failed `stale_ref`, while the CSS selector `button[type="submit"]`
matched exactly one element and worked ("Your Article is live").

Fixes: autosave proof no longer requires the `Last saved` label. The
script polls and accepts any of the label, an editor word-count label
matching the expected body within tolerance, or the draft persisting in
the Drafts list with title and body preview after navigating there and
reloading the editor (reloaded body re-verified). It records which
proof was used as `verification.body.autosave_proof`, and still fails
if the body text does not match or no proof appears. The confirmation
dialog is clicked via `button[type="submit"]` first, only after
verifying the Publish Article dialog is present and the selector
matches exactly one visible element. Resolve the CSS selector with
`find --css` and click the returned ref: `opencli browser click` has
no `--css` option (verified 2026-12-14, `commander.unknownOption`),
while `find --css` works. Fallback is a fresh
`find --role button --name Publish` immediately before a ref click as
fallback; the method is recorded as
`verification.publish_dialog.method_used`. After any dialog click the
script waits for live evidence (article/status URL or "Your Article is
live") before considering another click, and a second click happens
only if the dialog is still provably open with nothing live, so it
cannot double-publish on an unknown outcome. Transport now gzips the
script and package before base64: the plain script crossed the exec
API request size limit (HTTP 400) once it grew past ~50KB.

`--self-test` runs local unit tests for the autosave-proof and
dialog-click logic against fake state snapshots, no box or X touch.
Re-tested 2026-12-13 after the fixes: self-test PASS (16 cases),
`--dry-run` on the 2026-12-13 package PASS with already-published
warning, `--publish` on it refused as already published, live
`--check --machine android --power-cycle` returned `check_ok`
(suspended -> running -> suspended, final suspended, no draft
created). The fixed publish path itself has not been live-run yet;
watch its first run.
2026-12-16: login check now polls Articles page state up to 30s and
reports landed URL + snapshot excerpt on failure. That exposed
https://x.com/account/access security verification on the android box
(likely from the previous evening invite round), blocking publish with
no draft created. Treat account/access as an owner-clears-verification
blocker, not a script retry problem.

Second scripted publish, 2026-12-14 (Ponytail 5): autosave proof
`drafts_list_persisted` worked, but the dialog CSS click raised
because `opencli browser click` has no `--css` option. The fallback
fresh-find Publish ref click did publish, yet the editor URL never
changed and no live evidence appeared within the wait, so the script
reported the outcome unknown and stopped before share/reply, with no
blind retry. Manual inspection found the article in the Published
tab, verified it live, and posted share/reply once each, no
duplicate. Fixes now in the script: CSS locators resolve via
`find --css` then click the returned ref (exactly one visible match
required); the publish-outcome wait is 45s; and if the dialog is
gone with no live evidence on the editor page, the script checks the
Published tab for the draft_id and recovers the article URL from
there (`verification.publish_dialog.recovered_via: published_tab`)
instead of reporting unknown, never clicking Publish again on that
path. Self-test PASS (16 cases) and dry-run PASS on the 2026-12-14
package after the fix; the fixed publish path itself has not been
live-run yet, watch its first run.

Third scripted publish, 2026-12-15 (Perplexity collaboration): the CSS
dialog click published, but again no live evidence appeared on the
editor page and the Published-tab recovery did not recover it, so the
script stopped unknown before share/reply; manual inspection found a
single Published entry, verified the article live, and posted
share/reply once each. Root cause in the recovery code: it checked
the Published tab exactly once and required `edit/<draft_id>` in the
snapshot, but a published entry links to
`/handle/article/<article_id>` and the article id differs from the
draft id (draft 2132642414900686848, article 2132642690508398980);
snapshot links are also relative, which the old article-URL regex
(absolute `https://x.com/...` only) never matched. Recovery now:
reload the editor once, then poll the Published tab for up to 90s
(clicking the Published tab if `?tab=published` does not switch),
anchor on the title (exact, then punctuation/case-normalized), take
the closest article/status link for the handle (status id equals
article id), verify the recovered URL by opening it and checking
title + handle, then continue with share post and Reply 1 in the same
run. Attempts and proof are recorded as
`verification.publish_recovery`; Publish is never re-clicked, and
unknown is reported only after the full poll finds nothing. Re-tested
2026-12-15: self-test PASS (24 cases, incl. title-exact with id
mismatch, normalized title, closest-link, no-title no-guess), dry-run
PASS on the 2026-12-15 package, `--publish` on it refused as already
published, live `--check --power-cycle` check_ok with final suspended
and no draft. The recovery path itself has not been live-run yet;
watch its first run.

## Publish an X Article: the manual flow the script encodes

Generate the local package and pass the content gate first; never start
the browser with an ungated draft.

New X UI (verified 2026-12-12): the old testids
(`empty_state_button_text`, `composer`, `tweetTextarea_0`) are gone. Use
aria-labels:

- Write button: `opencli browser find --role button --name Write`
- Title: textbox aria-label `Article Title`, `maxlength=100`
- Body: contenteditable textbox aria-label `Article body`
- Tweet composer: textbox aria-label `What's happening?`
- Reply composer: textbox aria-label `Post your reply`
- Publish: `opencli browser find --role button --name Publish`

```sh
opencli browser open https://x.com/compose/articles --session xarticle
opencli browser find --role button --name Write --session xarticle
opencli browser click <ref> --session xarticle
```

Clicking Write immediately creates a real draft at
`https://x.com/compose/articles/edit/<id>`. Record that id. Verify the
page state shows the expected handle first; a login/onboarding URL means
X is not logged in on this box, stop there.

Fill the title, verify with `get value` on a fresh find. Then type the
WHOLE body in ONE `type` call into the empty editor:

- Never type in chunks: on 2026-12-09 chunked typing replaced earlier
  chunks and corrupted the draft beyond in-place repair.
- Never use `fill` on the body: it drops lines, collapses blank lines,
  and joins list items into one run.
- Remove every `[IMAGE_...]` placeholder line before typing; placeholder
  text publishes as visible text. Attach a cover only when a rendered
  JPEG/PNG/WebP file is ready (5:2 recommended); cover upload through
  OpenCLI is still unverified.
- Never build a file containing `$` through shell double quotes:
  `$0.015` became `/bin/bash.015` on 2026-12-10. Write files with Python
  or transfer them base64, and verify hashes/sizes on the box before
  typing.

Verify the editor text (length within a trailing newline of the source,
all section headings present, zero markers) and autosave. There is no
Save button; saving is autosave only. Do not require a literal
`Last saved` label: on 2026-12-13 it never appeared while the draft
had persisted across suspend/resume. Accept any of the label, an editor
word-count label matching the expected body, or the draft persisting in
the Drafts list with title and body preview after navigating there and
reloading the editor. Still stop if the body text does not match.

Click Publish. A confirmation dialog appears (audience Everyone, who can
reply Everyone, optional caption left empty). Click the dialog's submit
via the CSS selector `button[type="submit"]` first, after verifying the
dialog is the Publish Article dialog and the selector matches exactly
one element: dialog Publish clicks by ref went `stale_ref` twice on
2026-12-13 (refs renumber), while the CSS selector matched one and
worked. Resolve the selector with `find --css` and click the returned
ref; `opencli browser click` has no `--css` option (2026-12-14).
Fall back to a fresh `find --role button --name Publish`
immediately before the click, never a reused ref. After clicking, wait
up to 45s for live evidence ("Your Article is live", article/status
URL) before any second click; click again only if the dialog is still
provably open with nothing live. If the dialog is gone but the editor
page shows no live evidence, do not call the outcome unknown yet: on
2026-12-14 and 2026-12-15 the article had published while the editor
URL never changed. Reload the editor once, then poll the Published
tab for up to 90s and match by title, not draft id: the published
entry links to `/handle/article/<article_id>`, the article id differs
from the draft id, and snapshot links are relative. Verify the
recovered URL opens with the title and handle, then continue with
share/reply. Never click Publish again on that path. Success navigates to the public
`https://x.com/<handle>/article/<id>` URL. Verify the article page shows
the title and handle, and the Published tab lists it, before sharing. On
any unknown outcome stop and inspect state; never click Publish again
blindly.

Then the share post and Reply 1 (below). Close the session, update the
draft ledger with draft id and all three URLs in the same run. On a
power-cycle run the script then suspends the box via the API and verifies
`suspended`; manual runs without `--power-cycle` leave the box as found.

Still unverified, do not claim as working: toolbar formatting via
OpenCLI clicks, the link dialog, inline media insert, cover file upload,
body character/block limits, validation errors for missing fields.

Segmented thread fallback, only when Articles are blocked, publish
fails, or the owner prefers a thread: split into posts of at most 280
characters (URLs count as 23), one idea per post, post the first segment,
then reply to your own post for each following segment, verifying each
appears before continuing.

## Single post and share post

```sh
opencli browser open https://x.com/compose/post --session xpost
opencli browser find --role textbox --name "What's happening?" --session xpost
opencli browser type <ref> "<text>" --session xpost
opencli browser keys Control+Enter --session xpost
```

The live composer is not reliably the higher ref: the page can carry two
matching textboxes, typing into one may report success while the text
never sticks, and `get text` on the tweet textarea returns empty.
Try each textbox, verify the text via the `state` snapshot, then submit
with Control+Enter. Verify on the profile page afterwards, and check
there for an existing identical post before any retry, so a retry never
duplicates. Newlines in typed text become line breaks, not a submit.
Emoji and CJK text type as-is.

Length: a free X account allows 280 characters per post; every URL
counts as 23. Split longer content into a thread.

The Article share post is exactly 3 lines with zero external links.

## Reply and Reply 1

Open the post URL; the inline reply composer (aria-label
`Post your reply`) accepts typed text directly. Verify via `state`,
submit with Control+Enter, verify the reply appears under the post.

Reply 1 carries exactly one link. An external link can be rejected as
potentially harmful: postiz.com was refused 4 times on 2026-12-08
(GraphQL 429 AuthorizationError), while github.com, blog.google, and
huggingface.co links posted fine. If the reply does not appear and the
composer still holds the text, substitute the published article URL for
the external link, same one crisp line, post once more, and report the
substitution. Do not retry a flagged link repeatedly.

## Threads

Post the first item, then reply to it; a reply to your own post reads as
a thread and each step is verified independently. The composer's "+"
button is a fallback only: in a live test (2026-11-20) its click
reported success yet no second composer appeared and the draft was
cleared. If you use it, re-check the first draft before typing more, and
retype it if it is gone.

## General rules

- Confirm page state after every key step with `state`, `find`, or
  `get text`/`get value`. Refs renumber on every find/state call; never
  reuse a ref from an earlier call.
- Posting is a public action. Show the user the full text for approval
  first, or post only text the user has already confirmed. Do not reword
  on your own.
- On any unknown outcome, stop, inspect state, and do not retry a write
  blindly. A wedged tab means a fresh session.
- End with `opencli browser close --session <name>`. Scheduled runs use
  `--power-cycle`, so the box is suspended via the API after use; manual
  runs without it leave the box as found.
