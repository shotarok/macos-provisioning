[![lint](https://github.com/shotarok/macos-provisioning/actions/workflows/lint.yml/badge.svg)](https://github.com/shotarok/macos-provisioning/actions/workflows/lint.yml)
[![macOS](https://github.com/shotarok/macos-provisioning/actions/workflows/ansible-playbook.yml/badge.svg)](https://github.com/shotarok/macos-provisioning/actions/workflows/ansible-playbook.yml)

# Ansible playbook to provision macOS

Sets up shotarok's Macs (Apple silicon, macOS 27):

- Homebrew formulae and casks: [`roles/common/vars/main.yml`](roles/common/vars/main.yml), plus a
  [private list](#private-package-list) if there is one
- macOS settings (Dock, keyboard and shortcuts, mouse, trackpad, Finder, appearance): [`osx.yml`](roles/common/vars/osx.yml)
- global git settings and gitignore, `~/.tmux.conf`

zsh is not set up here. It comes from my dotfiles repository.

## Fresh Mac

1. Install the command line tools, and finish the dialog.

   ```console
   $ xcode-select --install
   ```

2. Install Homebrew from its signed and notarized package. `spctl` must say `accepted`, and `pkgutil` must print the line of
   the Homebrew maintainer who signs it.

   ```console
   $ curl -fsSLO https://github.com/Homebrew/brew/releases/latest/download/Homebrew.pkg
   $ spctl --assess -vv --type install Homebrew.pkg
   $ pkgutil --check-signature Homebrew.pkg | grep 'Developer ID Installer: Patrick Linnane (927JGANW46)'
   $ sudo installer -pkg Homebrew.pkg -target /
   $ eval "$(/opt/homebrew/bin/brew shellenv)"
   ```

3. Install [uv](https://docs.astral.sh/uv/), clone and run.

   ```console
   $ brew install uv
   $ git clone https://github.com/shotarok/macos-provisioning.git ~/.macos-provisioning
   $ cd ~/.macos-provisioning
   $ uv run --locked ansible-playbook -i hosts localhost.yml
   ```

Some casks need your password: a dialog asks for it.
`tailscale-app` is skipped on a Mac that already has Tailscale from elsewhere.

Claude Code is not a cask. If `~/.local/bin/claude` is missing, the playbook downloads one pinned version, checks its
SHA256 and Anthropic's signature, and runs its installer. It updates itself after that.
An existing install is never touched. The playbook writes no dotfile, so `~/.local/bin` gets onto your `PATH` from
your own dotfiles.

On the Mac that runs the local VM test, add `-e install_tart=true` to install Tart as well.

`uv run --locked` installs the Ansible version in `uv.lock` (and its Python) and checks every download against
the hashes there. Ansible is not taken from Homebrew.

## Everyday use

Run these in the checkout.

### Dry run

```console
$ uv run --locked ansible-playbook -i hosts localhost.yml --check --diff
```

`changed` marks what a real run would change. It cannot tell you:

- whether an install would succeed (download, checksum, conflict, password);
- which installed packages are outdated, because the playbook never upgrades;
- what you installed or changed by hand that the playbook does not list;
- what restarting the Dock and Finder would do, because handlers do not run.

### Run a part

Tags: `brew`, `cask`, `private`, `gitconfig`, `dotfiles`, and `osx_defaults` or a part of it: `dock`, `keyrepeat`, `mouse`,
`finder`, `system`, `hotkeys`.

```console
$ uv run --locked ansible-playbook -i hosts localhost.yml --list-tasks
$ uv run --locked ansible-playbook -i hosts localhost.yml --tags cask
$ uv run --locked ansible-playbook -i hosts localhost.yml --tags osx_defaults --check
```

The last one marks the managed macOS settings that differ on this Mac.

### New settings need a new login

The Dock and the Finder restart by themselves. Log out and in (or restart) for the mouse, trackpad, key repeat,
keyboard shortcuts, alert volume, appearance and desktop items. Apps that are already open keep the old
press-and-hold behaviour until they restart.

### A Mac that must stay awake

Power settings are off by default. `-e always_on=true -K` stops system sleep on AC power and restarts the Mac
after a power failure. `-K` asks for your password.

### Bring hand-installed things into the playbook

```console
$ uv run --locked scripts/drift.py                        # compare the lists with this Mac
$ uv run --locked scripts/drift.py --json                 # the same, for scripts
$ uv run --locked scripts/drift.py --add ripgrep          # add to the vars file, sorted
$ uv run --locked scripts/drift.py --add-private ripgrep  # or to the private list
$ uv run --locked scripts/drift.py --only-here ripgrep    # or keep it on this Mac only
$ uv run --locked scripts/drift.py --ignore ripgrep       # or no: stop reporting it
$ uv run --locked scripts/drift.py --record               # what did that System Settings change store?
```

It reports:

- what you installed yourself but did not list (dependencies are left out);
- what is listed but not installed;
- listed names that Homebrew renamed, disabled, deprecated or no longer has;
- apps in `/Applications` installed by hand (not from Homebrew, the App Store or Apple), with their cask if there is one;
- App Store apps;
- listed macOS settings whose value on this Mac differs (`--add KEY` takes this Mac's value);
- well-known settings changed here but not listed, from a watch list in [`osx_settings.py`](scripts/osx_settings.py).

`--record` reads every preference domain, waits while you change something, reads them again and offers to add what
changed. The snapshots stay in memory. A value that looks like a path, an address or a sentence is never printed or
added. This repository is public, so read a line before adding it: a domain name can name an app.

It changes nothing on the Mac; to look apps up it downloads Homebrew's public cask list. Ignored and private names
stay outside this repository.
[`docs/drift-loop.md`](docs/drift-loop.md) is a prompt for an agent that does this every week.

### Private package list

Names that should not be public go in `~/.config/macos-provisioning/Brewfile.private`, a
[Brewfile](https://docs.brew.sh/Brew-Bundle-and-Brewfile). The playbook installs it when it exists and never
upgrades. This repository knows only the path.

| File in `~/.config/macos-provisioning/` | Holds | Carried to the other Mac by dotfiles |
| --- | --- | --- |
| `Brewfile.private` | private packages | yes |
| `ignore` | "no" answers (`--ignore`) | yes |
| `ignore.local` | "only this Mac" answers (`--only-here`) | never |

On a fresh Mac the dotfiles come after the first run, so run the playbook once more (`--tags private`) once they are
there.

## Testing

### CI

The full macOS test runs weekly and on demand, on `macos-latest` and on macOS 27.
It removes the listed packages the runner already has, then does a dry run, a run, a second run that must change
nothing, a dry run that must report no drift, and `drift.py --check`.

A pull request runs the same steps on `macos-latest`, but only for the parts it changes: the tags of the changed
files, and only the packages it adds. `drift.py --check` needs every package, so it is left out.
[`ci_scope.py`](scripts/ci_scope.py) chooses. A shared file such as `uv.lock`, or a file it does not know, still gets
the full test. To run the full test for a branch: `gh workflow run ansible-playbook.yml --ref BRANCH`.

GitHub sometimes has no macOS runner, mostly for macOS 27, and would report such a run as failed. The workflow then
cancels the run instead, unless something that did run has failed. **A cancelled run or check means that it was not
tested**: the run's summary says what. Re-run the failed jobs later, or test macOS 27
[in a local VM](#local-test-in-a-throwaway-vm).

The weekly run re-enables its own workflow so that GitHub does not switch it off after 60 quiet days.

### Local test in a throwaway VM

`test-local.sh` clones a clean macOS VM with [Tart](https://tart.run/), copies the checkout into it, follows the
fresh-Mac steps above, runs the playbook twice (the second run must change nothing) and deletes the VM.

Build the base VM once, from Apple's own restore image (no third-party image). This needs a macOS 27 host.
Tart comes from a third-party Homebrew tap, which Homebrew asks you to trust.

```console
$ brew tap openai/tools
$ brew trust --formula openai/tools/tart openai/tools/softnet
$ brew install openai/tools/tart
$ tart create --from-ipsw latest --disk-size 90 provisioning-base
$ tart run provisioning-base --no-graphics --no-audio --no-clipboard --no-usb-accessories \
    --provisioning-opts "fullName=Provisioning Test,username=admin,password=admin,logsInAutomatically=true,enablesRemoteLogin=true"
```

While it runs, log in from a second terminal and shut it down. Then size it.

```console
$ ssh admin@"$(tart ip provisioning-base)"
$ sudo shutdown -h now    # inside the VM
$ tart set provisioning-base --memory 8192 --cpu 6
```

`admin` / `admin` is a test-only account. Never put keys, tokens or a password manager in this VM.
The restore image is a 25.7 GB download; `tart prune` removes the cached copy afterwards.

```console
$ ./test-local.sh          # test, then delete the VM
$ ./test-local.sh --keep   # leave the VM running to debug
$ tart stop provisioning-test
$ tart delete provisioning-test
```

Measured once (Tart 2.43.0, macOS 27.3.1 guest): the base VM takes 28 GB, a run needs about 30 GB more while it
lasts, and takes 45 minutes, of which the command line tools 10 and the playbook 28.

A second base VM with the command line tools already installed saves those 10 minutes.
Use the clean one before merging a change to the fresh-Mac steps, and once a month.

```console
$ tart clone provisioning-base provisioning-base-clt
$ tart run --no-graphics --no-audio --no-clipboard --no-usb-accessories provisioning-base-clt &
$ ssh admin@"$(tart ip provisioning-base-clt --wait 300)"
# inside the VM
$ touch /tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress
$ softwareupdate --list    # shows the label to install
$ sudo softwareupdate --install "Command Line Tools for Xcode 27.3-27.3"    # the label from the list
$ rm /tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress
$ sudo shutdown -h now

$ BASE_VM=provisioning-base-clt ./test-local.sh
```

It asks nothing. The summary goes to the terminal and everything else to `test-local.log`.
Uncommitted edits are tested; files git does not track are not copied.

| Exit code | Meaning |
| --- | --- |
| 0 | passed |
| 1 | a step failed |
| 2 | could not run (no base VM, a VM is already running, leftover clone) |
| 3 | refused: quiet hours |

To keep it off a busy time of day, write a window such as `12:00-13:00` to
`~/.config/macos-provisioning/quiet-hours`. `--force` overrides it.

### What no test covers

- The password dialog: in CI and in the VM, `sudo` asks for nothing.
- The command line tools dialog. The VM test installs them with `softwareupdate`.
- App Store apps, signing in to apps, and anything that needs an account.
- macOS permission prompts (Accessibility and so on) for apps such as Karabiner-Elements or Rectangle.
- Whether a setting has the visible effect you expect, for example a hot corner.

## Which tool writes which file

No file is written by both. This playbook never deletes what is already on a Mac.

| File | Written by |
| --- | --- |
| zsh files (`~/.zshrc`, `~/.zprofile`), oh-my-zsh | my dotfiles repository ([chezmoi](https://www.chezmoi.io/)) |
| `~/.tmux.conf`, `~/.gitexcludesfile` | this playbook |
| `~/.gitconfig` (only the keys in `roles/gitconfig`) | this playbook |

## Versions

Python packages are pinned in `uv.lock` and GitHub Actions by commit SHA. Dependabot proposes updates monthly.

## References

- [geerlingguy/mac-dev-playbook](https://github.com/geerlingguy/mac-dev-playbook)
- [boxen/puppet-osx](https://github.com/boxen/puppet-osx)
- [kosssi/ansible-role-gitconfig](https://github.com/kosssi/ansible-role-gitconfig)
