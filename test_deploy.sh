#!/bin/bash
# Runs deploy.sh in temporary clones with a local bare remote. systemctl and docker are stubs.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
t=$(mktemp -d); trap 'rm -rf "$t"' EXIT
export XDG_CONFIG_HOME=$t/config DEPLOY_WAIT=0 GIT_CONFIG_GLOBAL=$t/gitconfig CALLS=$t/calls
unset PAPER_BOT_TOKEN PAPER_BOT_CHAT_ID
git config --global user.name t; git config --global user.email t@example.com
git config --global init.defaultBranch main
mkdir -p "$t/bin" "$t/config/systemd/user"
cat > "$t/bin/stub" <<'X'
#!/bin/bash
case " $* " in *" is-enabled "*) cat "$CALLS.enabled"; exit 0 ;; esac
echo "${0##*/} $*" >> "$CALLS"
[ ! -e "$CALLS.fail" ] || ! [[ "${0##*/} $*" =~ $(cat "$CALLS.fail") ]]
X
chmod +x "$t/bin/stub"
echo enabled > "$CALLS.enabled"
cat > "$t/bin/python3" <<X
#!/bin/bash
[[ "\$*" != *api.telegram.org* ]] || { [ -n "\$PAPER_BOT_TOKEN" ] && flock -n "$t/live/data/.lock" echo "\$3" >> "$t/sent"; exit; }
exec $(command -v python3) "\$@"
X
chmod +x "$t/bin/python3"
for c in systemctl docker; do ln -s stub "$t/bin/$c"; done
export PATH="$t/bin:$PATH"

git init -q --bare "$t/origin.git"
git clone -q "$t/origin.git" "$t/dev" 2>/dev/null
(cd "$here" && git ls-files -co --exclude-standard -z | xargs -0 cp --parents -t "$t/dev")
cd "$t/dev"; git add -A; git commit -qm one; git push -q origin HEAD:main
git clone -q "$t/origin.git" "$t/live"
live=$t/live

push() { git -C "$t/dev" add -A; git -C "$t/dev" commit -qm "$1"; git -C "$t/dev" push -q origin HEAD:main; }
deploy() { rc=0; : > "$CALLS"; "$live/deploy.sh" > "$t/out" 2>&1 || rc=$?; calls=$(cat "$CALLS"); }
head() { git -C "$live" rev-parse HEAD; }
tip() { git -C "$t/dev" rev-parse HEAD; }
ok() { if eval "$2"; then echo "ok   $1"; else echo "FAIL $1: rc=$rc"; echo "$calls"; cat "$t/out"; exit 1; fi; }
bot() { grep -q 'restart paper-bot' <<<"$calls"; }
compose() { grep -q 'compose up' <<<"$calls"; }

deploy; ok "first run restarts everything" '[ $rc = 0 ] && bot && compose && [ "$(cat "$live/data/deployed")" = "$(tip)" ]'
deploy; ok "no change does nothing" '[ $rc = 0 ] && [ -z "$calls" ]'

echo "# x" >> rules.py; push "bot import"
for f in my-prompt.txt .env config.json data/queue.txt www/x untracked.bak; do echo mine > "$live/$f"; done
echo "mine() { :; }; mine; PAPER_BOT_TOKEN=x PAPER_BOT_CHAT_ID=1" > "$live/.env"; cp "$live/.env" "$t/env"
deploy; ok "a file that the bot imports restarts only the bot" '[ $rc = 0 ] && bot && ! compose && [ "$(head)" = "$(tip)" ]'
echo "# x" >> reader.py; push "not a bot import"
deploy; ok "another Python file restarts nothing" '[ $rc = 0 ] && [ -z "$calls" ] && [ "$(head)" = "$(tip)" ]'
echo "# x" >> compose.yml; push compose
deploy; ok "compose.yml runs compose only" '[ $rc = 0 ] && compose && ! bot'

echo "# x" >> bot.py; push "during a run"; was=$(head)
exec 7>"$live/data/.lock"; flock 7
deploy; ok "a paper run blocks the deploy" '[ $rc = 0 ] && [ -z "$calls" ] && [ "$(head)" = "$was" ]'
exec 7>&-
deploy; ok "the next tick deploys it" '[ $rc = 0 ] && bot && [ "$(head)" = "$(tip)" ]'

echo "# x" >> bot.py; push "bot fails"; echo 'restart paper-bot' > "$CALLS.fail"
deploy; ok "a failed restart fails and is not recorded" '[ $rc = 1 ] && [ "$(head)" = "$(tip)" ] && [ "$(cat "$live/data/deployed")" != "$(tip)" ]'
echo "# y" >> reader.py; push "later commit"; echo 'is-active' > "$CALLS.fail"
deploy; ok "a later commit retries it, and a bot that dies counts as failed" '[ $rc = 1 ] && bot'
rm "$CALLS.fail"
deploy; ok "the next tick retries it" '[ $rc = 0 ] && bot && [ "$(cat "$live/data/deployed")" = "$(tip)" ]'

