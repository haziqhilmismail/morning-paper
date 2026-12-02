# The image of speech.sh: yt-dlp for the audio and faster-whisper for the speech, with the model inside.
# faster-whisper decodes the audio with PyAV, so no ffmpeg is needed. Remove it all with `docker rmi paper-speech`.
FROM python:3.12-slim
# av 16 and newer break the audio decode of faster-whisper 1.2.1.
RUN pip install --no-cache-dir "faster-whisper==1.2.1" "av==15.1.0" "ctranslate2==4.9.1" "yt-dlp==2026.11.23"
ENV HF_HOME=/opt/model
RUN python -c 'from faster_whisper import WhisperModel; WhisperModel("small", device="cpu", compute_type="int8")' \
    && chmod -R a+rX /opt/model
# No requests to Hugging Face when it runs.
ENV HF_HUB_OFFLINE=1 HOME=/tmp
WORKDIR /tmp
