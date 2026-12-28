window.WaveEditor = (() => {
  const $ = (id) => document.getElementById(id);
  const clamp = (n, min, max) => Math.max(min, Math.min(max, n));
  const displayed = {};
  let source = null,
    start = 0,
    end = 0,
    viewStart = 0,
    viewEnd = 0,
    data = null,
    cursor = null;
  let requestTimer, controller, observer, frame;
  const minDuration = 0.1;

  function clock(t, decimal = false) {
    if (!Number.isFinite(t)) return '—';
    const ticks = Math.max(0, decimal ? Math.round(t * 10) : Math.floor(t) * 10);
    const hours = Math.floor(ticks / 36000),
      minutes = Math.floor(ticks / 600) % 60;
    const two = (v) => String(v).padStart(2, '0');
    return (
      (hours ? two(hours) + ':' : '') +
      two(minutes) +
      ':' +
      two(Math.floor(ticks / 10) % 60) +
      (decimal ? '.' + (ticks % 10) : '')
    );
  }
  function parse(value) {
    const text = value.trim().replace(',', '.');
    if (!/^(?:\d+:){0,2}\d+(?:\.\d+)?$/.test(text)) return NaN;
    const parts = text.split(':').map(Number);
    if (parts.slice(1).some((n) => n >= 60)) return NaN;
    return parts.reduce((a, b) => a * 60 + b, 0);
  }
  function position(t) {
    cursor = t;
    const marker = $('wave-cursor');
    marker.hidden = t === null || t < viewStart || t > viewEnd || viewEnd <= viewStart;
    if (!marker.hidden) marker.style.left = (100 * (t - viewStart)) / (viewEnd - viewStart) + '%';
  }
  function setRange(a, b, follow = null) {
    if (!source) return;
    start = clamp(a, 0, source.duration - minDuration);
    end = clamp(b, start + minDuration, source.duration);
    position(null);
    fields();
    // Pan before updating visibility. Even briefly hiding the focused slider
    // would lose keyboard focus when Home or End moves it beyond the viewport.
    const active = follow === 'handle-start' ? start : follow === 'handle-end' ? end : null;
    if (active !== null && (active < viewStart || active > viewEnd)) {
      const half = (viewEnd - viewStart) / 2;
      setView(active - half, active + half);
    } else {
      updateHandles();
      scheduleDraw();
    }
    window.WaveEditor.onRangeChange?.({ start, end, duration: end - start });
  }
  function fields() {
    for (const [id, t] of [
      ['range-start', start],
      ['range-end', end],
    ]) {
      displayed[id] = clock(t, true);
      if (document.activeElement !== $(id)) $(id).value = displayed[id];
    }
    $('selection-caption').textContent = clock(end - start, true) + ' seleccionats';
  }
  // Keyboard focus and accessibility values must match the new selection
  // immediately, even before the next animation frame redraws the canvas.
  function updateHandles() {
    const span = viewEnd - viewStart;
    const percent = (t) => clamp(((t - viewStart) / span) * 100, 0, 100);
    $('selection-shade').style.left = percent(start) + '%';
    $('selection-shade').style.width = percent(end) - percent(start) + '%';
    for (const [id, t, min, max] of [
      ['handle-start', start, 0, end - minDuration],
      ['handle-end', end, start + minDuration, source.duration],
    ]) {
      const handle = $(id);
      handle.hidden = t < viewStart - 0.001 || t > viewEnd + 0.001;
      handle.style.left = percent(t) + '%';
      handle.setAttribute('aria-valuenow', t.toFixed(2));
      handle.setAttribute('aria-valuemin', min.toFixed(2));
      handle.setAttribute('aria-valuemax', max.toFixed(2));
      handle.setAttribute('aria-valuetext', clock(t, true));
    }
  }
  function scheduleDraw() {
    if (!frame)
      frame = requestAnimationFrame(() => {
        frame = null;
        draw();
      });
  }
  function draw() {
    if (!source) return;
    const box = $('wave-region').getBoundingClientRect(),
      w = box.width,
      h = box.height;
    if (!w || !h) return;
    const canvas = $('wave-canvas'),
      dpr = window.devicePixelRatio || 1;
    const width = Math.round(w * dpr),
      height = Math.round(h * dpr);
    if (canvas.width !== width || canvas.height !== height) {
      canvas.width = width;
      canvas.height = height;
    }
    const ctx = canvas.getContext('2d');
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, w, h);
    const span = viewEnd - viewStart;
    const current = data && data.start <= viewStart && data.end >= viewEnd ? data : source.waveform;
    const points = current.peaks,
      peak = Math.max(0.04, ...points);
    const stride = w < 480 ? 2.75 : 3.6;
    const index = (t) => Math.floor(((t - current.start) / (current.end - current.start)) * points.length);
    for (let x = 0; x < w; x += stride) {
      const t = viewStart + (x / w) * span;
      const a = index(t),
        b = Math.max(a + 1, index(t + (stride / w) * span));
      let amplitude = 0;
      for (let i = a; i < b && i < points.length; i++) amplitude = Math.max(amplitude, points[i] || 0);
      const bar = Math.max(2, (amplitude / peak) * (h - 22));
      ctx.fillStyle = t >= start && t <= end ? '#218271' : '#9aada9';
      ctx.beginPath();
      if (ctx.roundRect) ctx.roundRect(x, (h - bar) / 2, stride * 0.65, bar, 1.1);
      else ctx.rect(x, (h - bar) / 2, stride * 0.65, bar);
      ctx.fill();
    }
    const ruler = $('wave-ruler');
    for (let i = 0; i < 5; i++) {
      if (!ruler.children[i]) ruler.append(document.createElement('span'));
      ruler.children[i].textContent = clock(viewStart + (span * i) / 4, span < 20);
    }
    const full = span >= source.duration - 0.001;
    $('pan-wrap').hidden = full;
    $('wave-pan').value = full ? 0 : (viewStart / (source.duration - span)) * 1000;
    $('zoom-out').disabled = full;
    $('zoom-in').disabled = span <= 1.001;
    position(cursor);
  }
  function requestPeaks() {
    controller?.abort();
    clearTimeout(requestTimer);
    const id = source?.id,
      a = viewStart,
      b = viewEnd;
    if (!id || b - a >= source.duration - 0.001) {
      data = source?.waveform;
      return;
    }
    requestTimer = setTimeout(async () => {
      controller = new AbortController();
      try {
        const r = await fetch('/api/sources/' + id + '/waveform?start=' + a + '&end=' + b, {
          signal: controller.signal,
        });
        if (!r.ok) return;
        const next = await r.json();
        if (source?.id === id && viewStart === a && viewEnd === b) {
          data = next;
          scheduleDraw();
        }
      } catch (e) {
        /* The overview remains usable even if a zoom request was interrupted. */
      }
    }, 170);
  }
  function setView(a, b) {
    const span = clamp(b - a, Math.min(1, source.duration), source.duration);
    viewStart = clamp(a, 0, source.duration - span);
    viewEnd = Math.min(source.duration, viewStart + span);
    updateHandles();
    scheduleDraw();
    requestPeaks();
  }
  function zoom(factor) {
    const span = (viewEnd - viewStart) * factor;
    const center =
      cursor !== null && cursor > viewStart && cursor < viewEnd ? cursor : (viewStart + viewEnd) / 2;
    setView(center - span / 2, center + span / 2);
  }
  function load(next, selection = null) {
    controller?.abort();
    clearTimeout(requestTimer);
    source = next;
    cursor = null;
    if (!next) {
      data = null;
      return;
    }
    viewStart = 0;
    viewEnd = next.duration;
    data = next.waveform;
    setRange(selection?.start ?? 0, selection?.end ?? next.duration);
  }
  function timeAt(event) {
    const box = $('wave-region').getBoundingClientRect();
    return viewStart + clamp((event.clientX - box.left) / box.width, 0, 1) * (viewEnd - viewStart);
  }
  for (const id of ['handle-start', 'handle-end']) {
    const handle = $(id),
      left = id === 'handle-start';
    let drag = null;
    const move = (t, follow = null) =>
      left
        ? setRange(Math.min(t, end - minDuration), end, follow)
        : setRange(start, Math.max(t, start + minDuration), follow);
    handle.addEventListener('pointerdown', (e) => {
      if (!source || e.button !== 0) return;
      e.preventDefault();
      drag = e.pointerId;
      handle.setPointerCapture(drag);
    });
    handle.addEventListener('pointermove', (e) => {
      if (source && e.pointerId === drag) move(timeAt(e));
    });
    for (const name of ['pointerup', 'pointercancel', 'lostpointercapture'])
      handle.addEventListener(name, () => {
        drag = null;
      });
    handle.addEventListener('keydown', (e) => {
      if (!source) return;
      const step = e.shiftKey ? 1 : 0.1;
      let t = left ? start : end;
      if (['ArrowLeft', 'ArrowDown'].includes(e.key)) t -= step;
      else if (['ArrowRight', 'ArrowUp'].includes(e.key)) t += step;
      else if (e.key === 'Home') t = 0;
      else if (e.key === 'End') t = source.duration;
      else return;
      e.preventDefault();
      move(t, id);
    });
  }
  $('wave-canvas').addEventListener('pointerdown', (e) => {
    if (source) window.WaveEditor.onSeek?.(timeAt(e));
  });
  $('zoom-in').addEventListener('click', () => zoom(0.5));
  $('zoom-out').addEventListener('click', () => zoom(2));
  $('fit-selection').addEventListener('click', () => {
    const padding = Math.max(0.2, (end - start) * 0.08);
    setView(start - padding, end + padding);
  });
  $('select-all').addEventListener('click', () => {
    setRange(0, source.duration);
    setView(0, source.duration);
  });
  $('wave-pan').addEventListener('input', () => {
    const span = viewEnd - viewStart,
      a = (Number($('wave-pan').value) / 1000) * (source.duration - span);
    setView(a, a + span);
  });
  for (const id of ['range-start', 'range-end']) {
    const field = $(id);
    function apply() {
      if (!source || field.value === displayed[id]) return;
      const t = parse(field.value);
      if (
        !Number.isFinite(t) ||
        t > source.duration + 0.05 ||
        (id === 'range-start' ? end - t : t - start) < minDuration - 1e-6
      ) {
        window.Fonetica?.error('Revisa els temps. Escriu segons o minuts:segons i tria almenys 0,1 s.');
      } else {
        setRange(id === 'range-start' ? t : start, id === 'range-end' ? t : end);
        window.Fonetica?.error('');
        if (t < viewStart || t > viewEnd) setView(0, source.duration);
      }
      field.value = displayed[id];
    }
    field.addEventListener('change', apply);
    field.addEventListener('blur', apply);
    field.addEventListener('keydown', (e) => {
      if (e.key === 'Enter') {
        e.preventDefault();
        apply();
        field.blur();
      }
      if (e.key === 'Escape') {
        field.value = displayed[id];
        field.blur();
      }
    });
  }
  if (window.ResizeObserver) {
    observer = new ResizeObserver(scheduleDraw);
    observer.observe($('wave-region'));
  } else window.addEventListener('resize', scheduleDraw);
  return {
    load,
    range: () => ({ start, end }),
    source: () => source,
    position,
    clock,
    parse,
    onRangeChange: null,
    onSeek: null,
  };
})();
