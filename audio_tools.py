"""Bounded-memory waveform previews and contiguous inference windows."""
import audioop
import json
import math
import re
import subprocess
from pathlib import Path


def probe(path):
    proc = subprocess.run(['ffprobe', '-v', 'error', '-show_entries', 'format=duration:stream=codec_type,sample_rate,channels', '-of', 'json', str(path)], capture_output=True, text=True, timeout=40)
    if proc.returncode: raise ValueError('No s’ha pogut llegir l’àudio. Prova un altre format.')
    info = json.loads(proc.stdout)
    seconds = float(info.get('format', {}).get('duration', 0))
    if not math.isfinite(seconds) or seconds < .1 or not any(s.get('codec_type') == 'audio' for s in info.get('streams', [])):
        raise ValueError('El fitxer no conté un àudio amb una durada vàlida.')
    return seconds, info


def peaks(path, start=0, end=None, bins=1600):
    if end is None: end = probe(path)[0]
    start, end, bins = float(start), float(end), min(2400, max(100, int(bins)))
    if not all(math.isfinite(v) for v in [start,end]) or start < 0 or end <= start:
        raise ValueError('Interval de forma d’ona no vàlid.')
    # Preview downsampling is ONLY for display, never model input.
    window = max(1, math.ceil((end-start)*8000/bins))
    command=['ffmpeg','-nostdin','-v','error','-ss',str(start),'-i',str(path),'-t',str(end-start),'-map','0:a:0','-ac','1','-ar','8000','-f','s16le','pipe:1']
    process=subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    values=[]
    try:
        while True:
            block=process.stdout.read(window*2)
            if not block:break
            if len(block)%2:block=block[:-1]
            values.append(round(audioop.max(block,2)/32768,5))
        if process.wait(timeout=30):raise ValueError('No s’han pogut dibuixar les ones.')
    finally:
        process.stdout.close()
        if process.poll() is None:process.kill();process.wait()
    return {'peaks':values,'start':start,'end':end,'duration':end-start}


def inference_windows(path, duration, target=20., maximum=28.):
    """Prefer silence midpoints, with no gaps/overlaps or discarded audio."""
    if duration <= maximum:return [{'start':0.,'end':duration}]
    proc=subprocess.run(['ffmpeg','-nostdin','-hide_banner','-i',str(path),'-af','silencedetect=noise=-35dB:d=0.25','-f','null','-'],capture_output=True,text=True,timeout=max(120,duration))
    pauses=[];begin=None
    for line in proc.stderr.splitlines():
        found=re.search(r'silence_start: ([\d.]+)',line)
        if found:begin=float(found[1])
        found=re.search(r'silence_end: ([\d.]+)',line)
        if found and begin is not None:pauses.append((begin+float(found[1]))/2);begin=None
    windows=[];start=0.
    while duration-start > maximum:
        options=[p for p in pauses if start+10 <= p <= start+maximum]
        stop=min(options,key=lambda p:abs(p-start-target)) if options else start+target
        stop=round(stop*16000)/16000
        windows.append({'start':start,'end':stop});start=stop
    windows.append({'start':start,'end':duration})
    return windows
