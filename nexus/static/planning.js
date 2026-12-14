"use strict";
(() => {
  const el=id=>document.getElementById(id);
  const form=el("planning-form"), review=el("planning-review"), confirm=el("planning-confirm"), send=el("planning-send"), status=el("planning-status");
  let draft=null,busy=false,enabled=false;
  async function api(path,body){
    const res=await fetch(path,{cache:"no-store",...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Nexus-Local":"1"},body:JSON.stringify(body)})});
    if(!res.ok){
      const data=await res.json().catch(()=>({}));
      throw Error(typeof data.detail==="string"?data.detail:"Request failed: "+res.status);
    }
    return res.json();
  }
  function reset(){
    draft=null;review.hidden=true;confirm.checked=false;send.disabled=true;
    el("planning-payload").textContent="";
  }
  function controls(){
    send.disabled=busy||!draft||!confirm.checked||!enabled;
    for(const field of form.elements)field.disabled=busy||!enabled;
    el("planning-discard").disabled=busy;
  }
  async function refresh(){
    const d=await api("/api/planning/status");
    enabled=d.enabled&&["admin","operator"].includes(window.nexusRole);
    status.textContent=d.enabled?d.model+" · "+d.attempts_remaining+" / 5 attempts remaining in rolling 24 hours · "+d.max_output_tokens+" maximum output tokens":"Provider disabled. Configure locally; see docs/AI_PLANNING.md.";
    form.hidden=!enabled;
    if(!enabled)reset();
    const history=el("planning-history");history.replaceChildren();
    for(const row of d.history){
      const p=document.createElement("p");
      p.textContent=new Date(row.created*1000).toLocaleString()+" · "+row.repository+" · "+row.status+" · "+(row.usage?row.usage.total_tokens+" reported tokens":"usage unknown")+" · "+row.id;
      history.append(p);
    }
    controls();
  }
  form.addEventListener("input",reset);
  confirm.addEventListener("change",controls);
  el("planning-discard").addEventListener("click",reset);
  form.addEventListener("submit",async e=>{
    e.preventDefault();if(busy||!enabled)return;
    reset();busy=true;controls();
    try{
      const input={repository:el("planning-project").value,question:el("planning-question").value};
      const commit=el("planning-commit").value.trim(),paths=el("planning-paths").value.split(/\r?\n/).map(x=>x.trim()).filter(Boolean);
      if(commit||paths.length){input.commit=commit;input.paths=paths;}
      const d=await api("/api/planning/preview",input);
      draft={id:d.id,input,hash:d.payload_hash};
      el("planning-destination").textContent=d.endpoint+" · SHA-256 "+d.payload_hash;
      el("planning-payload").textContent=JSON.stringify(d.payload,null,2);
      review.hidden=false;status.textContent="Review the exact payload and confirm before sending.";
    }catch(e){status.textContent=e.message;}finally{busy=false;controls();}
  });
  send.addEventListener("click",async()=>{
    if(busy||!draft||!confirm.checked||!enabled)return;
    const d=draft;busy=true;controls();
    const result=el("planning-result");result.hidden=false;result.textContent="Request in progress…";
    try{
      const response=await api("/api/planning/"+d.id+"/send",{...d.input,payload_hash:d.hash,confirm_public_data:true});
      result.textContent="UNVERIFIED AI SUGGESTIONS — NOT AUTHORIZED FOR EXECUTION\n"+JSON.stringify(response,null,2);
    }catch(e){result.textContent="Request failed or outcome uncertain. Do not automatically retry. "+e.message;}
    finally{reset();busy=false;try{await refresh();}catch(e){status.textContent=e.message;}controls();}
  });
  el("planning-refresh").addEventListener("click",()=>refresh().catch(e=>status.textContent=e.message));
  (async()=>{try{
    const p=await api("/api/projects");
    for(const project of p.projects){const option=document.createElement("option");option.value=project.repository;option.textContent=project.name;el("planning-project").append(option);}
    await refresh();
  }catch(e){status.textContent=e.message;}})();
})();
