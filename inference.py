"""One isolated, reusable CPU process per recognizer.

The server sends only paths and parameters to a worker. Scores stay in the job's
own directory. A crashed, cancelled or timed-out worker is discarded, never
replayed (a Whisper request could be billable).
"""

import argparse
import contextlib
import logging
import multiprocessing
import os
import signal
import threading
import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from functools import lru_cache

from online_whisper import OnlineWhisperError, whisper_provider
from resources_cpu import current_budget

LOG = logging.getLogger(__name__)


class Cancelled(Exception):
    pass


def _perform(name, threads, args):
    from model_worker import prepare_model, process

    if args is None:
        prepare_model(name, threads)
        return
    with args.output.with_suffix('.log').open('w') as stream:
        with contextlib.redirect_stderr(stream), contextlib.redirect_stdout(stream):
            try:
                process(args, threads)
            except Exception:
                traceback.print_exc()
                raise


def _worker(connection, name, threads):
    # Give Python (including multiprocessing's semaphore finalizers) a chance
    # to exit cleanly. The parent still kills an unresponsive native call.
    def terminate(signum, frame):
        raise SystemExit(0)

    signal.signal(signal.SIGTERM, terminate)
    os.environ['OMP_NUM_THREADS'] = str(threads)
    os.environ['MKL_NUM_THREADS'] = str(threads)
    os.environ.setdefault('OMP_WAIT_POLICY', 'PASSIVE')
    os.environ['NUMBA_NUM_THREADS'] = str(threads)
    # Model processes never need server logins, session keys or unrelated API keys.
    for key in ('APP_USERNAME', 'APP_PASSWORD', 'APP_SECRET_KEY'):
        os.environ.pop(key, None)
    if name != 'whisper' or whisper_provider() != 'openai':
        os.environ.pop('OPENAI_API_KEY', None)
    try:
        while True:
            args = connection.recv()
            try:
                _perform(name, threads, args)
            except OnlineWhisperError as exc:
                connection.send_bytes(str(exc).encode())
                return
            except (MemoryError, OSError) as exc:
                message = 'No hi ha prou memòria o espai al servidor. Prova un fragment més curt.'
                if isinstance(exc, OSError) and exc.errno not in (12, 28):
                    message = (
                        'No s’han pogut llegir els models o desar els resultats. Revisa la instal·lació.'
                    )
                connection.send_bytes(message.encode())
                return
            except Exception:
                connection.send_bytes(
                    'Ha fallat el reconeixement. Prova un fragment més curt o revisa els models del servidor.'.encode()
                )
                return
            finally:
                del args
            connection.send_bytes(b'')
    except (OSError, EOFError):
        pass
    finally:
        connection.close()


class Worker:
    def __init__(self, name, threads, keepalive, target=_worker):
        self.name = name
        self.threads = threads
        self.keepalive = keepalive
        self.target = target
        self.lock = threading.Lock()
        self.process = self.channel = self.timer = None

    def _start(self):
        context = multiprocessing.get_context('spawn')
        self.channel, peer = context.Pipe()
        child = context.Process(
            target=self.target,
            args=(peer, self.name, self.threads),
            daemon=True,
            name='fonetica-' + self.name,
        )
        try:
            child.start()
            self.process = child
        finally:
            peer.close()

    def _stop(self, *, graceful=False):
        if self.timer:
            self.timer.cancel()
            self.timer = None
        if self.channel:
            self.channel.close()
            self.channel = None
        if self.process:
            if graceful:
                self.process.join(3)
            if self.process.is_alive():
                self.process.terminate()
            self.process.join(2)
            if self.process.is_alive():
                self.process.kill()
                self.process.join()
            self.process.close()
            self.process = None

    def close(self):
        with self.lock:
            self._stop(graceful=True)

    def _expire(self):
        with self.lock:
            if self.timer is threading.current_thread():
                self._stop(graceful=True)

    def run(self, args, cancelled, timeout, progress=None):
        with self.lock:
            if cancelled():
                raise Cancelled()
            if self.timer:
                self.timer.cancel()
                self.timer = None
            try:
                if not self.process or not self.process.is_alive():
                    self._stop()
                    self._start()
                self.channel.send(args)
                deadline = time.monotonic() + timeout
                while not self.channel.poll(0.15):
                    if cancelled():
                        raise Cancelled()
                    if time.monotonic() >= deadline:
                        # A long recording may take hours, but one stalled
                        # window must not hold up the whole queue for hours.
                        if progress is not None:
                            try:
                                idle = max(0, time.time() - progress.stat().st_mtime)
                            except OSError:
                                idle = timeout
                            if idle < timeout:
                                deadline = time.monotonic() + timeout - idle
                                continue
                        raise TimeoutError(
                            'El model ha excedit el temps de processament. Prova un fragment més curt.'
                        )
                error = self.channel.recv_bytes(4096).decode()
                if error:
                    raise RuntimeError(error)
            except (EOFError, ConnectionError):
                self._stop()
                raise RuntimeError(
                    'El procés s’ha aturat inesperadament. Comprova la memòria del servidor o activa CPU_MODE=serial.'
                ) from None
            except BaseException:
                self._stop()
                raise
            if self.keepalive:
                self.timer = threading.Timer(self.keepalive, self._expire)
                self.timer.daemon = True
                self.timer.start()
            else:
                self._stop(graceful=True)


class Recognizers:
    def __init__(self):
        self.closing = threading.Event()
        self.budget = current_budget()
        self.online = whisper_provider() == 'openai'
        self.workers = {
            name: Worker(name, threads, 0 if self.online and name == 'whisper' else self.budget.keepalive)
            for name, threads in self.budget.threads.items()
        }

    def run(self, model, language, audio, windows, progress, output, total, cancelled):
        args = argparse.Namespace(
            model=model, language=language, audio=audio, windows=windows, progress=progress, output=output
        )
        self.workers[model].run(
            args,
            lambda: self.closing.is_set() or cancelled(),
            timeout=900,
            progress=progress if total > 1 else None,
        )

    def warmup(self):
        if not self.budget.keepalive:
            return

        def warm(name):
            if name == 'whisper' and self.online:
                return
            try:
                self.workers[name].run(None, self.closing.is_set, 240)
            except Cancelled:
                pass
            except Exception as exc:
                # A warm-up failure must not block a later explicit request.
                LOG.warning('No s’ha pogut precarregar %s: %s', name, exc)

        with ThreadPoolExecutor(max_workers=2 if self.budget.parallel else 1) as pool:
            list(pool.map(warm, self.workers))

    def close(self):
        self.closing.set()
        for worker in self.workers.values():
            worker.close()


@lru_cache(maxsize=1)
def recognizers():
    return Recognizers()
