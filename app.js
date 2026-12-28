const $ = (id) => document.getElementById(id);
let selectedId = null,
  currentRecord = null,
  currentSource = null,
  pollTimer,
  sourceGeneration = 0;
let ready = false,
  serviceChecking = false,
  serviceReason = '',
  storageMode = 'local',
  serviceStatus = {};
let uploading = false,
  submitting = false,
  uploadRequest = null,
  selecting = false,
  jobHistory = [],
  historyRequest = 0;
let toastTimer,
  jobStart = 0,
  pollGeneration = 0;
const terminal = (s) => ['completed', 'partial', 'failed', 'cancelled'].includes(s);
const statusLabel = (s) =>
  ({
    queued: 'En espera',
    running: 'En curs',
    completed: 'Feta',
    partial: 'Parcial',
    failed: 'Error',
    cancelled: 'Aturada',
  })[s] || s;
const assistantHeaders = { 'X-Fonetica-MCP': '1' };
const post = (data, assisted = false) => ({
  method: 'POST',
  headers: {
    'Content-Type': 'application/json',
    'X-Prova-Local': '1',
    ...(assisted ? assistantHeaders : {}),
  },
  body: JSON.stringify(data),
});
let assistants;
const startAssistants = () =>
  window.FoneticaAssistants?.({
    state: () => ({
      source: currentSource,
      range: WaveEditor.range(),
      language: $('language').value,
      record: currentRecord,
      busy: uploading || selecting || submitting,
      ready,
      provider: serviceStatus.whisper_provider,
    }),
    api: (path, options) => api(path, { ...options, headers: assistantHeaders }),
    submit: (invocation) => submit(false, invocation),
    cancel: cancelJob,
    toast,
  });
