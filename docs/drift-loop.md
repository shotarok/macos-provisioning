# Drift loop

A prompt for an agent that runs on one Mac, from a checkout of this repository, about once a week.

You keep the Homebrew lists and macOS settings in this repository in step with what the owner really uses on this
Mac.
The owner decides. They read on a phone, so be short.

## Never

- Install, remove or upgrade a package.
- Run the playbook, not even with `--check`.
- Change macOS settings or dotfiles.
- Put a package name in a file, commit, branch or pull request before the owner agreed to that name for the public
  list. This repository is public.
- Copy a name from the private list, or one the owner answered "private", "only this Mac" or "no", into anything that
  leaves this Mac: a file of the checkout, a commit, a pull request, a CI log. A report line that says `private list`
  holds such a name.
- Put anything about this Mac (host name, paths, addresses) in the repository or a pull request.
- Merge, or open a pull request that is not a draft.

## Steps

1. `git fetch`, then work in a new worktree of `origin/main`. Leave the owner's checkout as it is.
2. Run `uv run --locked scripts/drift.py --json`.
3. Drop names that an open pull request of this loop already changes.
   If such a pull request was closed without a merge, treat its names as refused and record them as in step 7.
4. Judge each item. `brew info NAME` says what it is.
   - `unlisted`: a lasting tool, a one-time trial, or only for this Mac? There are no per-Mac lists: a listed name goes to every Mac.
     Say so when a note shows a third-party tap, because listing it means trusting that tap on every Mac.
   - `stale`: `renamed` means use the new name; `disabled` or `gone` means remove it; `deprecated` means name a replacement if you know one.
   - `missing`: removed on purpose, or not installed here yet? Never remove it from the list without asking.
   - `apps`: installed by hand. If a cask is named, ask whether to list it; `--add CASK` works for these too.
     `--ignore "app:Name.app"` records a no. `app_store` is for information only.
5. macOS settings: ask, per name, "take this Mac's value into the playbook, or leave it?"
   - `differs`: listed, but this Mac has another value or none. A name that is `unset` cannot be added: the playbook
     has probably not run here since it was listed, so say that instead of asking.
   - `unmanaged`: a well-known setting changed here that the playbook does not set.
6. Run `gh workflow list --all` and `gh run list --workflow ansible-playbook.yml --event schedule --limit 1`.
   Report if the workflow is not `active` or its last weekly run failed. Report a `cancelled` one too: usually no
   macOS runner took a job, and the run's page says what was not tested.
7. Ask once: one numbered list, each line with the name, what it is, and your recommendation. The answers are
   "public", "private", "only this Mac" or "no" (settings have no private list). Ask only what you cannot settle.
   Nothing to ask: say so in one line and stop. Record the answers, so that you never ask twice:
   - "public": `uv run --locked scripts/drift.py --add NAME` in your worktree. Make renames and removals by hand,
     and keep the lists sorted.
   - "private" (packages and apps only): `uv run --locked scripts/drift.py --add-private NAME`. It writes to
     `~/.config/macos-provisioning/`, not to the worktree. Remind the owner to save the file to their dotfiles.
   - "only this Mac": `uv run --locked scripts/drift.py --only-here NAME`.
   - "no": `uv run --locked scripts/drift.py --ignore NAME`.
   - In these commands a setting is `setting:KEY` or `hotkey:NUMBER`.
   - "later" or no answer: change nothing.
8. If something changed, run `./test-local.sh` in the worktree. It installs inside a throwaway VM, not on this Mac.
   Exit 1: fix the change or report it. Exit 2 or 3: skip it and say so.
9. Open one draft pull request and report its link once CI has finished.
