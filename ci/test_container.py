"""Run the complete unit suite in a clean image without downloading model weights."""
import hashlib
import subprocess
import sys
import urllib.request
from pathlib import Path

ROOT_PATH = Path('/app') if Path('/app/settings.py').exists() else Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT_PATH))
from settings import MODELS, ROOT, XEUS_REVISION

DECODER = 'pxeus/recipe/phone_recognition/greedy_ctc_strategy.py'
DECODER_SHA256 = 'e7aa4c2849b9c02e6f3fda399970a37a6ff0a2e4906171b6a0d52015d9f67c6c'


def main():
    url = f'https://huggingface.co/changelinglab/PhoneticXeus/resolve/{XEUS_REVISION}/{DECODER}'
    with urllib.request.urlopen(url, timeout=60) as response:
        source = response.read(100_001)
    if hashlib.sha256(source).hexdigest() != DECODER_SHA256:
        raise RuntimeError('The pinned official decoder failed its integrity check.')
    target = MODELS / 'phoneticxeus' / DECODER
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_bytes(source)
    # This file is fetched inside the disposable test container, never added to
    # the built image or Git history. It provides the official CTC reference.
    subprocess.run([sys.executable, '-m', 'unittest', 'discover', '-s', str(ROOT), '-p', 'test_*.py', '-v'], check=True, cwd=ROOT)


if __name__ == '__main__':
    main()