function message(id, text) {
  $(id).textContent = text || '';
  $(id).hidden = !text;
}
function formError(text) {
  message('form-message', text);
}
function toast(text) {
  clearTimeout(toastTimer);
  message('toast', text);
  toastTimer = setTimeout(() => message('toast', ''), 3000);
}
function displayError(error) {
  if (error.status === 401) {
    location.assign('/login');
    return;
  }
  formError(error.userMessage || error.message);
}
function makeError(message, status) {
  const error = new Error(message);
  error.userMessage = message;
  error.status = status;
  return error;
}
async function api(path, options = {}, timeout = 30000) {
  const controller = typeof AbortController === 'function' ? new AbortController() : null;
  const timer = controller ? setTimeout(() => controller.abort(), timeout) : null;
  try {
    const signal = options.signal ? AbortSignal.any([options.signal, controller.signal]) : controller?.signal;
    const response = await fetch(path, { ...options, signal });
    let data;
    try {
      data = await response.json();
    } catch {
      throw makeError(
        response.status === 413
          ? 'El servidor no ha admès la mida del fitxer.'
          : 'El servidor no ha retornat cap resposta vàlida.',
        response.status
      );
    }
    if (!response.ok) throw makeError(data.error || 'No s’ha pogut completar l’acció.', response.status);
    return data;
  } catch (error) {
    if (options.signal?.aborted) throw options.signal.reason;
    if (error.userMessage) throw error;
    throw makeError('No s’ha pogut establir la connexió amb el servidor.', 0);
  } finally {
    if (timer !== null) clearTimeout(timer);
  }
}
function setLast(id) {
  try {
    if (id) localStorage.setItem('fonetica-last-job', id);
    else localStorage.removeItem('fonetica-last-job');
  } catch {}
}
function setSubmission(token) {
  try {
    if (token) sessionStorage.setItem('fonetica-submission', token);
    else sessionStorage.removeItem('fonetica-submission');
  } catch {}
}
function pendingSubmission(list) {
  let token;
  try {
    token = sessionStorage.getItem('fonetica-submission');
  } catch {}
  return token && list.find((r) => r.metadata?.submission_id === token);
}
function deploymentStatus(status) {
  storageMode = status.storage_mode || 'local';
  serviceStatus = status;
  if (status.mcp_enabled === true && status.assistant_protocol === 1) {
    assistants ??= startAssistants();
  } else {
    assistants?.disable();
    assistants = null;
  }
  const online = status.whisper_provider === 'openai',
    temporary = storageMode === 'ephemeral';
  const site = online
    ? 'Text en línia'
    : storageMode === 'local'
      ? 'Processament local'
      : 'Processament al servidor';
  $('processing-location').textContent = ready ? site : 'Preparant el servei';
  $('processing-summary').textContent = 'PhoneticXeus + Whisper · Propostes per revisar';
  $('version-info').textContent =
    'Fonètica ' +
    (status.app_version || '') +
    ' · ' +
    (online
      ? 'OpenAI'
      : 'Whisper ' +
        (status.whisper_model || '') +
        (status.whisper_engine === 'faster-whisper' ? ' · CTranslate2' : '')) +
    ' · ' +
    site;
  $('account').hidden = $('end-session-button').hidden = storageMode === 'local';
  const action = temporary ? 'Acaba i elimina' : 'Tanca la sessió';
  $('end-session-label').textContent = action;
  $('end-session-button').setAttribute('aria-label', action);
  $('confirm-end-session').textContent = action;
  $('deployment-note').hidden = false;
  const minutes = (status.expires_after_seconds || 3600) / 60;
  const ttl = Number.isInteger(minutes) ? minutes + ' min' : status.expires_after_seconds + ' s';
  $('storage-note').textContent = temporary
    ? 'Sessió temporal. Els àudios i els resultats s’eliminen després de ' +
      ttl +
      ' d’inactivitat o quan acabis la sessió.'
    : storageMode === 'persistent'
      ? 'Espai privat. Els àudios i les revisions es conserven al servidor.'
      : online
        ? 'Els àudios i les revisions es desen en aquest equip.'
        : 'L’àudio es processa i es desa en aquest equip.';
  $('online-note').hidden = !online;
  $('sample-row').hidden = !status.sample_available || !!currentSource || uploading;
  updateLanguage();
}
function processState() {
  const running = currentRecord && !terminal(currentRecord.status);
  const busy = submitting || selecting || uploading;
  $('process').disabled = !!(!ready || !currentSource || busy || running);
  $('process').title = !ready ? serviceReason : '';
  $('global-play').disabled = !currentSource && !currentRecord?.audio;
  $('language').disabled = !!(busy || running);
  $('replace-file').disabled = busy;
  $('service-state').hidden = ready;
  $('state-dot').classList.toggle('ready', ready);
  $('service-state-message').textContent = serviceReason;
  $('retry-service').disabled = serviceChecking;
  $('retry-service').textContent = serviceChecking ? 'Comprovant…' : 'Torna-ho a comprovar';
  $('setup-spinner').hidden = !serviceChecking && !serviceStatus.setup;
  const size = serviceStatus.setup?.size;
  $('setup-progress').hidden = !size;
  if (size) $('setup-progress').value = (serviceStatus.setup.received / size) * 100;
  const range = currentSource && WaveEditor.range();
  $('process-hint').textContent = !ready
    ? serviceReason
    : submitting
      ? 'Enviant la tasca…'
      : running
        ? 'En curs'
        : range
          ? WaveEditor.clock(range.end - range.start, true) + ' seleccionats'
          : '';
  $('process-hint').hidden = !ready || (!!range && !submitting && !running);
  assistants?.update();
}
const serviceController = AppState.createReadinessController({
  fetchStatus: () => api('/api/status'),
  onState: (state) => {
    ready = state.ready;
    serviceChecking = state.checking;
    serviceReason = state.reason;
    if (state.status) deploymentStatus(state.status);
    processState();
  },
});
$('retry-service').addEventListener('click', () => serviceController.refresh());
window.addEventListener('online', () => {
  serviceController.refresh();
  if (selectedId && !terminal(currentRecord?.status)) poll(selectedId, 0);
  if (ReadingView.isDirty() || SensitivityView.isDirty()) saveAll().catch(displayError);
});
window.addEventListener('focus', () => {
  if (!ready) serviceController.refresh();
});
window.addEventListener('beforeunload', (event) => {
  if (ReadingView.isDirty() || SensitivityView.isDirty()) {
    event.preventDefault();
    event.returnValue = '';
  }
});
window.addEventListener('pagehide', (event) => {
  if (!event.persisted) serviceController.dispose();
});
function updateLanguage() {
  $('sample-caption').textContent =
    'Mostra de veu sintètica en ' + ($('language').value === 'es' ? 'castellà' : 'català');
}
$('language').addEventListener('change', () => {
  updateLanguage();
  assistants?.update();
});

