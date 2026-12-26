"""Start the UI immediately while a separate installer verifies model weights."""

import json
import os
import subprocess
import sys
import threading
import time

from download_models import installed
from settings import ROOT, RUNTIME


class ModelSetup:
    def __init__(self):
        self.pending = os.getenv('FONETICA_SETUP_MODELS') == '1'
        self.retry_at = 0
        self.progress = RUNTIME / 'descarrega.json'

    def status(self):
        if not self.pending:
            return {}
        delay = max(0, round(self.retry_at - time.monotonic()))
        info = {}
        if delay:
            message = f'No s’han pogut preparar els models. Revisa la connexió i l’espai del servidor. Nou intent d’aquí a {delay} s.'
        else:
            message = 'Preparant els models al servidor. Ja pots carregar l’àudio i triar el fragment.'
            try:
                progress = json.loads(self.progress.read_bytes())
                label = 'PhoneticXeus' if progress['file'] == 'model.safetensors' else 'Whisper'
                received, size = int(progress['received']), int(progress['size'])
                if size > 1_000_000 and 0 <= received <= size:
                    info = {'name': label, 'received': received, 'size': size}
                    message = f'Descarregant {label} · {int(100 * received / size)} %. Ja pots triar l’àudio.'
            except (OSError, KeyError, TypeError, ValueError):
                pass
        return {'ready': False, 'ready_reason': message, 'setup': info, 'retry_after': delay}

    def start(self, stop, engine):
        if self.pending:
            RUNTIME.mkdir(parents=True, exist_ok=True)
            self.progress.unlink(missing_ok=True)

        def prepare():
            attempt = 0
            while self.pending and not stop.is_set():
                env = dict(os.environ, FONETICA_SETUP_PROGRESS=str(self.progress))
                # Only the model name is needed to configure a remote provider.
                for key in ('APP_PASSWORD', 'APP_SECRET_KEY', 'APP_USERNAME', 'OPENAI_API_KEY'):
                    env.pop(key, None)
                try:
                    self.progress.unlink(missing_ok=True)
                    with subprocess.Popen(
                        [sys.executable, str(ROOT / 'download_models.py')], env=env, cwd=ROOT
                    ) as job:
                        while job.poll() is None:
                            if stop.wait(0.25):
                                job.terminate()
                                try:
                                    job.wait(timeout=3)
                                except subprocess.TimeoutExpired:
                                    job.kill()
                                return
                    if job.returncode == 0 and installed():
                        self.pending = False
                        break
                except OSError:
                    pass
                attempt += 1
                delay = min(300, 10 * 2 ** min(attempt, 5))
                self.retry_at = time.monotonic() + delay
                stop.wait(delay)
            if attempt or self.progress.is_file():
                self.progress.unlink(missing_ok=True)
            if not stop.is_set() and os.getenv('MODEL_PRELOAD') == '1':
                engine.warmup()

        thread = threading.Thread(target=prepare, name='model-setup', daemon=True)
        thread.start()
        return thread