was=$(head); rm -f "$t/sent"
cp bot.py "$t/bot.py"; echo "def (" >> bot.py; push "broken python"
deploy; ok "broken Python stays on the old commit" '[ $rc = 1 ] && [ -z "$calls" ] && [ "$(head)" = "$was" ]'
deploy; ok "the same failure sends one message, with the paper lock free" '[ $rc = 1 ] && [ $(wc -l < "$t/sent") = 1 ]'
cp "$t/bot.py" bot.py; cp run.sh "$t/run.sh"; echo "if" >> run.sh; push "broken bash"
deploy; ok "broken bash stays on the old commit" '[ $rc = 1 ] && [ "$(head)" = "$was" ]'
cp "$t/run.sh" run.sh; chmod -x run.sh; push "not executable"
deploy; ok "a script without its x bit stays on the old commit" '[ $rc = 1 ] && [ "$(head)" = "$was" ]'
chmod +x run.sh; echo theirs > config.json; git add -f config.json; push "adds an ignored path"
deploy; ok "an ignored file is never overwritten" '[ $rc = 1 ] && [ "$(head)" = "$was" ] && [ "$(cat "$live/config.json")" = mine ]'
git rm -q --cached config.json; rm config.json; push "fixed"
deploy; ok "a fixed commit deploys" '[ $rc = 0 ] && [ ! -e "$live/data/deploy-failed" ] && [ "$(head)" = "$(tip)" ]'

echo "# x" >> rules.py; push next; was=$(head)
echo "# mine" >> "$live/README.md"
deploy; ok "local edits block the deploy and survive" '[ $rc = 1 ] && [ "$(head)" = "$was" ] && tail -1 "$live/README.md" | grep -q mine'
git -C "$live" commit -qam mine; was=$(head)
deploy; ok "a diverged main blocks the deploy" '[ $rc = 1 ] && [ "$(head)" = "$was" ]'
git -C "$live" reset -q --hard HEAD~
git -C "$live" checkout -q -b other
deploy; ok "another branch blocks the deploy" '[ $rc = 1 ] && [ -z "$calls" ]'
git -C "$live" checkout -q main
deploy; ok "a clean main deploys again" '[ $rc = 0 ] && [ "$(head)" = "$(tip)" ]'

units=$t/config/systemd/user
cp paper-bot.service "$units/"; echo "# mine" | cat morning-paper.timer - > "$units/morning-paper.timer"
echo "# x" >> paper-bot.service; echo "# x" >> morning-paper.timer; push units
deploy; ok "an unedited unit is updated, an edited one stays" \
  '[ $rc = 0 ] && grep -q daemon-reload <<<"$calls" && bot && cmp -s paper-bot.service "$units/paper-bot.service" && grep -q "# mine" "$units/morning-paper.timer"'

echo "# a" >> paper-bot.service; push "unit a"; echo 'restart paper-bot' > "$CALLS.fail"; deploy; rm "$CALLS.fail"
echo "# b" >> paper-bot.service; push "unit b"
deploy; ok "a unit is updated again after a failed deploy" '[ $rc = 0 ] && cmp -s paper-bot.service "$units/paper-bot.service"'
echo "# x" >> compose.yml; push "bad compose"; echo 'compose up' > "$CALLS.fail"; deploy; rm "$CALLS.fail"
git revert --no-edit HEAD >/dev/null; git push -q origin HEAD:main
deploy; ok "a revert after a failed deploy restarts again" '[ $rc = 0 ] && compose'

git -C "$live" reset -q --hard HEAD~3; echo 'compose up' > "$CALLS.fail"
deploy; ok "a checkout moved back by hand restarts everything" '[ $rc = 1 ] && bot && compose'
rm "$CALLS.fail"
deploy; ok "and that is retried too" '[ $rc = 0 ] && compose'

echo "from fetch import NOPE" >> bot.py; push "bad import"; echo 'is-active' > "$CALLS.fail"; rm -f "$t/sent"
deploy; ok "a bot.py that cannot start still sends a message" '[ $rc = 1 ] && [ -s "$t/sent" ]'
rm "$CALLS.fail"; git revert --no-edit HEAD >/dev/null; git push -q origin HEAD:main; : > "$CALLS.enabled"
deploy; ok "no answer from systemd is a failure" '[ $rc = 1 ]'
echo disabled > "$CALLS.enabled"
deploy; ok "a disabled bot is not restarted" '[ $rc = 0 ] && ! bot'
echo enabled > "$CALLS.enabled"

printf '#!/bin/bash\ncat > "%s/hook"; [ ! -e "%s/hookfail" ]\n' "$t" "$t" > "$live/deploy.local.sh"; chmod +x "$live/deploy.local.sh"
echo "# x" >> feeds.py; push feeds; touch "$t/hookfail"
deploy; ok "a failed local hook is not recorded" '[ $rc = 1 ] && [ "$(cat "$live/data/deployed")" != "$(tip)" ]'
rm "$t/hookfail"
deploy; ok "the local hook is retried with the same files" '[ $rc = 0 ] && [ "$(cat "$t/hook")" = feeds.py ]'
ok "my own files survive everything" '[ "$(cd "$live"; cat my-prompt.txt config.json data/queue.txt www/x untracked.bak | sort -u)" = mine ] && cmp -s "$live/.env" "$t/env"'

grep -q '^# The EPUB build' run.sh || { echo "FAIL: the marker that ends the lock part of run.sh is gone"; exit 1; }
mkdir -p "$t/run/data"; sed '/^# The EPUB build/,$d' run.sh > "$t/run/run.sh"; echo 'echo locked' >> "$t/run/run.sh"
chmod +x "$t/run/run.sh"; echo PAPER_URL=x > "$t/run/.env"
exec 7>"$t/run/data/.lock"; flock 7
"$t/run/run.sh" > "$t/out" 7>&- & pid=$!
sleep 0.5; echo 'echo "new version"' > "$t/run/new"; cat "$t/run/run.sh" "$t/run/new" > "$t/run/r2"; chmod +x "$t/run/r2"; mv "$t/run/r2" "$t/run/run.sh"
exec 7>&-; wait $pid; rc=0
ok "a paper run waits for a deploy, then uses the new files" 'grep -q "new version" "$t/out"'
echo "all passed"
