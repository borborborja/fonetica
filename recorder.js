/* Keep the microphone and the unsubmitted recording entirely in the browser. */
window.VoiceRecorder = (() => {
  const $ = (id) => document.getElementById(id);
  const dialog = $('record-dialog');
  let stream = null,
    recorder = null,
    url = null,
    file = null,
    clock = null,
    generation = 0;
  function clear() {
    generation++;
    clearInterval(clock);
    if (recorder?.state === 'recording') recorder.stop();
    recorder = null;
    stream?.getTracks().forEach((track) => track.stop());
    stream = null;
    $('record-player').pause();
    $('record-player').removeAttribute('src');
    if (url) URL.revokeObjectURL(url);
    url = null;
    file = null;
  }
  function state(mode, message) {
    $('record-clock').classList.toggle('recording', mode === 'recording');
    $('record-stop').hidden = mode !== 'recording';
    $('record-use').hidden = mode !== 'ready';
    $('record-retry').hidden = !['error', 'ready'].includes(mode);
    $('record-player').hidden = mode !== 'ready';
    $('record-info').textContent = message;
  }
  async function begin() {
    clear();
    const request = generation;
    $('record-clock').textContent = '00:00';
    state('waiting', 'Permet l’accés al micròfon per començar.');
    try {
      const mic = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: false, noiseSuppression: false, autoGainControl: false },
      });
      if (request !== generation || !dialog.open) {
        mic.getTracks().forEach((t) => t.stop());
        return;
      }
      stream = mic;
      const chunks = [];
      const mime = ['audio/ogg;codecs=opus', 'audio/webm;codecs=opus', 'audio/mp4'].find((t) =>
        MediaRecorder.isTypeSupported(t)
      );
      const rec = new MediaRecorder(stream, mime ? { mimeType: mime } : undefined);
      recorder = rec;
      rec.ondataavailable = (event) => {
        if (event.data.size) chunks.push(event.data);
      };
      rec.onerror = () => {
        if (request !== generation) return;
        clear();
        state('error', 'S’ha interromput la gravació. Torna-ho a provar.');
      };
      rec.onstop = () => {
        if (request !== generation) return;
        stream.getTracks().forEach((t) => t.stop());
        clearInterval(clock);
        if (!chunks.length) {
          state('error', 'No s’ha enregistrat cap so. Torna-ho a provar.');
          return;
        }
        const type = rec.mimeType || chunks[0].type;
        const ext = type.includes('mp4') ? 'm4a' : type.includes('ogg') ? 'ogg' : 'webm';
        file = new File(
          chunks,
          'Gravació ' + new Date().toISOString().slice(0, 19).replaceAll(':', '-') + '.' + ext,
          { type }
        );
        url = URL.createObjectURL(file);
        $('record-player').src = url;
        state('ready', 'Escolta la gravació abans de continuar.');
      };
      rec.start();
      const start = performance.now();
      state('recording', 'Gravant…');
      clock = setInterval(() => {
        const elapsed = (performance.now() - start) / 1000;
        $('record-clock').textContent = WaveEditor.clock(elapsed);
        if (elapsed >= 3600 && rec.state === 'recording') rec.stop();
      }, 200);
    } catch (error) {
      if (request !== generation) return;
      clear();
      state(
        'error',
        error.name === 'NotAllowedError'
          ? 'No hi ha permís per al micròfon. Revisa els permisos del navegador.'
          : 'No s’ha pogut obrir el micròfon. Comprova que estigui disponible.'
      );
    }
  }
  $('record-button').hidden = !(navigator.mediaDevices?.getUserMedia && window.MediaRecorder);
  $('record-button').addEventListener('click', () => {
    AppPlayer.pause(true);
    dialog.showModal();
    begin();
  });
  $('record-close').addEventListener('click', () => dialog.close());
  $('record-retry').addEventListener('click', begin);
  $('record-stop').addEventListener('click', () => {
    if (recorder?.state === 'recording') recorder.stop();
  });
  $('record-use').addEventListener('click', () => {
    const take = file;
    dialog.close();
    if (take) window.Fonetica.loadFile(take);
  });
  dialog.addEventListener('close', clear);
  window.addEventListener('pagehide', clear);
})();
