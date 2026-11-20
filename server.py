"""Flask/Waitress interface; model inference runs in separate processes."""
import argparse
import base64
import concurrent.futures
import csv
import io
import json
import os
import re
import math
import shutil
import uuid
import mimetypes
import subprocess
import tempfile
import urllib.parse
import webbrowser
import hmac
import secrets
import threading
import time
import datetime as dt
from pathlib import Path
from flask import Flask, Response, request, session, g, current_app, redirect, render_template_string, send_file

from compare import create_job, run_job, load, save,record_lock
from settings import ROOT, RESULTS, MODELS, MAX_UPLOAD_BYTES, SOURCES, APP_MODE, DATA, WHISPER_MODEL
from orthography import build_reading
from audio_tools import probe, peaks
from sensitivity import summary as sensitivity_summary,load_data,PROFILES
from sensitivity_workflow import prepare_sensitivity
from deployment import SessionStore, canonical_origin, password_fingerprint, owner_digest, secret_key
from online_whisper import whisper_provider, online_configuration, OnlineWhisperError

POOL = concurrent.futures.ThreadPoolExecutor(max_workers=1)
JOB_ID = re.compile(r'^[0-9]{8}-[0-9]{6}-[a-f0-9]{6}$')
REVIEW_KEYS = ['produced_ipa', 'known_errors', 'allosaurus_notes', 'phoneticxeus_notes', 'conclusion']
ADMISSION = threading.RLock()
UPLOADS = threading.BoundedSemaphore(2)


def stt_ready():
    if whisper_provider() == 'openai':
        try:
            online_configuration()
            return True
        except OnlineWhisperError:
            return False
    return (MODELS / 'whisper' / (WHISPER_MODEL+'.pt')).exists()


def processing_readiness():
    missing=[]
    if not (MODELS/'phoneticxeus'/'model.safetensors').exists():missing.append('PhoneticXeus')
    if whisper_provider()=='local' and not stt_ready():missing.append('Whisper local ('+WHISPER_MODEL+')')
    if missing:
        return {'ready':False,'missing_models':missing,'ready_reason':'Falten models al servidor: '+', '.join(missing)+'. Cal acabar de preparar-los abans de processar.'}
    if not stt_ready():
        return {'ready':False,'missing_models':[],'ready_reason':'Cal revisar la configuració del STT en línia al servidor.'}
    return {'ready':True,'missing_models':[],'ready_reason':''}


def store():
    return current_app.config['SESSION_STORE']


def presentation(record):
    """Keep large raw predictions in the export, out of the interactive browser."""
    result={key:value for key,value in record.items() if key not in ['model_manifest','models','reading','windows']}
    result['models']={name:{key:value for key,value in model.items() if key in ['status','text','ipa','words','error','inference_seconds']} for name,model in record.get('models',{}).items()}
    if record.get('reading'):
        reading=record['reading'];result['reading']={key:value for key,value in reading.items() if key!='words'}
        result['reading']['words']=[dict(word,units=[{key:value for key,value in unit.items() if key not in ['events','canonical']} for unit in word['units']]) for word in reading['words']]
    result['sensitivity']=sensitivity_summary(RESULTS/record['id'],record)
    if result['sensitivity'].get('status') in ['queued','running']:
        path=RESULTS/record['id']/'progres-sensibilitat.json'
        if path.exists():result['sensitivity']['progress']=load(path)
    return result


