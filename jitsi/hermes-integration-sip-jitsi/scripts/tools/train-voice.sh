#!/usr/bin/env bash
# Train a Piper VITS voice from the Jitsi corpus.
#   ./train-voice.sh <voice-name> <epochs> <base-ckpt>
# e.g. ./train-voice.sh chris-v1 45 /home/chrismok/src/piper/checkpoints/lessac-medium-base.ckpt
set -euo pipefail

VOICE="${1:?voice name, e.g. chris-v1}"
EPOCHS="${2:-45}"
BASE="${3:-/home/chrismok/src/piper/checkpoints/lessac-medium-base.ckpt}"

DATA="${HOME}/jitsi-corpus/export"
OUT="${HOME}/piper-voices/${VOICE}"
VENV="/home/chrismok/piper-tts-training/venv"

[ -f "${DATA}/metadata.csv" ] || { echo "no dataset: run sip_bot.py corpus-export first" >&2; exit 1; }
[ -f "${BASE}" ] || { echo "base checkpoint missing: ${BASE}" >&2; exit 1; }

mkdir -p "${OUT}"
if [ ! -f "${OUT}/en_US-lessac-medium.onnx.json" ]; then
  curl -sL -o "${OUT}/en_US-lessac-medium.onnx.json" \
    https://huggingface.co/rhasspy/piper-voices/resolve/main/en/en_US/lessac/medium/en_US-lessac-medium.onnx.json
fi

# ~115 s/epoch on this box at 132 takes (i7-8700K, CPU only, no CUDA)
echo "training ${VOICE} for ${EPOCHS} epochs (~$((EPOCHS * 115 / 60)) min)"
cd "${OUT}"
"${VENV}/bin/python" -m piper.train fit \
  --data.voice_name "en_US-${VOICE}-medium" \
  --data.csv_path "${DATA}/metadata.csv" \
  --data.audio_dir "${DATA}/wavs" \
  --model.sample_rate 22050 \
  --data.espeak_voice en-us \
  --data.cache_dir "${OUT}/cache" \
  --data.config_path "${OUT}/en_US-lessac-medium.onnx.json" \
  --data.batch_size 8 \
  --model.warmstart_ckpt "${BASE}" \
  --trainer.max_epochs "${EPOCHS}"

BEST=$(ls -t lightning_logs/*/checkpoints/epoch=*-val_mel=*.ckpt | head -1)
"${VENV}/bin/python" -m piper.train.export_onnx \
  --checkpoint "${BEST}" \
  --output-file "${OUT}/en_US-${VOICE}-medium.onnx"
cp "${OUT}/en_US-lessac-medium.onnx.json" "${OUT}/en_US-${VOICE}-medium.onnx.json"
echo "exported: ${OUT}/en_US-${VOICE}-medium.onnx  (from ${BEST})"
echo "listen:  echo 'test line' | ~/src/jitsi-hermes-bot/brain/venv/bin/piper \\"
echo "           -m ${OUT}/en_US-${VOICE}-medium.onnx -c ${OUT}/en_US-${VOICE}-medium.onnx.json -f /tmp/t.wav"
echo "install: cp ${OUT}/en_US-${VOICE}-medium.onnx* ~/src/jitsi-hermes-bot/brain/voices/"
