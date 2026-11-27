#!/bin/bash
# CPU-adapted setup for Piper VITS fine-tuning on zeppo (Debian 13, no NVIDIA).
# Mirrors setup.sh but installs the CPU torch wheels (no CUDA) and skips apt
# (deps already present except libespeak-ng-dev, installed separately).
set -e
WORKDIR="${WORKDIR:-$HOME/piper-tts-training}"
mkdir -p "$WORKDIR"

echo "== clone piper1-gpl =="
rm -rf "$WORKDIR/piper1-gpl"
git clone --depth 1 https://github.com/OHF-Voice/piper1-gpl.git "$WORKDIR/piper1-gpl"

echo "== venv + CPU torch (2.5.1, <2.6 avoids resume load breakage) =="
python3 -m venv "$WORKDIR/venv"
source "$WORKDIR/venv/bin/activate"
pip install -q -U pip wheel setuptools
pip install -q 'torch==2.5.1' \
    --index-url https://download.pytorch.org/whl/cpu

cd "$WORKDIR/piper1-gpl"
echo "== build wheel once to COMPILE espeakbridge.so (editable install won't) =="
pip install -q '.[train]' --no-deps --force-reinstall
SO=$(find "$WORKDIR/venv" -name 'espeakbridge*.so' | head -1)
cp "$SO" /tmp/espeakbridge.so
echo "   stashed $SO"

echo "== editable install WITH deps (restores piper.train + pulls onnxruntime/lightning/etc) =="
pip install -q -e '.[train]'
cp /tmp/espeakbridge.so src/piper/espeakbridge.so

echo "== monotonic_align + dataset deps (datasets<4 avoids torchcodec) =="
# cython must be installed explicitly: the --no-deps wheel/edit dance above skips
# dependencies, and build_monotonic_align.sh needs `cythonize` (and ninja).
pip install -q 'cython>=3,<4' ninja
bash build_monotonic_align.sh
pip install -q 'datasets<4.0' librosa soundfile tqdm

echo "== verify =="
python - <<'PY'
import torch
from piper import espeakbridge          # noqa: F401
import piper.train.vits.lightning       # noqa: F401
from piper.train.vits import monotonic_align  # noqa: F401
print("OK | torch", torch.__version__, "| cuda", torch.cuda.is_available())
PY
echo "== setup complete =="
