#!/bin/bash
# Updates this checkout to origin/main and restarts what the change needs.
set -euo pipefail
cd "$(dirname "$0")"

# The same failure comes back at every tick, so Telegram gets each message once.
# It does not import bot.py, because a broken bot.py is one of the failures.
fail() {
  exec 9>&-
  echo "deploy failed: $1" >&2
  [ "$(cat data/deploy-failed 2>/dev/null)" != "$1" ] || exit 1
  if (set -a; . ./.env; exec timeout 30 python3 -c 'import os, urllib.parse as p, urllib.request as r, sys
r.urlopen("https://api.telegram.org/bot%s/sendMessage" % os.environ["PAPER_BOT_TOKEN"], p.urlencode(
    {"chat_id": os.environ["PAPER_BOT_CHAT_ID"], "text": "Morning paper deploy failed: " + sys.argv[1]}).encode())' "$1") >/dev/null 2>&1
  then echo "$1" > data/deploy-failed
  else echo "no Telegram message sent" >&2; fi
  exit 1
}

export GIT_SSH_COMMAND="ssh -o BatchMode=yes -o ConnectTimeout=15" GIT_TERMINAL_PROMPT=0
git fetch -q origin +refs/heads/main:refs/remotes/origin/main
new=$(git rev-parse --verify origin/main)
old=$(git rev-parse HEAD)
deployed=$(cat data/deployed 2>/dev/null || true)
if [ "$new" = "$old" ] && [ "$new" = "$deployed" ]; then rm -f data/deploy-failed; exit 0; fi

# run.sh holds this lock during a paper run.
exec 9>data/.lock
flock -n 9 || { echo "a paper run is active, trying again at the next tick"; exit 0; }
[ "$(git symbolic-ref -q --short HEAD)" = main ] || fail "the checkout is not on main"
[ -z "$(git status --porcelain --untracked-files=no)" ] || fail "the checkout has local edits"
git merge-base --is-ancestor HEAD "$new" || fail "main has local commits that are not on origin/main"

# No record, or one that the checkout is behind (moved back by hand): then every file counts as changed.
if [ -z "$deployed" ] || ! git merge-base --is-ancestor "$deployed" "$old" 2>/dev/null; then
  rm -f data/deployed
  deployed=
fi

if [ "$new" != "$old" ]; then
  tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
  git archive "$new" | tar -x -C "$tmp"
  python3 -I -m compileall -q "$tmp" || fail "${new:0:7} has a Python error, staying on ${old:0:7}"
  for f in "$tmp"/*.sh; do
    { bash -n "$f" && [ -x "$f" ]; } || fail "${f##*/} in ${new:0:7} is broken, staying on ${old:0:7}"
  done
  # A plain merge overwrites an ignored file (.env, config.json) when a commit adds the same path.
  # Without 9>&- a background `git gc` would keep the lock.
  git merge -q --ff-only --no-overwrite-ignore "$new" 9>&- || fail "git cannot move to ${new:0:7}"
fi
# Released before the restarts, so a slow restart does not hold up the paper.
exec 9>&-

# Every file that a commit touched, not the net diff: a revert must restart what a failed deploy started.
if [ -n "$deployed" ]; then
  changed=$(git log -m --format= --name-only --no-renames "$deployed..$new" | sort -u)
else
  changed=$(git ls-tree -r --name-only "$new")
fi
has() { grep -qxE -- "$1" <<<"$changed"; }
failed=

units=${XDG_CONFIG_HOME:-$HOME/.config}/systemd/user
for u in *.service *.timer; do
  { has "$u" && [ -e "$units/$u" ] && ! cmp -s "$u" "$units/$u"; } || continue
  # An installed copy that matches no committed version has your own edits.
  if git rev-list --objects "$new" -- "$u" | grep "^$(git hash-object "$units/$u") " >/dev/null; then
    cp "$u" "$units/$u" || failed+=" $u"
  else
    echo "$u changed, but $units/$u has local edits: update it by hand"
  fi
done
if has '.*\.(service|timer)'; then systemctl --user daemon-reload || failed+=" daemon-reload"; fi

case $(systemctl --user is-enabled paper-bot.service 2>/dev/null) in
  disabled|not-found) ;;
  "") failed+=" paper-bot" ;;  # no answer from systemd
  *)
    imports=$(python3 -c 'import modulefinder, os; f = modulefinder.ModuleFinder(["."]); f.run_script("bot.py")
print(*(os.path.basename(m.__file__) for m in f.modules.values() if m.__file__), sep="\n")') || failed+=" paper-bot-imports"
    if has paper-bot.service || grep -qxF -- "$imports" <<<"$changed"; then
      { systemctl --user restart paper-bot.service && sleep "${DEPLOY_WAIT:-5}" &&
        systemctl --user is-active -q paper-bot.service; } || failed+=" paper-bot"
    fi ;;
esac
if has compose.yml; then docker compose up -d --quiet-pull || failed+=" compose"; fi
if [ -e deploy.local.sh ]; then ./deploy.local.sh <<<"$changed" || failed+=" deploy.local.sh"; fi

[ -z "$failed" ] || fail "${new:0:7} is in place, but these steps failed:$failed"
echo "$new" > data/.deployed.tmp; mv data/.deployed.tmp data/deployed
rm -f data/deploy-failed
echo "deployed ${new:0:7}"
