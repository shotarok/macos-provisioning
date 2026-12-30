#!/bin/bash
# Run the README's fresh-Mac steps in a throwaway Tart VM, then delete the VM.
#
# Exit codes: 0 passed, 1 the test failed, 2 it could not run, 3 refused (quiet hours).
set -euo pipefail

usage="usage: ./test-local.sh [--keep] [--force] [--ref COMMIT]"
base_vm=${BASE_VM:-provisioning-base}
clone=provisioning-test
# Test-only account of the throwaway VM, not a secret.
vm_user=${VM_USER:-admin}
vm_password=${VM_PASSWORD:-admin}
boot_timeout=${BOOT_TIMEOUT:-600}
repo=$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)
log=$repo/test-local.log
quiet_file=$HOME/.config/macos-provisioning/quiet-hours

keep=""
force=""
ref=""
while (($#)); do
  case $1 in
    --keep) keep=1 ;;
    --force) force=1 ;;
    --ref)
      (($# > 1)) || { echo "$usage" >&2 && exit 2; }
      ref=$2
      shift
      ;;
    -h | --help) echo "$usage" && exit 0 ;;
    *) echo "$usage" >&2 && exit 2 ;;
  esac
  shift
done

cannot_run() {
  echo "cannot run: $1" >&2
  exit 2
}

