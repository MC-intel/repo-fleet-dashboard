# Field notes: building the dashboard

This started as a desktop shortcut I called "Code Navigator". After consolidating ~110 repositories under
[`repo-fleet`](https://github.com/MC-intel/repo-fleet) I wanted to *see* the whole estate: what is stale, what is
dirty, what has no backup, and to run the safe operations without remembering the commands. The version here is
the generalised, config-driven form.

## Why a treemap

A list of 111 repos answers "which one am I looking for?". A treemap answers "what does my work look like?":
size by commit count shows where the effort went, colour by class shows the personal / work / local split, and
colour by freshness shows what has been abandoned. Every tile is also a row in the table view, so nothing is
reachable only through the picture.

## Bugs I found by actually using it

These are the kind of thing screenshots and clicking through catch and unit tests don't.

| Symptom | Cause | Fix |
|---|---|---|
| White labels on the orange tiles were hard to read | Fixed text colour chosen before the palette | Text colour is now chosen per tile from its **contrast ratio** |
| The theme button rendered as a tiny dot | A glyph that lacked a font | Plain text label |
| Typing in a form was wiped by the auto-refresh | Every 60 s the view re-rendered | Refresh is skipped while a text field (other than search) has focus |
| "no remote" chips on every local repo | Correct, but meaningless noise for repos that are local by design | `local_only` classes show "local only" and don't count as attention |
| Overlapping boxes in a network diagram I had added | Hand-placed coordinates collided on one row | Moved to their own row; verified by screenshot rather than by reasoning about pixels |
| Crash on first render | Called `.catch` on a value that wasn't a promise | Wrapped in `Promise.resolve(...)` |

## Colour

Four categorical hues, assigned in fixed order and never cycled, validated for colour-blind separation (the
validator script from a dataviz guideline: lightness band, chroma floor, adjacent-pair CVD distance) in both
light and dark. The one warning the light palette still gets (contrast on two hues) is covered the way the
guideline requires: every tile carries a direct text label and the table view carries the same information.

## Security, because it can run `git pull`

It is a local tool, but it can change files, so it is built like a small privileged service. The server binds
loopback only, needs a random token delivered as an `HttpOnly; SameSite=Strict` cookie, checks `Host` against
rebinding, requires a custom header for writes, takes actions only from a fixed allowlist, addresses repos by id
and not by path, and strips credentials out of remote URLs before they reach the page. Each rule has a test that
starts a real server and attacks it.

The one deliberate omission: **there is no push, reset, or delete action.** A dashboard you can click by
accident should only be able to do things you can undo.