function stopPolling() {
  pollGeneration++;
  clearTimeout(pollTimer);
}
function revealResults(block) {
  const reduced = window.matchMedia?.('(prefers-reduced-motion: reduce)').matches;
  $('results').scrollIntoView({ block, behavior: reduced ? 'instant' : 'smooth' });
}
async function saveAll() {
  await ReadingView.save();
  await SensitivityView.save();
}
function setSource(source, selection = null) {
  currentSource = source;
  $('drop-zone').hidden = !!source;
  $('sample-row').hidden = !!source || !serviceStatus.sample_available;
  $('upload-progress').hidden = true;
  $('wave-workspace').hidden = !source;
  document.body.classList.toggle('has-audio', !!source);
  if (source) {
    $('source-name').textContent = source.name;
    const type =
      source.kind === 'synthetic'
        ? 'veu sintètica'
        : storageMode === 'local'
          ? 'enregistrament local'
          : 'àudio carregat';
    $('source-detail').textContent = AppState.formatBytes(source.bytes) + ' · ' + type;
    $('source-duration').textContent = WaveEditor.clock(source.duration, true);
  }
  AppPlayer.setSource(source);
  WaveEditor.load(source, selection);
  processState();
  if (!ready) serviceController.refresh();
}
function resetResults() {
  assistants?.revoke();
  stopPolling();
  setLast(null);
  setSubmission(null);
  selectedId = null;
  currentRecord = null;
  $('results').hidden = true;
  $('processing-state').hidden = true;
  $('result-workspace').hidden = true;
  $('result-empty').hidden = true;
  message('result-error', '');
  AppPlayer.setRecord(null);
  SensitivityView.open({ id: null });
  ReadingView.open({ id: null }, true);
}
function upload(file) {
  return new Promise((resolve, reject) => {
    const req = new XMLHttpRequest();
    uploadRequest = req;
    req.open('POST', '/api/sources?name=' + encodeURIComponent(file.name));
    req.setRequestHeader('Content-Type', 'application/octet-stream');
    req.setRequestHeader('X-Prova-Local', '1');
    req.upload.onprogress = (e) => {
      if (!e.lengthComputable) return;
      $('upload-meter').value = (e.loaded / e.total) * 100;
      $('upload-status').textContent =
        e.loaded === e.total
          ? 'Preparant la forma d’ona…'
          : 'Carregant l’àudio… ' + Math.round((e.loaded / e.total) * 100) + ' %';
    };
    req.onload = () => {
      let data;
      try {
        data = JSON.parse(req.responseText);
      } catch {}
      if (!data || req.status >= 400) {
        reject(
          makeError(
            data?.error ||
              (req.status === 413
                ? 'El fitxer supera el límit del servidor.'
                : 'No s’ha pogut carregar l’àudio. Prova un altre format.'),
            req.status
          )
        );
      } else resolve(data);
    };
    req.onerror = () =>
      reject(makeError('S’ha interromput la càrrega. Revisa la connexió i torna-ho a provar.', 0));
    req.onabort = () => reject(makeError('Càrrega cancel·lada.', 0));
    req.send(file);
  });
}
async function loadFile(file, sample = false) {
  if ((!file && !sample) || uploading || submitting) return;
  if (file?.size > (serviceStatus.max_upload_bytes || 1024 ** 3))
    return formError('Tria un fitxer de fins a 1 GB.');
  if (file?.size === 0) return formError('El fitxer és buit. Tria un altre àudio.');
  assistants?.revoke();
  const generation = ++sourceGeneration;
  uploading = true;
  selecting = false;
  try {
    await saveAll();
    if (generation !== sourceGeneration) return;
    AppPlayer.pause(true);
    formError('');
    $('upload-progress').hidden = false;
    $('wave-workspace').hidden = $('sample-row').hidden = $('drop-zone').hidden = true;
    $('upload-status').textContent = sample ? 'Preparant l’exemple…' : 'Carregant l’àudio…';
    $('upload-meter').removeAttribute('value');
    $('cancel-upload').hidden = sample;
    processState();
    const source = sample
      ? await api('/api/sources/sample', post({ language: $('language').value }))
      : await upload(file);
    if (generation !== sourceGeneration) return;
    resetResults();
    setSource(source);
    $('recent').hidden = true;
  } catch (error) {
    if (generation === sourceGeneration) displayError(error);
  } finally {
    uploading = false;
    uploadRequest = null;
    $('upload-progress').hidden = true;
    $('drop-zone').hidden = !!currentSource;
    $('sample-row').hidden = !!currentSource || !serviceStatus.sample_available;
    $('wave-workspace').hidden = !currentSource;
    processState();
  }
}
$('choose-file').addEventListener('click', () => $('audio-file').click());
$('cancel-upload').addEventListener('click', () => uploadRequest?.abort());
$('replace-file').addEventListener('click', async () => {
  assistants?.revoke();
  try {
    await saveAll();
    sourceGeneration++;
    formError('');
    resetResults();
    setSource(null);
    refreshHistory().catch(() => {});
    $('choose-file').focus();
  } catch (error) {
    displayError(error);
  }
});
$('use-sample').addEventListener('click', () => loadFile(null, true));
$('audio-file').addEventListener('change', () => {
  loadFile($('audio-file').files[0]);
  $('audio-file').value = '';
});
for (const name of ['dragenter', 'dragover'])
  $('drop-zone').addEventListener(name, (event) => {
    event.preventDefault();
    $('drop-zone').classList.add('dragging');
  });
