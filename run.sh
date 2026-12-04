#!/bin/bash
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
export TZ="${PAPER_TZ:-UTC}"
# The day of this run: articles stored on it can be picked again. It stays the same past midnight.
export PAPER_DAY=$(date +%F)
: "${PAPER_URL:?set PAPER_URL in .env}"
exec 9>data/.lock
# deploy.sh holds this lock for a moment while it changes files, so wait, then start the new run.sh.
flock -n 9 || {
  flock -w 20 9 || { echo "already running"; exit 0; }
  exec ./run.sh
}

# The EPUB build comes from jstriblet/kobo-morning-paper (MIT), at the commit this was tested with.
if [ ! -d upstream ]; then
  rm -rf upstream.tmp
  git clone -q https://github.com/jstriblet/kobo-morning-paper upstream.tmp
  mv upstream.tmp upstream
fi
git -C upstream checkout -q eef60f736a827b4a49245299928b862e92552513

docker build -q -t morning-paper . >/dev/null

# Docker would make a missing file as a folder.
for f in sections.txt essays.txt; do [ -f "$f" ] || cp "$f.example" "$f"; done

# frontpage.py runs the upstream build with a text front page in place of the image one. It compares
# with the newest edition to know which articles are new. Docker makes a missing bind-mount folder as root.
mkdir -p www/editions
py() {
  docker run --rm --memory 1g --user "$(id -u):$(id -g)" \
    -v "$PWD/upstream:/app:ro" -v "$PWD/data:/data" -v "$PWD/config.json:/config.json:ro" \
    -v "$PWD/frontpage.py:/frontpage.py:ro" -v "$PWD/rules.py:/rules.py:ro" -v "$PWD/fetch.py:/fetch.py:ro" \
    -v "$PWD/footer.py:/footer.py:ro" -v "$PWD/comments.py:/comments.py:ro" -v "$PWD/week.py:/week.py:ro" -v "$PWD/picked.py:/picked.py:ro" -v "$PWD/khutbah.py:/khutbah.py:ro" \
    -v "$PWD/jais-intermediate.pem:/jais-intermediate.pem:ro" -v "$PWD/sections.txt:/sections.txt:ro" -v "$PWD/www/editions:/editions:ro" \
    -e KOBO_PAPER_CONFIG=/config.json -e TZ -e PAPER_DAY morning-paper python "$@"
}

: > data/spares.txt
: > data/missing.txt
python3 feeds.py || echo "some feeds failed"
./curate.sh || echo "curation failed or had only repeats; building from the existing queue"
# On a Friday the Islam article is the JAIS khutbah, after the curation so that it replaces any Islam pick.
py /khutbah.py || echo "no khutbah"

# A pick that fails its fetch gets one more Claude call. It stays in the queue until that gives an article, so after
# any problem here the build fetches it again and takes a spare.
py /frontpage.py check || echo "picks not checked before the build"
# systemd stops the run at 45 minutes. A call that starts in the first 25 ends by 34, so the build has 11.
if [ -s data/missing.txt ] && [ "$SECONDS" -lt 1500 ]; then
  ./curate.sh retry || echo "retry failed"
fi

# After the curation, for the newest taps. A failure leaves the file of an earlier day, which hides nothing.
python3 hidden.py || echo "no articles hidden"

rc=0; py /frontpage.py || rc=$?
# Upstream clears the queue only when Calibre is on. Every URL is now stored or logged as failed.
: > data/queue.txt
[ "$rc" -eq 0 ] || exit "$rc"
# One file per edition, so News Downloader sees each edition as new.
day=$PAPER_DAY
no=$(cat data/edition.txt)
name="morning-paper-$day-no$no"
cp data/cover.jpg "www/editions/.$name.jpg"; mv "www/editions/.$name.jpg" "www/editions/$name.jpg"
# From here on, the articles in this edition are no longer new.
cp data/read-later.epub "www/editions/.$name.epub"; mv "www/editions/.$name.epub" "www/editions/$name.epub"
# Keep the 7 newest editions on the server; the reader keeps its own copies.
ls -1 www/editions/*.epub | sort -V -r | tail -n +8 | sed 's/\.epub$//' | while read -r old; do rm -f "$old.epub" "$old.jpg"; done
# News Downloader saves a feed link that returns an EPUB as a book, and it needs full URLs.
{
  echo '<?xml version="1.0" encoding="UTF-8"?>'
  echo "<rss version=\"2.0\"><channel><title>Morning Paper</title><link>$PAPER_URL/read/</link><description>Morning Paper editions</description>"
  for f in $(ls -1 www/editions/*.epub | sort -V -r); do
    n=$(basename "$f" .epub); d=${n#morning-paper-}; d=${d%-no*}; e=${n##*-no}
    echo "<item><title>Morning Paper $d No. $e</title><link>$PAPER_URL/editions/$n.epub</link><guid>$n</guid><pubDate>$(date -u -R -r "$f")</pubDate></item>"
  done
  echo '</channel></rss>'
} > www/feeds/.paper.xml
mv www/feeds/.paper.xml www/feeds/paper.xml
python3 reader.py
echo "published $(date -Is)"
