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

`uv run --locked` installs the Ansible version in `uv.lock` (and its Python) and checks every download against the hashes there. Ansible is not taken from Homebrew.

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

## PR's Workflow

1. PR approved → 'ready-to-merge' label added
2. Label triggers ansible-playbook CI
3. New commits to labeled PR → CI automatically re-runs (with old jobs canceled)
4. If CI passes → PR ready for merge
5. If CI fails → label removed, PR blocked from merge

## References

- [geerlingguy/mac-dev-playbook](https://github.com/geerlingguy/mac-dev-playbook)
- [boxen/puppet-osx](https://github.com/boxen/puppet-osx)
- [kosssi/ansible-role-gitconfig](https://github.com/kosssi/ansible-role-gitconfig)