class Handler:
    def enqueue(self, function, job_id):
        policy=store();owner=g.owner
        policy.acquire(owner)
        try:
            future=POOL.submit(function,job_id)
        except BaseException:
            policy.release(owner)
            raise
        def completed(result):
            with policy.lock:
                policy.touch(owner)
                policy.release(owner)
        future.add_done_callback(completed)
        return future

    @property
    def path(self):
        return request.full_path

    @property
    def headers(self):
        return request.headers

    @property
    def rfile(self):
        return request.stream

    def reply(self, data, content_type='application/json; charset=utf-8', status=200):
        if not isinstance(data, bytes):
            data = json.dumps(data, ensure_ascii=False).encode()
        return Response(data, status=status, content_type=content_type)

    def fail(self, message, status=400):
        return self.reply({'error': message}, status=status)

    def parsed_path(self):
        parsed = urllib.parse.urlsplit(self.path)
        return parsed.path, urllib.parse.parse_qs(parsed.query)

    def source(self, source_id):
        if not re.fullmatch(r'[a-f0-9]{32}', source_id):raise ValueError('Àudio no vàlid.')
        folder=SOURCES/source_id
        if not store().owns(folder,g.owner):raise ValueError('No s’ha trobat aquest àudio.')
        return folder, load(folder/'source.json')

    def register_source(self, path, name, folder=None):
        if folder is None:
            folder=SOURCES/uuid.uuid4().hex;folder.mkdir(parents=True)
            target=folder/('original'+path.suffix)
            try:os.link(path,target)
            except OSError:shutil.copyfile(path,target)
        else:target=path
        store().claim(folder,g.owner)
        duration,info=probe(target)
        view=peaks(target,end=duration)
        record={'id':folder.name,'name':name,'file':target.name,'duration':duration,'info':info,'waveform':view,'bytes':target.stat().st_size,'audio_url':'/api/sources/'+folder.name+'/audio'}
        save(folder/'source.json',record)
        return record

    def media(self, path):
        return send_file(path, conditional=True, etag=False, max_age=0)

    def job_folder(self, job_id):
        if not JOB_ID.fullmatch(job_id):
            raise ValueError('Identificador de prova incorrecte.')
        folder = RESULTS / job_id
        if not (folder / 'resultat.json').exists():
            raise ValueError('No s’ha trobat aquesta prova.')
        if not store().owns(folder,g.owner):raise ValueError('No s’ha trobat aquesta prova.')
        return folder

    def do_GET(self):
        path, query = self.parsed_path()
        try:
            if path == '/':
                return self.reply((ROOT / 'index.html').read_bytes(), 'text/html; charset=utf-8')
            if path in ['/app.js', '/app-state.js', '/style.css', '/reading.js', '/waveform.js','/sensitivity.js']:
                return self.reply((ROOT / path[1:]).read_bytes(), 'application/javascript; charset=utf-8' if path.endswith('.js') else 'text/css; charset=utf-8')
            if path == '/api/status':
                return self.reply({'service': 'prova-fonetica', 'version': 5, 'app_version':'1.0.1',**processing_readiness(), 'max_upload_bytes':MAX_UPLOAD_BYTES,'storage_mode':store().mode,'expires_after_seconds':store().ttl if store().mode=='ephemeral' else None,'whisper_provider':whisper_provider()})
            source_match=re.fullmatch(r'/api/sources/([a-f0-9]{32})(?:/(audio|waveform))?',path)
            if source_match:
                folder,record=self.source(source_match[1])
                if source_match[2]=='audio':return self.media(folder/record['file'])
                if source_match[2]=='waveform':
                    start=float(query.get('start',[0])[0]);end=min(record['duration'],float(query.get('end',[record['duration']])[0]))
                    return self.reply(peaks(folder/record['file'],start,end))
                return self.reply(record)
            if path == '/api/jobs':
                records = []
                for record_path in sorted(RESULTS.glob('*/resultat.json'), reverse=True):
                    if not store().owns(record_path.parent,g.owner):continue
                    record = load(record_path)
                    records.append({k: record.get(k) for k in ['id', 'name', 'status', 'stage', 'created_at', 'metadata']})
                return self.reply(records)
            match = re.fullmatch(r'/api/jobs/([^/]+)(?:/(audio|export|csv|reading-csv|sensitivity-csv|alternatives))?', path)
            if match:
                folder = self.job_folder(match[1])
                record = load(folder / 'resultat.json')
                if match[2] == 'audio':
                    audio = folder / 'compartit.wav'
                    if not audio.exists():
                        return self.fail('L’àudio encara no està preparat.', 404)
                    return self.media(audio)
                if match[2] == 'export':
                    data=load_data(folder,record)
                    if data:return self.reply(dict(record,sensitivity_data=data))
                    return self.reply((folder / 'resultat.json').read_bytes())
                if match[2] in ['alternatives','sensitivity-csv']:
                    data=load_data(folder,record)
                    if not data:return self.fail('Primer cal preparar els perfils d’aquesta sessió.',409)
                    if match[2]=='alternatives':
                        profile=query.get('profile',['standard'])[0];event_id=query.get('event',[''])[0]
                        if profile not in PROFILES:return self.fail('Perfil no vàlid.')
                        event=next((e for e in data['profiles'][profile]['events'] if e['id']==event_id),None)
                        if not event:return self.fail('No s’ha trobat aquest so.',404)
                        reference=next((e for e in data['profiles']['standard']['events'] if e['id']==event.get('reference_event_id')),None)
                        return self.reply({'profile':profile,'profile_label':PROFILES[profile]['label'],'event':event,'reference':reference,'score_note':data['score_note']})
                    buf=io.StringIO();writer=csv.writer(buf)
                    writer.writerow(['perfil','AFI','inici_aproximat','final_aproximat','canvi','emissio_original','alternativa_1','puntuacio_1','alternativa_2','puntuacio_2','alternativa_3','puntuacio_3','biaix_blank'])
                    for profile in data['profiles'].values():
                        for event in profile['events']:
                            alternatives=event['alternatives'];cells=[]
                            for i in range(3):cells.extend([alternatives[i]['phone'],alternatives[i]['score']] if i<len(alternatives) else ['',''])
                            writer.writerow([profile['label'],event['phone'],event['start'],event['end'],event['change'],event.get('reference_event_id'),*cells,profile['blank_bias']])
                        for removed in profile['removed']:
                            writer.writerow([profile['label'],removed['phone'],removed['anchor_seconds'],removed['anchor_seconds'],'omitted',removed['id'],'','','','','','',profile['blank_bias']])
                    return self.reply(('\ufeff'+buf.getvalue()).encode(),'text/csv; charset=utf-8')
                if match[2] == 'reading-csv':
                    buf = io.StringIO(); writer = csv.writer(buf)
                    writer.writerow(['paraula_STT', 'AFI', 'grafia_automatica', 'grafia_revisada', 'perdua_heuristica', 'marcada', 'exigencia', 'inici_aproximat', 'final_aproximat'])
                    view = record.get('reading_view', {})
                    strictness = view.get('strictness', 60)
                    overrides = view.get('overrides', {})
                    for word in record.get('reading', {}).get('words', []):
                        for unit in word['units']:
                            loss = unit['loss']
                            writer.writerow([word['reference'], unit['ipa'], unit['text'], overrides.get(unit['id'], unit['text']), loss, loss > 0 and round(loss*1000) >= (100-strictness)*10, strictness, word['start'], word['end']])
                    return self.reply(('\ufeff'+buf.getvalue()).encode(), 'text/csv; charset=utf-8')
                if match[2] == 'csv':
                    buf = io.StringIO()
                    writer = csv.writer(buf)
                    writer.writerow(['prova', 'model', 'AFI_model', 'estat', 'text_esperat', 'AFI_revisat', 'errors_observats', 'notes_model', 'conclusio'])
                    for name in record.get('models', {}):
                        model = record.get('models', {}).get(name, {})
                        review = record.get('review', {})
                        writer.writerow([record['id'], name, model.get('ipa', ''), model.get('status', ''), record.get('metadata', {}).get('expected_text', ''), review.get('produced_ipa', ''), review.get('known_errors', ''), review.get(name + '_notes', ''), review.get('conclusion', '')])
                    return self.reply(('\ufeff' + buf.getvalue()).encode(), 'text/csv; charset=utf-8')
                if record['status']=='running' and (folder/'progres.json').exists():
                    record['worker_progress']=load(folder/'progres.json')
                return self.reply(presentation(record))
            return self.fail('No s’ha trobat la pàgina.', 404)
        except (ValueError, OSError,subprocess.TimeoutExpired) as error:
            return self.fail(str(error), 404)

    def do_POST(self):
        # Admission checks and enqueueing must be atomic across request threads.
        path=self.parsed_path()[0]
        match=re.match(r'/api/jobs/([0-9]{8}-[0-9]{6}-[a-f0-9]{6})(?:/|$)',path)
        def handle():
            if match:
                with record_lock(match[1]):return self.handle_post()
            return self.handle_post()
        if path=='/api/jobs' or path.endswith('/enrich') or path.endswith('/prepare-sensitivity'):
            with ADMISSION:
                try:store().check_queue(g.owner)
                except ValueError as error:return self.fail(str(error),429)
                return handle()
        return handle()

    def handle_post(self):
        path, query = self.parsed_path()
        try:
            if self.headers.get('X-Prova-Local') != '1':
                return self.fail('Petició local no vàlida.', 403)
            length = int(self.headers.get('Content-Length', '0'))
            if path == '/api/sources':
                if length <= 0 or length > MAX_UPLOAD_BYTES:return self.fail('L’àudio ha de tenir com a màxim 1 GB.',413)
                SOURCES.mkdir(parents=True,exist_ok=True)
                if shutil.disk_usage(SOURCES).free < length+250_000_000:return self.fail('Falta espai al servidor per carregar aquest àudio.',413)
                name=Path(query.get('name',['audio'])[0]).name[:200]
                if not UPLOADS.acquire(blocking=False):return self.fail('Ja hi ha dues càrregues d’àudio en curs. Torna-ho a provar en uns instants.',429)
                try:store().reserve_upload(g.owner,length)
                except BaseException:UPLOADS.release();raise
                folder=SOURCES/uuid.uuid4().hex
                target=folder/('original'+Path(name).suffix.lower()[:12])
                try:
                    folder.mkdir();store().claim(folder,g.owner);(folder/'.uploading').touch()
                    with target.open('wb') as stream:
                        left=length
                        while left:
                            block=self.rfile.read(min(left,1024*1024))
                            if not block:raise ValueError('La càrrega s’ha interromput.')
                            stream.write(block);left-=len(block)
                    return self.reply(self.register_source(target,name,folder),status=201)
                except Exception:
                    if folder.exists():shutil.rmtree(folder)
                    raise
                finally:
                    (folder/'.uploading').unlink(missing_ok=True)
                    store().release_upload(g.owner,length);UPLOADS.release()
            if length <= 0 or length > 36*1024*1024:
                return self.fail('La petició és massa gran.', 413)
            data = json.loads(self.rfile.read(length))
            match=re.fullmatch(r'/api/jobs/([^/]+)/(prepare-sensitivity|sensitivity-view)',path)
            if match:
                folder=self.job_folder(match[1]);record=load(folder/'resultat.json')
                if record['status'] not in ['completed','partial','failed']:return self.fail('Espera que acabi la transcripció.',409)
                if match[2]=='sensitivity-view':
                    if not load_data(folder,record):return self.fail('Primer cal preparar els perfils.',409)
                    profile=data.get('profile','standard');compare=data.get('compare_original',True)
                    if profile not in PROFILES or not isinstance(compare,bool):return self.fail('Configuració de sensibilitat no vàlida.')
                    record['sensitivity_view']={'profile':profile,'compare_original':compare};save(folder/'resultat.json',record)
                    return self.reply({'saved':True,'sensitivity_view':record['sensitivity_view']})
                if load_data(folder,record):return self.reply(presentation(record))
                if record.get('models',{}).get('phoneticxeus',{}).get('status')!='completed':return self.fail('Cal una transcripció fonètica original abans de preparar els perfils.')
                if record.get('sensitivity_preparation',{}).get('status') in ['queued','running']:return self.reply(presentation(record),status=202)
                if POOL._work_queue.qsize()>=4:return self.fail('Espera que acabin les tasques en curs.',429)
                record['sensitivity_preparation']={'status':'queued','stage':'En espera per preparar les puntuacions','owner_pid':os.getpid()};save(folder/'resultat.json',record)
                self.enqueue(prepare_sensitivity,record['id'])
                return self.reply(presentation(record),status=202)
            match=re.fullmatch(r'/api/sources/from-job/([^/]+)',path)
            if match:
                folder=self.job_folder(match[1]);record=load(folder/'resultat.json')
                source_id=record.get('metadata',{}).get('source_id')
                if source_id:
                    return self.reply(self.source(source_id)[1])
                source=self.register_source(folder/'compartit.wav',record['name'])
                return self.reply(source,status=201)
            if path == '/api/jobs':
                readiness=processing_readiness()
                if not readiness['ready']:
                    return self.fail(readiness['ready_reason'],503)
                if POOL._work_queue.qsize() >= 4:
                    return self.fail('Ja hi ha diverses proves en espera. Espera que acabin.', 429)
                language = data.get('language', 'ca')
                if language not in ['ca','es']:return self.fail('Tria català o castellà.')
                metadata = {'expected_text':str(data.get('expected_text',''))[:10000], 'observed_errors':str(data.get('observed_errors',''))[:10000], 'kind':'synthetic' if data.get('kind')=='synthetic' else 'real','language':language}
                if data.get('source_id'):
                    folder,source=self.source(data['source_id'])
                    metadata['source_id']=source['id']
                    record=create_job(folder/source['file'],metadata,data.get('start',0),data.get('end'))
                    store().claim(RESULTS/record['id'],g.owner)
                    record['name']=source['name'];save(RESULTS/record['id']/'resultat.json',record)
                    self.enqueue(run_job,record['id']);return self.reply(record,status=202)
                if store().mode!='local':return self.fail('Carrega primer l’àudio amb el selector de fitxers.')
                name=Path(str(data.get('name','audio.wav'))).name[:200]
                raw=base64.b64decode(data['audio'],validate=True)
                if not raw or len(raw)>25*1024*1024:return self.fail('Fes servir la càrrega d’àudios per a fitxers grans.')
                with tempfile.TemporaryDirectory() as temp:
                    source = Path(temp) / name
                    source.write_bytes(raw)
                    record = create_job(source, metadata, data.get('start', 0), data.get('end'))
                    store().claim(RESULTS/record['id'],g.owner)
                self.enqueue(run_job, record['id'])
                return self.reply(record, status=202)
            match = re.fullmatch(r'/api/jobs/([^/]+)/enrich', path)
            if match:
                if POOL._work_queue.qsize() >= 4: return self.fail('Espera que acabin les proves en curs.', 429)
                folder = self.job_folder(match[1]); old = load(folder/'resultat.json')
                metadata = dict(old.get('metadata', {})); metadata['language'] = data.get('language', metadata.get('language', 'ca'))
                if metadata['language'] not in ['ca', 'es']: return self.fail('Tria català o castellà.')
                record = create_job(folder/old['original_file'], metadata, old['clip']['start_seconds'], old['clip']['end_seconds'])
                store().claim(RESULTS/record['id'],g.owner)
                record.update(name=old['name'], derived_from=old['id'])
                save(RESULTS/record['id']/'resultat.json', record)
                self.enqueue(run_job, record['id'])
                return self.reply(record, status=202)
            match = re.fullmatch(r'/api/jobs/([^/]+)/reading', path)
            if match:
                folder = self.job_folder(match[1]); record_path = folder/'resultat.json'; record = load(record_path)
                if record['status'] not in ['completed', 'partial', 'failed']: return self.fail('Espera que acabi la transcripció.')
                language = data.get('language', record.get('reading', {}).get('language', 'ca'))
                if language not in ['ca', 'es']: return self.fail('Tria català o castellà.')
                strictness = data.get('strictness', 60)
                if not isinstance(strictness, (int,float)) or not 0 <= strictness <= 100: return self.fail('Exigència no vàlida.')
                if not record.get('reading') or record['reading']['language'] != language:
                    record['reading'] = build_reading(record['models'].get('phoneticxeus', {}), record['models'].get('whisper', {}), language)
                    # Grapheme identifiers are language-specific; do not reuse edits.
                    record['reading_view'] = {}
                known_ids = {u['id'] for w in record['reading']['words'] for u in w['units']}
                overrides = data.get('overrides', {})
                if not isinstance(overrides, dict) or any(k not in known_ids or not isinstance(v,str) or len(v)>300 for k,v in overrides.items()): return self.fail('Correccions no vàlides.')
                record['reading_view'] = {'strictness': strictness, 'overrides': overrides, 'language': language}
                save(record_path, record)
                return self.reply(presentation(record))
            match = re.fullmatch(r'/api/jobs/([^/]+)/review', path)
            if match:
                folder = self.job_folder(match[1])
                record_path = folder / 'resultat.json'
                record = load(record_path)
                if record['status'] not in ['completed', 'partial', 'failed']:
                    return self.fail('Espera que acabi la transcripció per desar la revisió.')
                previous = record.get('review', {})
                record['review'] = {k: str(data.get(k, previous.get(k, '')))[:20000] for k in REVIEW_KEYS}
                save(record_path, record)
                return self.reply(record)
            return self.fail('No s’ha trobat aquesta acció.', 404)
        except (KeyError, ValueError, TypeError, OSError,subprocess.TimeoutExpired) as error:
            return self.fail(str(error))


