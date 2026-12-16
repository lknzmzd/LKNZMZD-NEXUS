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
      if(el("planning-mode").value){if(!commit||!paths.length)throw Error("Evidence review requires an exact commit and at least one file.");input.mode="review";}
      const d=await api("/api/planning/preview",input);
      draft={id:d.id,input,hash:d.payload_hash};
      el("planning-destination").textContent=d.endpoint+" · SHA-256 "+d.payload_hash;
      el("planning-payload").textContent=JSON.stringify(d.payload,null,2);
      review.hidden=false;status.textContent="Review the exact payload and confirm before sending.";
    }catch(e){status.textContent=e.message;}finally{busy=false;controls();}
  });
  function node(tag,value){const n=document.createElement(tag);n.textContent=value;return n;}
  function showFindings(response){
    const target=el("planning-findings");target.replaceChildren();
    const r=response.result;
    if(response.status!=="completed"||r?.assessment_status!=="unverified_hypotheses")return;
    target.append(node("h3","Evidence-checked references · unverified engineering hypotheses"),
      node("p",r.summary),node("p","Scope: "+r.scope.repository+" @ "+r.scope.commit+" · "+r.scope.paths.join(", ")));
    for(const [index,f] of r.findings.entries()){
      const card=document.createElement("article");card.className="review-finding";
      const e=f.evidence;
      card.append(node("h4",f.title),node("p","Suggested priority: "+f.priority+" · "+f.category),
        node("p",f.rationale),node("p","Proposal: "+f.proposal),node("p","Verify: "+f.verification),
        node("p","Literal source match: "+e.path+":"+e.start_line+"–"+e.end_line),
        node("pre",e.excerpt));
      const button=node("button","Prepare editable task draft");button.type="button";
      button.addEventListener("click",()=>{
        const task=el("task-form");
        if(task.hidden||el("task-submit").disabled){status.textContent="Task editor not ready.";return;}
        const title=task.elements.namedItem("title"),description=task.elements.namedItem("description");
        if(title.value.trim()||description.value.trim()){status.textContent="Save or clear the existing task draft first.";return;}
        const repository=el("task-repository");
        if(!Array.from(repository.options).some(o=>o.value===r.scope.repository)){status.textContent="Repository no longer available.";return;}
        repository.value=r.scope.repository;
        title.value=f.title;
        description.value=["UNVERIFIED AI HYPOTHESIS — human review required","Suggested priority: "+f.priority+" / "+f.category,
          "Planning request: "+response.id,"Commit: "+r.scope.commit,"Reference: "+e.path+":"+e.start_line+"-"+e.end_line,
          "Blob: "+e.blob_sha,"Rationale: "+f.rationale,"Proposed work: "+f.proposal,"Verification: "+f.verification].join("\n");
        task.elements.namedItem("max_cost_cents").value="0";
        el("task-status").textContent="Editable draft only. Review all fields, then create a pending task manually. No approval or execution.";
        title.focus();task.scrollIntoView({block:"start"});
      });
      card.append(button);
      const receipt=response.review_receipts?.[index];
      if(receipt){
        const label=document.createElement("label"), consent=document.createElement("input");
        consent.type="checkbox";
        label.append(consent,document.createTextNode(" I confirm this finding and excerpt are non-sensitive public data; retain them and share with local reviewers."));
        const submit=node("button","Submit for independent review");submit.type="button";submit.disabled=true;
        const revise=node("button","Revise rejected review");revise.type="button";revise.disabled=true;
        const feedback=node("p","");
        let submitting=false,consumed=false;
        const update=()=>{submit.disabled=revise.disabled=!consent.checked||submitting||consumed;};
        consent.addEventListener("change",update);
        async function retain(revision){
          if(!consent.checked||submitting||consumed)return;
          submitting=true;update();
          try{
            let path="/api/reviews",body={receipt,confirm_public_retention:true};
            if(revision){
              const rows=(await api("/api/reviews")).items.filter(x=>x.owner===window.nexusActor&&x.state==="rejected"&&x.repository===r.scope.repository);
              if(!rows.length)throw Error("No rejected reviews for this repository.");
              const options=rows.map(x=>x.id+" (revision "+x.revision+")").join("\n");
              const id=window.prompt("Enter the ID of the rejected review to revise:\n"+options);
              if(id===null)return;
              const row=rows.find(x=>x.id===id.trim());
              if(!row)throw Error("Select an exact rejected review ID.");
              path+="/"+row.id+"/revise";body.expected_revision=row.revision;
            }
            const result=await api(path,body);consumed=true;
            feedback.textContent="Submitted review "+result.id+" · pending independent decision.";
            window.dispatchEvent(new Event("nexus-reviews-changed"));
          }catch(e){feedback.textContent=e.message;}finally{submitting=false;update();}
        }
        submit.addEventListener("click",()=>retain(false));revise.addEventListener("click",()=>retain(true));
        card.append(label,submit,revise,feedback);
      }
      target.append(card);
    }
    if(!r.findings.length)target.append(node("p","No supported findings proposed. This does not certify the selected files."));
    target.append(node("h4","Unknowns and limitations"));
    for(const unknown of r.unknowns)target.append(node("p",unknown));
  }
  send.addEventListener("click",async()=>{
    if(busy||!draft||!confirm.checked||!enabled)return;
    const d=draft;busy=true;controls();
    el("planning-findings").replaceChildren();
    const result=el("planning-result");result.hidden=false;result.textContent="Request in progress…";
    try{
      const response=await api("/api/planning/"+d.id+"/send",{...d.input,payload_hash:d.hash,confirm_public_data:true});
      result.textContent="UNVERIFIED AI SUGGESTIONS — NOT AUTHORIZED FOR EXECUTION\n"+JSON.stringify({...response,review_receipts:undefined},null,2);
      showFindings(response);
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
