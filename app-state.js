(function(root,factory){
  const helpers=factory();
  if(typeof module==='object'&&module.exports)module.exports=helpers;
  if(root)root.AppState=helpers;
})(typeof window==='undefined'?null:window,()=>{
  function formatBytes(bytes){
    if(bytes===null||bytes===undefined||!Number.isFinite(Number(bytes))||Number(bytes)<0)return 'Mida no disponible';
    let value=Number(bytes),unit=0;
    const units=['B','kB','MB','GB'];
    while(value>=1000&&unit<units.length-1){value/=1000;unit++;}
    return value.toLocaleString('ca-ES',{maximumFractionDigits:unit?1:0})+' '+units[unit];
  }

  function createReadinessController({fetchStatus,onState,schedule=setTimeout,cancel=clearTimeout,retryMs=4000}){
    let state={ready:false,checking:false,status:null,reason:'Comprovant si el servidor està preparat…'},pending=null,timer=null,disposed=false;
    const notify=()=>onState({...state});
    function clearRetry(){if(timer!==null){cancel(timer);timer=null;}}
    function refresh(){
      if(disposed)return Promise.resolve({...state});
      if(pending)return pending;
      clearRetry();state={...state,checking:true};notify();
      pending=Promise.resolve().then(fetchStatus).then(status=>{
        state={ready:status.ready===true,checking:false,status,reason:status.ready===true?'':status.ready_reason||'Els models encara no estan preparats al servidor. Comprova la instal·lació dels models.'};
        notify();return {...state};
      },error=>{
        state={...state,ready:false,checking:false,reason:error?.userMessage||'No s’ha pogut comprovar el servei. Reintentant la connexió amb el servidor…'};
        notify();return {...state};
      }).finally(()=>{
        pending=null;
        if(!disposed&&!state.ready)timer=schedule(()=>{timer=null;refresh();},retryMs);
      });
      return pending;
    }
    function dispose(){disposed=true;clearRetry();}
    return {refresh,dispose,current:()=>({...state})};
  }
  return {formatBytes,createReadinessController};
});
