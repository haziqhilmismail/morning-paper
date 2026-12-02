#!/bin/bash
# speech.timer runs this script: the transcripts for the Interests topics (speech.py).
set -euo pipefail
cd "$(dirname "$0")"
set -a; . ./.env; set +a
[ "${INSTAGRAM_SPEECH:-}" = on ] || exit 0
mkdir -p -m 700 "$HOME/paper-speech"
# No build context: the image copies no files, and the folder has private data.
docker build -q -t paper-speech - < speech.Dockerfile >/dev/null
# The audio comes from strangers, so it is decoded in a container that sees only the speech folder.
exec docker run --rm --user "$(id -u):$(id -g)" --memory 3g --cpus 4 -e INSTAGRAM_SPEECH -e SPEECH_FOLDER=/speech \
  -v "$HOME/paper-speech:/speech" -v "$PWD/speech.py:/app/speech.py:ro" -v "$PWD/shares.py:/app/shares.py:ro" \
  paper-speech python /app/speech.py
