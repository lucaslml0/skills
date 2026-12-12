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
draft created). The script's publish path follows the manual flow below
step for step but has not itself been live-run end to end yet; the first
scripted publish should be watched.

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
all section headings present, zero markers) and a fresh `Last saved`
timestamp. There is no Save button; saving is autosave only.

Click Publish. A confirmation dialog appears (audience Everyone, who can
reply Everyone, optional caption left empty); click the dialog's Publish
button (aria-label `Publish`, otherwise the last Publish match). Success
shows "Your Article is live" and navigates to the public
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