def recover_jobs(mode):
    # A previous interrupted process must not appear to be still transcribing.
    for record_path in RESULTS.glob('*/resultat.json'):
        record = load(record_path)
        if record['status'] in ['queued', 'running']:
            try:
                pid = int(record.get('owner_pid', 0))
                if mode=='local' and pid > 0:
                    os.kill(pid, 0)
                    continue
            except (ProcessLookupError, ValueError):
                pass
            record.update(status='failed', stage='Prova interrompuda; torna-la a iniciar')
            save(record_path, record)
        preparation=record.get('sensitivity_preparation',{})
        if preparation.get('status') in ['queued','running']:
            try:
                pid=int(preparation.get('owner_pid',0))
                if mode=='local' and pid>0:os.kill(pid,0);continue
            except (ProcessLookupError,ValueError):pass
            record['sensitivity_preparation']={'status':'failed','error':'La preparació es va interrompre. Pots tornar-la a iniciar.'};save(record_path,record)

def create_app(config=None):
    app=Flask(__name__,static_folder=None)
    mode=APP_MODE
    app.config.update(SECRET_KEY=secret_key(mode),SESSION_COOKIE_NAME='fonetica_session',SESSION_COOKIE_HTTPONLY=True,SESSION_COOKIE_SAMESITE='Strict',PERMANENT_SESSION_LIFETIME=dt.timedelta(hours=8),MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES)
    if config:app.config.update(config)
    mode=app.config.get('STORAGE_MODE',mode)
    public_url=os.environ.get('PUBLIC_URL','').strip()
    origin=canonical_origin(public_url) if public_url else None
    if mode!='local' and not origin:raise ValueError('Configura PUBLIC_URL amb l’adreça pública de l’aplicació.')
    app.config['PUBLIC_ORIGIN']=origin
    app.config['SESSION_COOKIE_SECURE']=bool(origin and origin.startswith('https://'))
    username=os.environ.get('APP_USERNAME','').strip();password=os.environ.get('APP_PASSWORD','')
    if mode=='persistent' and (not username or len(password)<12 or password.startswith('<')):
        raise ValueError('El mode persistent necessita APP_USERNAME i APP_PASSWORD (12 caràcters com a mínim).')
    if mode=='persistent' and (not os.environ.get('APP_SECRET_KEY') or len(os.environ['APP_SECRET_KEY'])<32 or os.environ['APP_SECRET_KEY'].startswith('<')):
        raise ValueError('El mode persistent necessita una APP_SECRET_KEY aleatòria de 32 caràcters com a mínim.')
    fingerprint=password_fingerprint(app.config['SECRET_KEY'],username,password)
    whisper_provider()  # Fail fast for a misspelled provider; never silently switch.
    if whisper_provider()=='openai':online_configuration()
    policy=app.config.get('SESSION_STORE') or SessionStore(mode,DATA,RESULTS,SOURCES,os.environ.get('EPHEMERAL_TTL_SECONDS','3600'))
    app.config['SESSION_STORE']=policy
    if mode=='ephemeral':policy.reset_temporary()
    recover_jobs(mode)
    attempts={};attempt_lock=threading.Lock()

    def authenticated():
        return mode!='persistent' or hmac.compare_digest(session.get('auth',''),fingerprint)

    def origin_allowed():
        supplied=request.headers.get('Origin')
        expected=origin or request.host_url.rstrip('/')
        return not supplied or supplied==expected

    @app.before_request
    def access():
        g.owner=None
        if request.path=='/healthz':return None
        if request.method not in ['GET','HEAD','OPTIONS'] and not origin_allowed():
            return Handler().fail('Origen de la petició no permès.',403)
        if request.path in ['/login','/style.css']:return None
        if not authenticated():
            if request.path=='/':return redirect('/login')
            return Handler().fail('Cal iniciar la sessió.',401)
        if mode=='ephemeral':
            with policy.lock:
                now=time.time()
                if now-policy.last_sweep>=15:
                    policy.sweep(now);policy.last_sweep=now
                token=session.get('anonymous_id')
                if not isinstance(token,str) or not re.fullmatch(r'[a-f0-9]{64}',token) or not (policy.registry/owner_digest(token)).exists():
                    session.clear();token=secrets.token_hex(32);session['anonymous_id']=token
                g.owner=owner_digest(token);policy.acquire(g.owner)

    @app.after_request
    def headers(response):
        response.headers['Cache-Control']='no-store'
        response.headers['X-Content-Type-Options']='nosniff'
        # Keep same-origin form Origin headers usable in WebKit; cross-site
        # navigation still receives no referrer.
        response.headers['Referrer-Policy']='same-origin'
        response.headers['Content-Security-Policy']="default-src 'self'; script-src 'self'; style-src 'self' 'unsafe-inline'; media-src 'self' blob:; connect-src 'self'; img-src 'self' data:; frame-ancestors 'none'; form-action 'self'"
        response.headers['X-Frame-Options']='DENY'
        return response

    @app.teardown_request
    def release(error):
        if getattr(g,'owner',None):policy.release(g.owner)

    @app.route('/healthz',methods=['GET','HEAD'])
    def health():return Handler().reply({'ok':True})

    @app.route('/login',methods=['GET','POST'])
    def login():
        if mode!='persistent' or authenticated():return redirect('/')
        if 'csrf' not in session:session['csrf']=secrets.token_hex(24)
        message='';status=200
        if request.method=='POST':
            address=request.remote_addr or 'unknown'
            with attempt_lock:
                recent=[t for t in attempts.get(address,[]) if time.time()-t<60]
                if len(recent)>=5:message='Espera un minut abans de tornar-ho a provar.';status=429
                elif not hmac.compare_digest(request.form.get('csrf','').encode(),session['csrf'].encode()):message='Torna a carregar la pàgina per iniciar la sessió.';status=403
                elif hmac.compare_digest(request.form.get('username','').encode(),username.encode()) and hmac.compare_digest(request.form.get('password','').encode(),password.encode()):
                    session.clear();session['auth']=fingerprint;session.permanent=True;attempts.pop(address,None);return redirect('/')
                else:recent.append(time.time());attempts[address]=recent;message='Usuari o contrasenya incorrectes.';status=401
        return Response(render_template_string((ROOT/'login.html').read_text(),csrf=session['csrf'],message=message),status=status,content_type='text/html; charset=utf-8')

    @app.route('/api/session/end',methods=['POST'])
    def end_session():
        if request.headers.get('X-Prova-Local')!='1':return Handler().fail('Petició no vàlida.',403)
        if mode=='ephemeral':
            with ADMISSION,policy.lock:
                if policy.busy(g.owner) or policy.leases.get(g.owner,0)>1:return Handler().fail('Espera que acabin les tasques en curs abans d’acabar la sessió.',409)
                policy.delete_owner(g.owner)
        session.clear()
        return Handler().reply({'ended':True})

    @app.route('/',defaults={'path':''},methods=['GET','HEAD','POST'])
    @app.route('/<path:path>',methods=['GET','HEAD','POST'])
    def dispatch(path):
        handler=Handler()
        return handler.do_POST() if request.method=='POST' else handler.do_GET()

    @app.errorhandler(413)
    def large_request(error):return Handler().fail('El fitxer supera el límit de càrrega.',413)

    @app.errorhandler(500)
    def unexpected(error):return Handler().fail('No s’ha pogut completar la petició.',500)
    return app


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--port',type=int,default=8765)
    parser.add_argument('--host',default='127.0.0.1')
    parser.add_argument('--open',action='store_true')
    args=parser.parse_args()
    app=create_app()
    if APP_MODE!='local':
        temporary=DATA/'tmp';temporary.mkdir(parents=True,exist_ok=True)
        tempfile.tempdir=str(temporary)
        os.environ['TMPDIR']=str(temporary)
    stop=threading.Event()
    def expire_sessions():
        while not stop.wait(30):
            try:app.config['SESSION_STORE'].sweep()
            except OSError:pass
    if APP_MODE=='ephemeral':threading.Thread(target=expire_sessions,daemon=True,name='session-expiry').start()
    print(f'Fonètica: http://{args.host}:{args.port} · mode {APP_MODE}',flush=True)
    if args.open:webbrowser.open(f'http://127.0.0.1:{args.port}')
    from waitress import serve
    try:serve(app,host=args.host,port=args.port,threads=8,max_request_body_size=MAX_UPLOAD_BYTES,channel_timeout=300,expose_tracebacks=False)
    except KeyboardInterrupt:pass
    finally:stop.set();POOL.shutdown(wait=False,cancel_futures=True)


if __name__ == '__main__':
    main()