for (const name of ['dragleave', 'drop'])
  $('drop-zone').addEventListener(name, (event) => {
    event.preventDefault();
    $('drop-zone').classList.remove('dragging');
    if (name === 'drop') loadFile(event.dataTransfer.files[0]);
  });
window.Fonetica = { loadFile, error: formError, toast, api };
WaveEditor.onRangeChange = (range) => {
  assistants?.update();
  AppPlayer.pause(true);
  $('process-hint').textContent = ready
    ? WaveEditor.clock(range.duration, true) + ' seleccionats'
    : serviceReason;
  $('play-time').textContent =
    WaveEditor.clock(range.start, true) + ' / ' + WaveEditor.clock(range.end, true);
};
WaveEditor.onSeek = (t) => AppPlayer.seek(t);

function displayProgress(record) {
  const progress = AppState.progress(record);
  const queued = record.status === 'queued',
    cancelling = !!record.cancelling;
  $('progress-title').textContent = cancelling
    ? 'Aturant la transcripció…'
    : queued
      ? 'En espera'
      : record.stage;
  $('cancel-job').disabled = cancelling;
  $('progress-tracks').hidden = queued;
  if (progress.percent > 0) $('process-meter').value = progress.percent;
  else $('process-meter').removeAttribute('value');
  ['phoneticxeus', 'whisper'].forEach((model, i) => {
    const track = progress.tracks[i];
    $(model + '-progress').textContent = track.label;
    message(model + '-preview', track.preview);
  });
  const elapsed = Math.max(0, Date.now() - jobStart);
  const queue =
    record.jobs_ahead > 0
      ? record.jobs_ahead + (record.jobs_ahead === 1 ? ' tasca al davant' : ' tasques al davant')
      : 'A punt de començar';
  const detail = queued ? queue : record.window_count > 1 ? record.window_count + ' blocs' : '1 fragment';
  $('progress-detail').textContent = detail + ' · ' + WaveEditor.clock(elapsed / 1000) + ' d’espera';
  $('progress-footer').classList.remove('offline');
  $('progress-footer').textContent =
    record.phase === 'recognizing' && record.window_count > 1
      ? 'Vista prèvia de l’últim bloc complet. Pots tornar-hi des de l’historial.'
      : 'Pots recuperar aquesta tasca des de l’historial si tanques la pestanya.';
}
function render(record, initial = false) {
  currentRecord = record;
  const running = !terminal(record.status);
  const hasResults = !!(
    record.reading?.words?.length ||
    record.models?.phoneticxeus?.ipa ||
    record.models?.whisper?.text
  );
  $('results').hidden = false;
  $('processing-state').hidden = !running;
  $('result-workspace').hidden = running || !hasResults;
  $('result-empty').hidden = running || hasResults;
  const errors = Object.entries(record.models || {})
    .filter(([, v]) => v.status === 'failed')
    .map(([name, value]) => (name === 'whisper' ? 'Whisper' : 'PhoneticXeus') + ' · ' + value.error);
  message('result-error', [record.error, record.reading_error, ...errors].filter(Boolean).join(' '));
  if (initial && record.metadata?.language) {
    $('language').value = record.metadata.language;
    updateLanguage();
  }
  if (running) {
    displayProgress(record);
  } else if (!hasResults) {
    const cancelled = record.status === 'cancelled';
    $('empty-title').textContent = cancelled
      ? 'Transcripció aturada'
      : record.status === 'failed'
        ? 'Transcripció interrompuda'
        : 'No s’ha detectat parla';
    $('empty-message').textContent =
      record.notice || 'Pots ajustar la selecció i tornar a transcriure el fragment.';
  }
  $('synthetic-note').hidden = record.metadata?.kind !== 'synthetic';
  $('synthetic-note').textContent = record.metadata?.example_text
    ? 'Text complet de la mostra sintètica · «' + record.metadata.example_text + '»'
    : 'Mostra generada amb veu sintètica.';
  $('legacy').hidden = running || !!record.reading || !record.models?.phoneticxeus?.ipa;
  AppPlayer.setRecord(record);
  const changed = SensitivityView.open(record);
  ReadingView.open(record, initial);
  if (changed && !initial) ReadingView.refresh();
  processState();
}
function activate(record) {
  stopPolling();
  setSubmission(null);
  AppPlayer.pause(true);
  selectedId = record.id;
  setLast(record.id);
  $('recent').hidden = true;
  const received = Date.parse(record.started_at || record.created_at);
  jobStart = Number.isFinite(received) && Math.abs(Date.now() - received) < 86400000 ? received : Date.now();
  render(record, true);
  if (!terminal(record.status)) poll(record.id, 250);
}
async function recoverSubmission(token, generation) {
  formError('No s’ha rebut la confirmació. Comprovant l’historial sense repetir l’enviament…');
  for (const delay of [0, 800, 2000]) {
    if (delay) await new Promise((resolve) => setTimeout(resolve, delay));
    if (generation !== sourceGeneration) return null;
    try {
      const list = await api('/api/jobs?submission_id=' + token, {}, 4000);
      const match = list.find((r) => r.metadata?.submission_id === token);
      if (match) return await api('/api/jobs/' + match.id);
    } catch (error) {
      if (error.status === 401) throw error;
    }
  }
  throw makeError(
    'No s’ha pogut confirmar l’enviament. Comprova l’historial abans de tornar a transcriure.',
    0
  );
}
async function selectJob(id) {
  if (uploading || submitting) return;
  assistants?.revoke();
  const generation = ++sourceGeneration;
  selecting = true;
  processState();
  try {
    await saveAll();
    const record = await api('/api/jobs/' + id);
    if (generation !== sourceGeneration) return;
    formError('');
    activate(record);
    const sourceId = record.metadata?.source_id;
    if (!sourceId && !record.audio) {
      setSource(null);
      return;
    }
    try {
      const source = sourceId
        ? currentSource?.id === sourceId
          ? currentSource
          : await api('/api/sources/' + sourceId)
        : await api('/api/sources/from-job/' + id, post({}));
      if (selectedId !== id || generation !== sourceGeneration) return;
      const selection =
        sourceId === source.id
          ? { start: record.clip.start_seconds, end: record.clip.end_seconds ?? source.duration }
          : null;
      setSource(source, selection);
    } catch (error) {
      if (generation === sourceGeneration) {
        setSource(null);
        displayError(error);
      }
    }
  } finally {
    if (generation === sourceGeneration) {
      selecting = false;
      processState();
    }
  }
}
async function submit(legacy = false, invocation = null) {
  if (submitting || uploading || selecting || (!legacy && $('process').disabled)) return;
  if (!invocation) assistants?.revoke();
  submitting = true;
  processState();
  const generation = ++sourceGeneration;
  try {
    await saveAll();
    invocation?.beforeSend();
    AppPlayer.pause(true);
    formError('');
    const params = { language: $('language').value };
    if (!legacy) {
      const bytes = crypto.getRandomValues(new Uint8Array(16));
      const token = Array.from(bytes, (n) => n.toString(16).padStart(2, '0')).join('');
      Object.assign(params, { source_id: currentSource.id, submission_id: token, ...WaveEditor.range() });
      setSubmission(token);
    }
    let record;
    try {
      record = await api(legacy ? '/api/jobs/' + selectedId + '/enrich' : '/api/jobs', {
        ...post(params, !!invocation),
        signal: invocation?.signal,
      });
    } catch (error) {
      if (legacy || (error.status && error.status < 500)) {
        setSubmission(null);
        throw error;
      }
      record = await recoverSubmission(params.submission_id, generation);
    }
    if (generation !== sourceGeneration) return;
    formError('');
    activate(record);
    refreshHistory().catch(() => {});
    revealResults('nearest');
    return record;
  } catch (error) {
    if (!invocation?.signal.aborted) displayError(error);
    if (error.status === 503) serviceController.refresh();
    // A disconnected POST may already be queued. Never send it again implicitly.
    if (!error.status) refreshHistory().catch(() => {});
    if (invocation) throw error;
  } finally {
    submitting = false;
    processState();
  }
}
$('process').addEventListener('click', () => submit());
$('enrich').addEventListener('click', () => submit(true));
function poll(id, delay = 750, attempt = 0) {
  clearTimeout(pollTimer);
  const sequence = ++pollGeneration;
  const stale = () => sequence !== pollGeneration || id !== selectedId;
  pollTimer = setTimeout(async () => {
    if (stale()) return;
    try {
      const progress = await api('/api/jobs/' + id + '/progress');
      if (stale()) return;
      if (terminal(progress.status)) {
        const final = await api('/api/jobs/' + id);
        if (stale()) return;
        const before = $('processing-state').getBoundingClientRect();
        const following =
          before.top >= 0 && before.top < window.innerHeight && !document.querySelector('dialog[open]');
        render(final, true);
        if (following && final.reading?.words?.length) revealResults('start');
        refreshHistory().catch(() => {});
        return;
      }
      currentRecord = { ...currentRecord, ...progress };
      displayProgress(progress);
      poll(id, progress.window_count > 3 ? 1300 : 600);
    } catch (error) {
      if (stale()) return;
      if (error.status === 401) {
        location.assign('/login');
        return;
      }
      if (error.status === 404 || error.status === 403) {
        resetResults();
        setSource(null);
        formError('Aquesta sessió ja no està disponible. Torna a carregar l’àudio per començar.');
        return;
      }
      $('progress-footer').classList.add('offline');
      $('progress-footer').textContent =
        'S’ha perdut la connexió. Tornant a consultar el progrés sense repetir la tasca…';
      poll(id, Math.min(10000, 1000 * 2 ** Math.min(attempt, 4)), attempt + 1);
    }
  }, delay);
}
async function cancelJob(id, signal) {
  await api('/api/jobs/' + id + '/cancel', { ...post({}, !!signal), signal });
  if (selectedId === id && !terminal(currentRecord?.status)) poll(id, 0);
}
$('cancel-job').addEventListener('click', async () => {
  const id = selectedId;
  if (!id || terminal(currentRecord?.status)) return;
  $('cancel-job').disabled = true;
  try {
    await cancelJob(id);
  } catch (error) {
    if (selectedId === id) {
      message('result-error', error.message);
      $('cancel-job').disabled = false;
    }
  }
});

