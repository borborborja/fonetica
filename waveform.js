window.WaveEditor = (() => {
  const $=id=>document.getElementById(id);
  let source=null, start=0,end=0,viewStart=0,viewEnd=0, data=null,cursor=null,requestTimer,controller,observer;
  const displayed={};
  const clamp=(v,a,b)=>Math.min(b,Math.max(a,v));
  function clock(t,decimal=false){if(!Number.isFinite(t))return '—';t=decimal?Math.round(t*10)/10:Math.floor(t);const hours=Math.floor(t/3600),minutes=Math.floor(t/60)%60,seconds=t%60;return (hours?String(hours).padStart(2,'0')+':':'')+String(minutes).padStart(2,'0')+':'+(decimal?seconds.toFixed(1).padStart(4,'0'):String(Math.floor(seconds)).padStart(2,'0'));}
  function parse(value){if(!value.trim())return NaN;const parts=value.trim().replace(',','.').split(':').map(Number);if(!parts.length||parts.length>3||parts.some(v=>!Number.isFinite(v)||v<0))return NaN;return parts.reduce((a,b)=>a*60+b,0);}
  function changed(){draw();window.WaveEditor.onRangeChange?.({start,end,duration:end-start});}
  function setRange(a,b){if(!source)return;start=clamp(a,0,source.duration-.1);end=clamp(b,start+.1,source.duration);changed();}
  function draw(){
    if(!source)return;
    const box=$('wave-region').getBoundingClientRect(),w=box.width,h=box.height,dpr=window.devicePixelRatio||1,canvas=$('wave-canvas');
    if(w<=0)return;canvas.width=Math.round(w*dpr);canvas.height=Math.round(h*dpr);const ctx=canvas.getContext('2d');ctx.scale(dpr,dpr);ctx.clearRect(0,0,w,h);
    const span=viewEnd-viewStart,points=data?.peaks || [],a=data?.start || 0,b=data?.end || source.duration;
    const peak=Math.max(.03,...points);const stride=4;
    for(let x=1;x<w;x+=stride){const t=viewStart+(x/w)*span,index=Math.floor((t-a)/(b-a)*points.length),amplitude=points[index]||0;const bar=Math.max(2,(amplitude/peak)*(h-30));ctx.fillStyle=t>=start&&t<=end?'#538b78':'#cedbd2';ctx.beginPath();ctx.roundRect(x,(h-bar)/2,2,bar,1);ctx.fill();}
    const left=clamp((start-viewStart)/span*100,0,100),right=clamp((end-viewStart)/span*100,0,100);
    $('selection-shade').style.left=left+'%';$('selection-shade').style.width=Math.max(0,right-left)+'%';
    for(const [id,t] of [['handle-start',start],['handle-end',end]]){const handle=$(id);handle.hidden=t<viewStart-.001||t>viewEnd+.001;handle.style.left=clamp((t-viewStart)/span*100,0,100)+'%';handle.setAttribute('aria-valuenow',t.toFixed(2));handle.setAttribute('aria-valuemax',source.duration.toFixed(2));handle.setAttribute('aria-valuetext',clock(t,true));}
    const ruler=$('wave-ruler');ruler.replaceChildren();for(let i=0;i<5;i++){const node=document.createElement('span');node.textContent=clock(viewStart+span*i/4,span<20);ruler.append(node);}
    for(const [id,t] of [['range-start',start],['range-end',end]]){displayed[id]=clock(t,true);if(document.activeElement!==$(id))$(id).value=displayed[id];}
    $('selection-caption').textContent='Fragment seleccionat · '+clock(end-start,true);
    $('pan-wrap').hidden=span>=source.duration-.01;$('wave-pan').value=span<source.duration?viewStart/(source.duration-span)*1000:0;
    $('zoom-out').disabled=span>=source.duration-.01;$('zoom-in').disabled=span<=1.01;
    $('wave-cursor').hidden=cursor===null||cursor<viewStart||cursor>viewEnd;if(!$('wave-cursor').hidden)$('wave-cursor').style.left=((cursor-viewStart)/span*100)+'%';
  }
  function requestPeaks(){clearTimeout(requestTimer);controller?.abort();const id=source?.id,a=viewStart,b=viewEnd;if(!id)return;
    requestTimer=setTimeout(async()=>{controller=new AbortController();try{const r=await fetch(`/api/sources/${id}/waveform?start=${a}&end=${b}`,{signal:controller.signal});if(!r.ok)return;const next=await r.json();if(source?.id===id&&viewStart===a&&viewEnd===b){data=next;draw();}}catch(e){if(e.name!=='AbortError')console.warn('Wave preview unavailable');}},180);
  }
  function setView(a,b){const span=clamp(b-a,Math.min(1,source.duration),source.duration);viewStart=clamp(a,0,source.duration-span);viewEnd=viewStart+span;draw();requestPeaks();}
  function zoom(factor){const span=(viewEnd-viewStart)*factor,center=(viewStart+viewEnd)/2;setView(center-span/2,center+span/2);}
  function load(next,selection=null){source=next;start=selection?.start??0;end=selection?.end??next.duration;viewStart=0;viewEnd=next.duration;data=next.waveform;cursor=null;controller?.abort();clearTimeout(requestTimer);$('wave-workspace').hidden=false;requestAnimationFrame(()=>{draw();changed();});}
  document.addEventListener('DOMContentLoaded',()=>{
    observer=new ResizeObserver(()=>draw());observer.observe($('wave-region'));
    for(const id of ['handle-start','handle-end']){
      const handle=$(id);let active=false;
      handle.addEventListener('pointerdown',e=>{if(!source)return;e.preventDefault();active=true;handle.setPointerCapture(e.pointerId);});
      handle.addEventListener('pointermove',e=>{if(!active)return;const box=$('wave-region').getBoundingClientRect();const t=viewStart+clamp((e.clientX-box.left)/box.width,0,1)*(viewEnd-viewStart);if(id==='handle-start')setRange(Math.min(t,end-.1),end);else setRange(start,Math.max(t,start+.1));});
      for(const event of ['pointerup','pointercancel','lostpointercapture'])handle.addEventListener(event,()=>{active=false;});
      handle.addEventListener('keydown',e=>{if(!source)return;let t=id==='handle-start'?start:end;const step=e.shiftKey?1:.1;if(['ArrowLeft','ArrowDown'].includes(e.key))t-=step;else if(['ArrowRight','ArrowUp'].includes(e.key))t+=step;else if(e.key==='Home')t=0;else if(e.key==='End')t=source.duration;else return;e.preventDefault();if(id==='handle-start')setRange(Math.min(t,end-.1),end);else setRange(start,Math.max(t,start+.1));});
    }
    $('wave-canvas').addEventListener('pointerdown',e=>{if(!source)return;const box=$('wave-region').getBoundingClientRect();const t=viewStart+clamp((e.clientX-box.left)/box.width,0,1)*(viewEnd-viewStart);cursor=t;draw();window.WaveEditor.onSeek?.(t);});
    $('zoom-in').addEventListener('click',()=>zoom(.5));$('zoom-out').addEventListener('click',()=>zoom(2));
    $('fit-selection').addEventListener('click',()=>{const padding=Math.max(.2,(end-start)*.08);setView(start-padding,end+padding);});
    $('select-all').addEventListener('click',()=>{setRange(0,source.duration);setView(0,source.duration);});
    $('wave-pan').addEventListener('input',()=>{const span=viewEnd-viewStart;viewStart=Number($('wave-pan').value)/1000*(source.duration-span);viewEnd=viewStart+span;draw();requestPeaks();});
    for(const id of ['range-start','range-end']){
      const apply=()=>{if(!source||$(id).value===displayed[id])return;const t=parse($(id).value);if(Number.isFinite(t))setRange(id==='range-start'?Math.min(t,end-.1):start,id==='range-end'?Math.max(t,start+.1):end);$(id).value=displayed[id];};
      $(id).addEventListener('change',apply);$(id).addEventListener('blur',apply);$(id).addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();apply();$(id).blur();}});
    }
  });
  return {load,range:()=>({start,end}),source:()=>source,position(t){cursor=t;draw();},clock,parse,onRangeChange:null,onSeek:null};
})();
