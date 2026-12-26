/* Playback uses the original upload for selection and the exact shared WAV for review. */
window.AppPlayer = (() => {
  const $ = (id) => document.getElementById(id);
  const source = $('source-player'),
    clip = $('shared-player');
  const players = [source, clip];
  let record = null,
    active = null,
    segment = null,
    cursor = null,
    loop = false;
  let frame = null,
    token = 0,
    fallback = null;
  const playing = () => active && !active.paused;

  function sync() {
    const running = playing();
    const following = !!(running && segment?.id === 'follow');
    const continuous = $('play-reading');
    const resume = !running && segment?.id === 'follow';
    const label = following ? 'Pausa' : resume ? 'Continua' : 'Escolta-ho tot';
    continuous.setAttribute('aria-pressed', String(following));
    continuous.querySelector('span').textContent = label;
    continuous.querySelector('use').setAttribute('href', following ? '#i-pause' : '#i-play');
    continuous.title = following
      ? 'Pausa la transcripció'
      : resume
        ? 'Continua la transcripció'
        : 'Escolta tota la transcripció';
    continuous.setAttribute('aria-label', continuous.title);
    $('global-play').setAttribute('aria-label', running ? 'Pausa la reproducció' : 'Reprodueix el fragment');
    $('global-play').innerHTML =
      '<svg class="icon" aria-hidden="true"><use href="#' + (running ? 'i-pause' : 'i-play') + '"/></svg>';
    if (following) ReadingView.follow(active.currentTime);
    else if (!running) ReadingView.setActive(null);
    else ReadingView.setActive(segment?.id || null);
  }
  function position(t, total) {
    const offset =
      active === clip && record?.metadata?.source_id === WaveEditor.source()?.id
        ? record?.clip?.start_seconds || 0
        : 0;
    const time = WaveEditor.clock(t + offset, true) + ' / ' + WaveEditor.clock(total + offset, true);
    if ($('play-time').textContent !== time) $('play-time').textContent = time;
    WaveEditor.position(t + offset);
  }
  function pause(clear = false) {
    token++;
    cancelAnimationFrame(frame);
    for (const player of players) player.pause();
    if (clear) {
      active = null;
      segment = null;
      cursor = null;
    }
    sync();
  }
  function tick() {
    if (!active || active.paused || !segment) return;
    if (active.currentTime >= segment.end) {
      finish();
      return;
    }
    if (segment.id === 'follow') ReadingView.follow(active.currentTime);
    position(active.currentTime, segment.end);
    frame = requestAnimationFrame(tick);
  }
  function finish() {
    if (!segment || !active) return;
    if (loop) {
      play(active, segment.start, segment.end, segment.id);
      return;
    }
    const end = segment.end;
    segment = null;
    cursor = null;
    pause();
    position(end, end);
  }
  function play(player, start, end, id = null, from = start) {
    if (!(end > start)) return;
    pause(true);
    active = player;
    segment = { start, end, id };
    const request = token;
    const seek = () => {
      if (request === token) player.currentTime = Math.max(0, from);
    };
    if (player.readyState) seek();
    else player.addEventListener('loadedmetadata', seek, { once: true });
    player.playbackRate = Number($('playback-speed').value);
    player.preservesPitch = true;
    $('play-label').textContent =
      id === 'follow' ? 'Escoltant la transcripció' : id ? 'Escoltant la frase' : 'Escoltant el fragment';
    player
      .play()
      .then(() => {
        if (request !== token) return;
        sync();
        tick();
      })
      .catch((error) => {
        if (request !== token || error.name === 'AbortError') return;
        if (
          player === source &&
          fallback &&
          (error.name === 'NotSupportedError' || [3, 4].includes(player.error?.code))
        ) {
          const url = fallback;
          fallback = null;
          window.Fonetica.toast('Preparant una còpia per escoltar-la en aquest navegador…');
          source.src = url;
          play(source, start, end, id, from);
          return;
        }
        pause(true);
        window.Fonetica?.error('No s’ha pogut reproduir aquest format. Prova un fitxer WAV o MP3.');
      });
  }
  function preview() {
    if (!WaveEditor.source()) return;
    const { start, end } = WaveEditor.range();
    play(source, start, end);
  }
  function toggle() {
    if (playing()) {
      pause();
      return;
    }
    if (active && segment && active.currentTime >= segment.start && active.currentTime < segment.end) {
      play(active, segment.start, segment.end, segment.id, active.currentTime);
      return;
    }
    if (!WaveEditor.source()) {
      if (record?.audio) play(clip, 0, record.audio.duration_seconds);
      return;
    }
    const { start, end } = WaveEditor.range();
    const from = cursor !== null && cursor >= start && cursor < end ? cursor : start;
    play(source, start, end, null, from);
  }
  function seek(t) {
    if (!WaveEditor.source()) return;
    const wasPlaying = playing();
    pause(true);
    const { start, end } = WaveEditor.range();
    cursor = Math.max(start, Math.min(end, t));
    if (source.readyState) source.currentTime = cursor;
    position(cursor, end);
    if (wasPlaying && cursor < end) play(source, start, end, null, cursor);
  }
  function playSentence(sentence) {
    if (!record?.audio) return;
    if (segment?.id === 'follow' && playing() && ReadingView.isActive(sentence.id)) {
      pause();
      return;
    }
    if (sentence.id && segment?.id === sentence.id && active === clip) {
      toggle();
      return;
    }
    play(
      clip,
      Math.max(0, sentence.start),
      Math.min(sentence.end, record.audio.duration_seconds),
      sentence.id
    );
  }
  function setRecord(next) {
    if (record?.id !== next?.id) pause(true);
    record = next;
    $('play-reading').disabled = !record?.audio;
    if (record?.audio) {
      const src = '/api/jobs/' + record.id + '/audio';
      if (clip.getAttribute('src') !== src) clip.src = src;
    } else if (clip.hasAttribute('src')) {
      clip.removeAttribute('src');
      clip.load();
    }
  }
  function setSource(next) {
    pause(true);
    fallback = next?.id ? '/api/sources/' + next.id + '/preview' : null;
    if (next) source.src = next.audio_url;
    else if (source.hasAttribute('src')) {
      source.removeAttribute('src');
      source.load();
    }
  }
  for (const player of players) {
    player.addEventListener('ended', () => {
      if (active === player) finish();
    });
    player.addEventListener('timeupdate', () => {
      if (active === player && segment && !player.paused && player.currentTime >= segment.end) finish();
    });
  }
  $('global-play').addEventListener('click', toggle);
  $('play-reading').addEventListener('click', () => {
    if (segment?.id === 'follow') toggle();
    else if (record?.audio) play(clip, 0, record.audio.duration_seconds, 'follow');
  });
  $('preview-selection').addEventListener('click', preview);
  $('loop').addEventListener('click', () => {
    loop = !loop;
    $('loop').setAttribute('aria-pressed', String(loop));
  });
  $('playback-speed').addEventListener('change', () => {
    for (const p of players) p.playbackRate = Number($('playback-speed').value);
  });
  return { setRecord, setSource, playSentence, seek, pause, toggle, preview, playing };
})();