# The window is `HH:MM-HH:MM` and may cross midnight.
in_quiet_hours() {
  local pattern='^([01][0-9]|2[0-3]):([0-5][0-9])-([01][0-9]|2[0-3]):([0-5][0-9])$'
  [[ $1 =~ $pattern ]] || cannot_run "quiet hours must look like HH:MM-HH:MM"
  local start=$((10#${BASH_REMATCH[1]}${BASH_REMATCH[2]}))
  local end=$((10#${BASH_REMATCH[3]}${BASH_REMATCH[4]}))
  local now=$((10#$(date +%H%M)))
  if ((start <= end)); then
    ((now >= start && now < end))
  else
    ((now >= start || now < end))
  fi
}

window=${PROVISIONING_QUIET_HOURS:-}
if [[ -z $window && -f $quiet_file ]]; then
  window=$(<"$quiet_file")
fi
if [[ -z $force && -n $window ]] && in_quiet_hours "$window"; then
  echo "refused: inside the quiet hours $window (--force overrides)" >&2
  exit 3
fi

# Without --ref: the checkout, including uncommitted edits to tracked files.
if [[ -z $ref ]]; then
  ref=$(git -C "$repo" stash create)
fi
commit=$(git -C "$repo" rev-parse --verify "${ref:-HEAD}^{commit}") || cannot_run "no such commit: $ref"

has() {
  git -C "$repo" cat-file -e "$commit:$1" 2>/dev/null
}

# Commits from before uv.lock document an Ansible from Homebrew instead.
if has uv.lock; then
  tool=uv
  playbook_command="uv run --locked ansible-playbook"
else
  tool=ansible
  playbook_command=ansible-playbook
fi

command -v tart >/dev/null || cannot_run "tart is not installed"
# No `tart ... | grep -q`: under pipefail an early match can fail the pipeline.
vms=$(tart list --quiet)
grep -qx "$base_vm" <<<"$vms" || cannot_run "no VM named $base_vm (see README)"
if grep -qx "$clone" <<<"$vms"; then
  cannot_run "$clone already exists: tart stop $clone; tart delete $clone"
fi
details=$(tart list --format json)
if grep -Eq '"Running"[[:space:]]*:[[:space:]]*true' <<<"$details"; then
  cannot_run "a VM is already running"
fi

tmp=$(mktemp -d)
cloned=""
ip=""

cleanup() {
  local status=$?
  trap '' INT TERM
  rm -rf "$tmp"
  if [[ -n $cloned && -n $keep ]]; then
    echo "kept $clone (ssh $vm_user@${ip:-?}). Delete it with: tart stop $clone; tart delete $clone"
  elif [[ -n $cloned ]]; then
    tart stop "$clone" >>"$log" 2>&1 || true
    tart delete "$clone" >>"$log" 2>&1 || echo "could not delete $clone, run: tart delete $clone" >&2
  fi
  exit "$status"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM

printf '#!/bin/sh\nprintf "%%s\\n" %q\n' "$vm_password" >"$tmp/askpass"
chmod 700 "$tmp/askpass"

# Ignore the host's SSH config and agent: no key of this Mac may reach the VM.
guest() {
  SSH_ASKPASS=$tmp/askpass SSH_ASKPASS_REQUIRE=force ssh -F /dev/null \
    -o StrictHostKeyChecking=no -o UserKnownHostsFile=/dev/null -o LogLevel=ERROR \
    -o PubkeyAuthentication=no -o IdentityAgent=none -o ForwardAgent=no \
    -o ConnectTimeout=5 -o ServerAliveInterval=30 \
    "$vm_user@$ip" "$@"
}

# Run a script from stdin in the VM. Bash reads the whole function before running it:
# a command that reads stdin (brew does) would otherwise swallow the lines after it.
remote() {
  {
    echo 'set -euo pipefail'
    echo 'main() {'
    cat
    echo '}'
    echo 'main </dev/null'
  } | guest /bin/bash -s
}

# The same, in the checkout.
in_repo() {
  {
    # shellcheck disable=SC2016 # expands in the VM
    echo 'eval "$(/opt/homebrew/bin/brew shellenv)"'
    echo 'cd ~/.macos-provisioning'
    echo "playbook_command='$playbook_command'"
    cat
  } | remote
}

step() {
  local title=$1 start=$SECONDS
  shift
  printf '\n== %s\n' "$title" >>"$log"
  if "$@" >>"$log" 2>&1; then
    printf '%-24s %5ss\n' "$title" $((SECONDS - start))
  else
    printf '%-24s FAILED after %ss, see %s\n' "$title" $((SECONDS - start)) "$log"
    exit 1
  fi
}

boot() {
  tart run "$clone" --no-graphics --no-audio --no-clipboard --no-usb-accessories &
  local runner=$! deadline=$((SECONDS + boot_timeout))
  while ((SECONDS < deadline)); do
    kill -0 "$runner" 2>/dev/null || return 1
    if ip=$(tart ip "$clone" 2>/dev/null) && guest true; then
      return 0
    fi
    sleep 3
  done
  echo "no SSH after ${boot_timeout}s"
  return 1
}

# Only what git tracks, so nothing git-ignored enters the VM.
copy_repo() {
  git -C "$repo" archive --format=tar "$commit" |
    guest 'mkdir -p ~/.macos-provisioning && tar -xf - -C ~/.macos-provisioning'
}

# Nobody is there to type the sudo password that a pkg cask asks for.
allow_sudo() {
  printf '%s\n' "$vm_password" |
    guest "sudo -S -p '' sh -c 'echo \"$vm_user ALL=(ALL) NOPASSWD: ALL\" >/etc/sudoers.d/provisioning-test'"
}

# The README's `xcode-select --install` opens a dialog; this is the same install without one.
command_line_tools() {
  remote <<'GUEST'
xcode-select -p && exit 0
touch /tmp/.com.apple.dt.CommandLineTools.installondemand.in-progress
# Right after a first boot, the list is sometimes still empty.
for attempt in 1 2 3 4 5 6; do
  label=$(softwareupdate -l 2>&1 | sed -n 's/^\* Label: \(Command Line Tools.*\)$/\1/p' | sort -V | tail -1) || true
  [[ -n $label ]] && break
  echo "no Command Line Tools listed yet (try $attempt)"
  sleep 30
done
if [[ -z $label ]]; then
  echo 'softwareupdate lists no Command Line Tools' >&2
  exit 1
fi
sudo softwareupdate -i "$label"
xcode-select -p
GUEST
}

homebrew() {
  {
    echo "tool=$tool"
    cat <<'GUEST'
cd /tmp
curl -fsSLO https://github.com/Homebrew/brew/releases/latest/download/Homebrew.pkg
spctl --assess -vv --type install Homebrew.pkg
pkgutil --check-signature Homebrew.pkg | grep '1[.] Developer ID Installer: .*(927JGANW46)$'
# The package installs for the desktop user; name one if nobody is logged in.
if [ "$(stat -f %Su /dev/console)" != "$USER" ]; then
  sudo defaults write /var/tmp/.homebrew_pkg_user HOMEBREW_PKG_USER "$USER"
  sudo chmod 600 /var/tmp/.homebrew_pkg_user.plist
fi
sudo installer -pkg Homebrew.pkg -target /
eval "$(/opt/homebrew/bin/brew shellenv)"
brew install "$tool"
GUEST
  } | remote
}

collections() {
  in_repo <<'GUEST'
ansible-galaxy collection install -r requirements.galaxy.yml
GUEST
}

dry_run() {
  in_repo <<'GUEST'
$playbook_command -i hosts localhost.yml --check --diff
GUEST
}

playbook() {
  in_repo <<'GUEST'
$playbook_command -i hosts localhost.yml
GUEST
}

second_run() {
  in_repo <<'GUEST'
$playbook_command -i hosts localhost.yml | tee /tmp/second.log
grep -E '^localhost .* changed=0 +unreachable=0 +failed=0 ' /tmp/second.log
GUEST
}

drift_check() {
  in_repo <<'GUEST'
uv run --locked scripts/drift.py --check
GUEST
}

: >"$log"
started=$SECONDS
subject=$(git -C "$repo" log -1 --format=%s "$commit")
printf 'testing %s %s\n' "${commit:0:7}" "$subject" | tee -a "$log"
cloned=1
step "clone" tart clone "$base_vm" "$clone"
step "boot until SSH" boot
step "copy the repository" copy_repo
step "allow sudo" allow_sudo
step "command line tools" command_line_tools
step "Homebrew and $tool" homebrew
if has requirements.galaxy.yml; then
  step "collections" collections
else
  step "dry run" dry_run
fi
step "playbook" playbook
step "second run, changed=0" second_run
if has scripts/drift.py; then
  step "nothing listed missing" drift_check
fi
printf 'PASS %s in %sm. Log: %s\n' "${commit:0:7}" $(((SECONDS - started) / 60)) "$log"