function renderHistory(list = jobHistory) {
  const query = AppState.searchKey($('search-history').value);
  const filtered = list.filter((item) => AppState.searchKey(item.name).includes(query));
  const recent = $('recent-list'),
    parent = $('history-list');
  parent.replaceChildren();
  recent.replaceChildren();
  $('running-dot').hidden = !list.some((item) => !terminal(item.status));
  $('recent').hidden = !!currentSource || !!selectedId || !list.length || uploading;
  message(
    'history-message',
    filtered.length
      ? ''
      : query
        ? 'Cap transcripció coincideix amb la cerca.'
        : 'Encara no hi ha cap transcripció.'
  );
  function add(record, container) {
    const row = document.createElement('button');
    row.type = 'button';
    row.className = 'history-item';
    const name = document.createElement('span');
    name.textContent = record.name;
    const small = document.createElement('small');
    const duration = record.duration_seconds || record.clip?.end_seconds - record.clip?.start_seconds;
    const info = [
      new Date(record.created_at).toLocaleString('ca-ES', { dateStyle: 'short', timeStyle: 'short' }),
    ];
    if (Number.isFinite(duration) && duration > 0) info.push(WaveEditor.clock(duration, true));
    if (record.metadata?.language) info.push(record.metadata.language === 'ca' ? 'Català' : 'Castellà');
    if (record.metadata?.kind === 'synthetic') info.push('Veu sintètica');
    small.textContent = info.join(' · ');
    name.append(small);
    const status = document.createElement('span');
    status.className = 'job-status ' + record.status;
    status.textContent = statusLabel(record.status);
    row.append(name, status);
    row.addEventListener('click', () => {
      $('sessions-dialog').close();
      selectJob(record.id).catch(displayError);
    });
    container.append(row);
  }
  filtered.forEach((record) => add(record, parent));
  list.slice(0, 3).forEach((record) => add(record, recent));
}
async function refreshHistory() {
  const req = ++historyRequest;
  try {
    const list = await api('/api/jobs');
    if (req === historyRequest) {
      jobHistory = list;
      renderHistory();
    }
    return list;
  } catch (error) {
    if (req === historyRequest)
      message(
        'history-message',
        'No s’ha pogut carregar l’historial. Pots continuar treballant amb un àudio nou.'
      );
    throw error;
  }
}
function openHistory() {
  $('search-history').value = '';
  renderHistory();
  refreshHistory().catch(() => {});
  $('sessions-dialog').showModal();
}
$('sessions-button').addEventListener('click', openHistory);
$('open-recent').addEventListener('click', openHistory);
$('search-history').addEventListener('input', () => renderHistory());
$('help-button').addEventListener('click', () => $('help-dialog').showModal());
$('end-session-button').addEventListener('click', () => {
  message('end-session-error', '');
  $('end-session-description').textContent =
    storageMode === 'ephemeral'
      ? 'S’eliminaran els àudios, els resultats i les correccions d’aquest navegador. Exporta abans el que vulguis conservar.'
      : 'Els àudios i els resultats continuaran desats al servidor quan tanquis la sessió.';
  $('end-session-dialog').showModal();
});
$('confirm-end-session').addEventListener('click', async () => {
  assistants?.revoke();
  const button = $('confirm-end-session');
  button.disabled = true;
  try {
    if (storageMode !== 'ephemeral') await saveAll();
    await api('/api/session/end', post({}));
    resetResults();
    AppPlayer.pause(true);
    location.assign('/');
  } catch (error) {
    message('end-session-error', error.message);
  } finally {
    button.disabled = false;
  }
});
document
  .querySelectorAll('[data-close]')
  .forEach((button) => button.addEventListener('click', () => $(button.dataset.close).close()));
