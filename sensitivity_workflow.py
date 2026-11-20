"""One-time score preparation for legacy sessions; never overwrite original ASR."""
import datetime as dt
import os
import subprocess
import sys
from settings import RESULTS,ROOT
from compare import load,save,update_record,digest
from sensitivity import load_data,atomic_json


def prepare_sensitivity(job_id):
    folder=RESULTS/job_id
    def stage(value):
        def update(record):record['sensitivity_preparation']={'status':'running','stage':value,'owner_pid':os.getpid()}
        return update_record(job_id,update)
    record=stage('Preparant les puntuacions de PhoneticXeus')
    try:
        audio=folder/'compartit.wav'
        if digest(audio)!=record['audio']['sha256']:raise ValueError('L’àudio guardat no coincideix amb el de la sessió original.')
        windows=record.get('windows')
        if not windows:
            chunks=record.get('models',{}).get('phoneticxeus',{}).get('chunks',[])
            offsets=[part.get('offset_seconds',0.) for part in chunks] if chunks else [0.]
            windows=[{'start':start,'end':offsets[i+1] if i+1<len(offsets) else record['audio']['duration_seconds']} for i,start in enumerate(offsets)]
        window_path=folder/'finestres-sensibilitat.json';save(window_path,windows)
        output=folder/'phoneticxeus-sensitivity.json'
        with (folder/'sensibilitat.log').open('w') as log:
            process=subprocess.run([sys.executable,str(ROOT/'model_worker.py'),'--model','phoneticxeus','--language',record.get('metadata',{}).get('language','ca'),'--audio',str(audio),'--windows',str(window_path),'--progress',str(folder/'progres-sensibilitat.json'),'--output',str(output)],stdout=log,stderr=subprocess.STDOUT,timeout=max(900,len(windows)*900),cwd=ROOT)
        if process.returncode:raise RuntimeError('No s’han pogut preparar els perfils. Consulta el registre de la sessió.')
        latest=load(folder/'resultat.json')
        data=load_data(folder,latest)
        if not data:raise RuntimeError('Les puntuacions guardades no corresponen a aquest àudio.')
        # A one-time rerun is supplementary evidence, never a replacement of
        # original phoneticxeus.json, original reading, or professional edits.
        data=dict(data);data['baseline_matches_original']=data['profiles']['standard']['ipa']==latest['models']['phoneticxeus']['ipa']
        atomic_json(folder/'sensibilitat.json',data)
        def completed(current):
            current['sensitivity']={'schema':1,'available':True,'file':'sensibilitat.json','cache_manifest':'sensitivity-cache/manifest.json'}
            current['sensitivity_preparation']={'status':'completed','finished_at':dt.datetime.now(dt.timezone.utc).isoformat()}
        update_record(job_id,completed)
    except Exception as error:
        def failed(current):current['sensitivity_preparation']={'status':'failed','error':str(error)}
        update_record(job_id,failed)
