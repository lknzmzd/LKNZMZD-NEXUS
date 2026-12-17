"use strict";
(() => {
  const el=id=>document.getElementById(id);
  if(!["operator","reviewer","admin"].includes(window.nexusRole))return;
  const panel=el("memory-panel"),status=el("memory-status"),list=el("memory-list"),form=el("memory-create");
  panel.hidden=false;
  const node=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n;};
  const labels={human_observation:"Human observation — unverified",separate_account_verification:"Separate-account human verification recorded",unverified_ai_hypothesis:"Unverified AI hypothesis"};
  async function api(path,body){
    const res=await fetch(path,{cache:"no-store",...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Nexus-Local":"1"},body:JSON.stringify(body)})});
    if(!res.ok){const d=await res.json().catch(()=>({}));throw Error(typeof d.detail==="string"?d.detail:"Request failed: "+res.status);}
    return res.json();
  }
  let page=1,generation=0,filter={repository:"",q:"",classification:""};
  async function refresh(){
    const ticket=++generation;
    try{
      const data=await api("/api/memory?"+new URLSearchParams({...filter,page:String(page)}));
      if(ticket!==generation)return;
      if(page>1&&!data.items.length){page--;return refresh();}
      list.replaceChildren();
      for(const row of data.items){
        const card=document.createElement("article");card.className="review-finding";card.dataset.memoryId=row.id;
        card.append(node("h3",row.title),node("p",labels[row.classification]),
          node("p",row.repository+" · "+row.owner+" · expires "+new Date(row.expires*1000).toLocaleDateString()),
          node("p",row.body));
        if(row.kind==="review_reference"){
          const s=row.source,e=s.evidence;
          card.append(node("p","Review "+s.review_id+" · revision "+s.revision+" · "+(s.current_revision?"current revision":"historical revision")+" · "+(s.review_decision||"pending")),
            node("p","Commit "+s.commit+" · "+e.path+":"+e.start_line+"–"+e.end_line),
            node("p","Model "+s.model+" · request "+s.request_id),node("pre",e.excerpt),
            node("p","Review acceptance does not verify this hypothesis."));
        }else{
          card.append(node("p","Human-provided provenance: "+row.source));
          if(row.verifier)card.append(node("p","Verification recorded by "+row.verifier+" · "+new Date(row.verified_at*1000).toLocaleString()),
            node("p",row.verification),node("p","Human attestation; NEXUS did not independently test this claim."));
        }
        let busy=false;
        async function act(path,body){
          if(busy)return;
          busy=true;for(const b of card.querySelectorAll("button"))b.disabled=true;
          try{await api(path,body);await refresh();}
          catch(e){status.textContent=e.message+" · Refresh before retrying.";busy=false;for(const b of card.querySelectorAll("button"))b.disabled=false;}
        }
        if(row.kind==="human_note"&&!row.verifier&&row.owner!==window.nexusActor&&["reviewer","admin"].includes(window.nexusRole)){
          const proof=document.createElement("textarea");proof.maxLength=800;proof.setAttribute("aria-label","Verification evidence");
          proof.placeholder="Describe the actual evidence, method and outcome you independently checked";
          const consent=document.createElement("input");consent.type="checkbox";
          const label=document.createElement("label");label.append(consent,document.createTextNode(" Retain my non-sensitive verification record."));
          const b=node("button","Record human verification");b.type="button";
          b.addEventListener("click",()=>{if(!consent.checked||!proof.value.trim()){status.textContent="Evidence and retention consent required.";return;}
            act("/api/memory/"+row.id+"/verify",{content_hash:row.content_hash,verification:proof.value.trim(),confirm_retention:true});});
          card.append(proof,label,b);
        }
        if(row.owner===window.nexusActor||window.nexusRole==="admin"){
          const b=node("button","Delete memory record");b.type="button";
          b.addEventListener("click",()=>{if(window.confirm("Delete this memory record? The original review, if any, remains unchanged."))act("/api/memory/"+row.id+"/delete",{confirm:true});});card.append(b);
        }
        list.append(card);
      }
      el("memory-page").textContent="Page "+data.page+" · "+data.total+" matching records";
      el("memory-prev").disabled=page===1;el("memory-next").disabled=page*data.page_size>=data.total;
      status.textContent=data.total+" retained memory record(s).";
    }catch(e){if(ticket===generation){list.replaceChildren();status.textContent=e.message;}}
  }
  form.addEventListener("submit",async e=>{
    e.preventDefault();const button=form.querySelector("button");
    if(button.disabled||!el("memory-consent").checked)return;
    button.disabled=true;
    try{
      await api("/api/memory",{repository:el("memory-project").value,title:el("memory-title").value.trim(),
        body:el("memory-body").value.trim(),source:el("memory-source").value.trim(),days:Number(el("memory-days").value),confirm_retention:true});
      form.reset();page=1;await refresh();
    }catch(e){status.textContent=e.message;}finally{button.disabled=false;}
  });
  el("memory-filter").addEventListener("submit",e=>{
    e.preventDefault();filter={repository:el("memory-filter-project").value,q:el("memory-query").value,classification:el("memory-classification").value};
    page=1;refresh();
  });
  el("memory-prev").addEventListener("click",()=>{if(page>1){page--;refresh();}});
  el("memory-next").addEventListener("click",()=>{if(page<20){page++;refresh();}});
  el("memory-refresh").addEventListener("click",refresh);
  window.addEventListener("nexus-memory-changed",refresh);
  (async()=>{try{
    const p=await api("/api/projects");
    for(const project of p.projects){
      for(const id of ["memory-project","memory-filter-project"]){
        const opt=node("option",project.name);opt.value=project.repository;el(id).append(opt);
      }
    }
    await refresh();
  }catch(e){status.textContent=e.message;}})();
})();