for (const dialog of document.querySelectorAll('dialog'))
  dialog.addEventListener('click', (event) => {
    if (event.target !== dialog) return;
    const rect = dialog.getBoundingClientRect();
    if (
      event.clientX < rect.left ||
      event.clientX > rect.right ||
      event.clientY < rect.top ||
      event.clientY > rect.bottom
    )
      dialog.close();
  });
$('export-button').addEventListener('click', () => {
  message('export-message', '');
  document.querySelector('[data-export=csv]').disabled = !currentRecord?.reading;
  $('export-sensitivity').disabled = !SensitivityView.ready();
  $('export-dialog').showModal();
});
function downloadBlob(blob, name) {
  const url = URL.createObjectURL(blob);
  const link = document.createElement('a');
  link.href = url;
  link.download = name;
  document.body.append(link);
  link.click();
  link.remove();
  setTimeout(() => URL.revokeObjectURL(url), 20000);
}
$('copy-button').addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(ReadingView.textExport());
    toast('Text i AFI copiats');
  } catch {
    toast('No s’ha pogut copiar. Pots exportar el text en TXT.');
  }
});
document.querySelectorAll('[data-export]').forEach((button) =>
  button.addEventListener('click', async () => {
    const id = selectedId;
    if (!id) return;
    button.disabled = true;
    try {
      const stem =
        currentRecord.name
          .replace(/\.[^.]+$/, '')
          .replace(/[^\p{L}\p{N}_-]+/gu, '-')
          .slice(0, 80) || 'transcripcio';
      const choice = button.dataset.export;
      if (choice === 'text' || choice === 'srt') {
        const value = choice === 'text' ? ReadingView.textExport() : ReadingView.srtExport();
        downloadBlob(
          new Blob([value], { type: 'text/plain;charset=utf-8' }),
          stem + (choice === 'text' ? '.txt' : '.srt')
        );
      } else {
        await saveAll();
        if (selectedId !== id) return;
        const format =
          choice === 'sensitivity-csv' ? 'sensitivity-csv' : choice === 'csv' ? 'reading-csv' : 'export';
        const response = await fetch('/api/jobs/' + id + '/' + format);
        if (!response.ok) throw new Error('No s’ha pogut exportar.');
        const suffix =
          format === 'export' ? '.json' : format === 'reading-csv' ? '-revisio.csv' : '-perfils.csv';
        downloadBlob(await response.blob(), stem + suffix);
      }
      $('export-dialog').close();
    } catch (error) {
      message('export-message', error.message);
    } finally {
      button.disabled = false;
    }
  })
);
window.addEventListener('keydown', (event) => {
  if (
    event.defaultPrevented ||
    event.repeat ||
    event.altKey ||
    event.metaKey ||
    event.ctrlKey ||
    document.querySelector('dialog[open]')
  )
    return;
  if (event.target.closest('input,textarea,select,button,[contenteditable=true]')) return;
  if (event.key === ' ' && currentSource) {
    event.preventDefault();
    AppPlayer.toggle();
  }
  if (event.key === '/' && !$('result-workspace').hidden && !$('results').hidden) {
    event.preventDefault();
    $('search-reading').focus();
  }
});
function welcomeWave() {
  const svg = $('welcome-wave');
  if (!svg || !document.createElementNS) return;
  let seed = 13;
  for (let i = 0; i < 133; i++) {
    const x = i * 5,
      d = Math.abs(i - 66);
    if (d < 9) continue;
    seed = (seed * 16807) % 2147483647;
    const profile =
      1.6 +
      Math.pow(Math.sin((i + 2) / 6), 2) * 13 +
      Math.pow(Math.sin((i + 4) / 3.3), 2) * 11 +
      Math.pow(Math.cos(i / 12), 2) * 23;
    const h = Math.min(
      46,
      Math.max(1.3, profile * (0.22 + (0.78 * seed) / 2147483647) * Math.min(1, (68 - d) / 16))
    );
    const line = document.createElementNS('http://www.w3.org/2000/svg', 'path');
    line.setAttribute('d', 'M' + x + ' ' + (49 - h) + 'v' + 2 * h);
    line.setAttribute('stroke', d % 11 === 1 ? '#24957e' : '#319d88');
    line.setAttribute('opacity', String(0.09 + Math.max(0, 1 - d / 66) * 0.87));
    line.setAttribute('stroke-width', '2.8');
    line.setAttribute('stroke-linecap', 'round');
    svg.append(line);
  }
}
SensitivityView.onRecord = (record) => {
  if (selectedId === record.id) render(record, false);
};
welcomeWave();
serviceController.refresh();
(async () => {
  const generation = sourceGeneration;
  try {
    const list = await refreshHistory();
    if (generation !== sourceGeneration || currentSource || selectedId || uploading) return;
    let last;
    try {
      last = localStorage.getItem('fonetica-last-job');
    } catch {}
    const resume =
      pendingSubmission(list) || list.find((r) => r.id === last) || list.find((r) => !terminal(r.status));
    if (resume) await selectJob(resume.id);
  } catch {
    message(
      'history-message',
      'No s’ha pogut recuperar la sessió anterior. Pots continuar treballant amb un àudio nou.'
    );
  }
})();
