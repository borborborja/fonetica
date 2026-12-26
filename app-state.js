(function (root, factory) {
  const helpers = factory();
  if (typeof module === 'object' && module.exports) module.exports = helpers;
  if (root) root.AppState = helpers;
})(typeof window === 'undefined' ? null : window, () => {
  function formatBytes(bytes) {
    if (bytes === null || bytes === undefined || !Number.isFinite(Number(bytes)) || Number(bytes) < 0)
      return 'Mida no disponible';
    let value = Number(bytes),
      unit = 0;
    const units = ['B', 'kB', 'MB', 'GB'];
    while (value >= 1000 && unit < units.length - 1) {
      value /= 1000;
      unit++;
    }
    return value.toLocaleString('ca-ES', { maximumFractionDigits: unit ? 1 : 0 }) + ' ' + units[unit];
  }

  function createReadinessController({
    fetchStatus,
    onState,
    schedule = setTimeout,
    cancel = clearTimeout,
    retryMs = 4000,
  }) {
    let state = {
        ready: false,
        checking: false,
        status: null,
        reason: 'Comprovant si el servidor està preparat…',
      },
      pending = null,
      timer = null,
      disposed = false;
    const notify = () => onState({ ...state });
    function clearRetry() {
      if (timer !== null) {
        cancel(timer);
        timer = null;
      }
    }
    function refresh() {
      if (disposed) return Promise.resolve({ ...state });
      if (pending) return pending;
      clearRetry();
      state = { ...state, checking: true };
      notify();
      pending = Promise.resolve()
        .then(fetchStatus)
        .then(
          (status) => {
            state = {
              ready: status.ready === true,
              checking: false,
              status,
              reason:
                status.ready === true
                  ? ''
                  : status.ready_reason ||
                    'Els models encara no estan preparats al servidor. Comprova la instal·lació dels models.',
            };
            notify();
            return { ...state };
          },
          (error) => {
            state = {
              ...state,
              ready: false,
              checking: false,
              reason:
                error?.userMessage ||
                'No s’ha pogut comprovar el servei. Reintentant la connexió amb el servidor…',
            };
            notify();
            return { ...state };
          }
        )
        .finally(() => {
          pending = null;
          if (!disposed && !state.ready)
            timer = schedule(() => {
              timer = null;
              refresh();
            }, retryMs);
        });
      return pending;
    }
    function dispose() {
      disposed = true;
      clearRetry();
    }
    return { refresh, dispose, current: () => ({ ...state }) };
  }
  function progress(record) {
    const workers = record.workers || {};
    const tracks = ['phoneticxeus', 'whisper'].map((name) => {
      const current = workers[name],
        total = Number(current?.total || record.window_count || 0);
      if (!current) return { label: 'En espera', fraction: 0 };
      const phase = current.phase;
      const label =
        {
          loading: 'Carregant el model…',
          inference: 'Bloc ' + current.current + ' de ' + total,
          saving: 'Desant…',
          done: 'Fet',
          failed: 'No s’ha pogut completar',
        }[phase] || 'En espera';
      return {
        label,
        preview: current.preview || '',
        fraction: phase === 'done' ? 1 : Math.min(0.99, (current.completed || 0) / Math.max(1, total)),
      };
    });
    let percent = tracks.reduce((n, t) => n + t.fraction, 0) * 45;
    if (record.phase === 'reading') percent = 95;
    if (record.status === 'completed') percent = 100;
    return { tracks, percent: Math.round(percent) };
  }

  function flagged(loss, strictness) {
    return loss > 0 && Math.round(loss * 1000) >= (100 - strictness) * 10;
  }

  function srtTime(milliseconds) {
    const pad = (n) => String(n).padStart(2, '0');
    return (
      pad(Math.floor(milliseconds / 3600000)) +
      ':' +
      pad(Math.floor(milliseconds / 60000) % 60) +
      ':' +
      pad(Math.floor(milliseconds / 1000) % 60) +
      ',' +
      String(milliseconds % 1000).padStart(3, '0')
    );
  }

  function subtitles(sentences, text, offset = 0, duration = Infinity) {
    const cues = [];
    let last = 0;
    for (let i = 0; i < sentences.length; i++) {
      const s = sentences[i],
        content = text(s).replace(/\s+/gu, ' ').trim();
      if (!content) continue;
      const start = Math.max(last, Math.round((offset + Math.max(0, s.start)) * 1000));
      const stop = Math.min(s.end, sentences[i + 1]?.start ?? Infinity, duration);
      const end = Math.min(
        Math.round((offset + duration) * 1000),
        Math.max(start + 1, Math.round((offset + stop) * 1000))
      );
      if (end <= start) continue;
      cues.push([cues.length + 1, srtTime(start) + ' --> ' + srtTime(end), content].join('\r\n'));
      last = end;
    }
    return cues.join('\r\n\r\n') + '\r\n';
  }

  function searchKey(text) {
    return String(text ?? '')
      .normalize('NFC')
      .toLocaleLowerCase('ca')
      .trim();
  }
  function profileBounds(sentences, standard) {
    // Derive non-overlapping cuts from original CTC emissions. With an old
    // session only approximate word times may be available.
    const indexed =
      standard?.length && sentences.some((s) => s.words.some((w) => Number.isInteger(w.last_token)));
    let left = -Infinity;
    for (let i = 0; i < sentences.length; i++) {
      const current = sentences[i],
        next = sentences[i + 1];
      let right = Infinity;
      if (next) {
        if (indexed) {
          const last = current.words.findLast((w) => Number.isInteger(w.last_token))?.last_token;
          if (last === undefined) right = left;
          else if (standard[last + 1])
            right = (standard[last].anchor_seconds + standard[last + 1].anchor_seconds) / 2;
        } else right = (current.end + next.start) / 2;
      }
      right = Math.max(left, right);
      current.bounds = { left, right };
      left = right;
    }
  }
  return { formatBytes, createReadinessController, progress, flagged, subtitles, searchKey, profileBounds };
});
