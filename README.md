![lint](https://github.com/shotarok/macos-provisioning/actions/workflows/lint.yml/badge.svg)
![ansible-playgook](https://github.com/shotarok/macos-provisioning/actions/workflows/ansible-playbook.yml/badge.svg)

# Ansible Playbook to provision macOS

An ansible-playbook to provision shotarok's macOS.

## How to use

### Fresh Mac

1. Install the command line tools (for `git`).

   ```console
   $ xcode-select --install
   ```

2. Install Homebrew: download `Homebrew.pkg` from the [latest release](https://github.com/Homebrew/brew/releases/latest) and open it. macOS checks its signature and notarization.
3. Install [uv](https://docs.astral.sh/uv/).

   ```console
   $ eval "$(/opt/homebrew/bin/brew shellenv)"
   $ brew install uv
   ```

4. Clone and run.

   ```console
   $ git clone https://github.com/shotarok/macos-provisioning.git ~/.macos-provisioning
   $ cd ~/.macos-provisioning
   $ uv run --locked ansible-playbook -i hosts localhost.yml
   ```

Some casks need your password: a dialog asks for it.

`uv run --locked` installs the Ansible version in `uv.lock` (and its Python) and checks every download against the hashes there. Ansible is not taken from Homebrew.

### Dry run

```console
$ uv run --locked ansible-playbook -i hosts localhost.yml --check --diff
```

`changed` marks what a real run would change. It cannot tell you:

- whether an install would succeed (download, checksum, conflict, password);
- which installed packages are outdated, because the playbook never upgrades;
- what you installed or changed by hand that the playbook does not list;
- what restarting the Dock and Finder would do, because handlers do not run.

### Bring hand-installed things into the playbook

```console
$ uv run --locked scripts/drift.py                  # compare the lists with this Mac
$ uv run --locked scripts/drift.py --add ripgrep    # add to the vars file, sorted
$ uv run --locked scripts/drift.py --ignore steam   # stop reporting it on this Mac
```

It reports what you installed yourself but did not list (not dependencies), what is listed but not installed,
and listed names that Homebrew renamed, disabled, deprecated or no longer has. `--json` is for scripts.
It also lists App Store apps, and apps in `/Applications` installed by hand with their cask, if Homebrew has one.
It changes nothing on the Mac. Ignored names are kept outside this repository, in `~/.config/macos-provisioning/ignore`.
[`docs/drift-loop.md`](docs/drift-loop.md) is a prompt for an agent that does this every week.

For the macOS settings the playbook manages, `--tags osx_defaults --check` (see Dry run) marks the ones that differ.

### Run specific tasks

```console
# Show a list of tags
$ uv run --locked ansible-playbook -i hosts localhost.yml --list-tasks

# Run the tasks with the 'cask' tag
$ uv run --locked ansible-playbook -i hosts -vv localhost.yml --tags cask
```

## Which tool writes which file

No file is written by both. This playbook never deletes what is already on a Mac.

| File | Written by |
| --- | --- |
| zsh files (`~/.zshrc`, `~/.zprofile`), oh-my-zsh | my dotfiles repo ([chezmoi](https://www.chezmoi.io/)) |
| `~/.tmux.conf`, `~/.gitexcludesfile` | this playbook |
| `~/.gitconfig` (only the keys in `roles/gitconfig`) | this playbook |

## CI

The macOS workflow runs on every pull request, monthly, and on demand, on `macos-latest` and on macOS 27.
It removes the listed packages the runner already has, then does a dry run, a run, a second run that must change nothing, and a dry run that must report no drift.
It does not test installing the command line tools or Homebrew, or the password dialog.

The monthly run re-enables its own workflow so that GitHub does not switch it off after 60 quiet days.

## References

- [geerlingguy/mac-dev-playbook](https://github.com/geerlingguy/mac-dev-playbook)
- [boxen/puppet-osx](https://github.com/boxen/puppet-osx)
- [kosssi/ansible-role-gitconfig](https://github.com/kosssi/ansible-role-gitconfig)
