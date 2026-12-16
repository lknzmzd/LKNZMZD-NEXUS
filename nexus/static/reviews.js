"use strict";
(() => {
  const el=id=>document.getElementById(id);
  const panel=el("review-panel"),status=el("review-status"),list=el("review-list");
  if(!["operator","reviewer","admin"].includes(window.nexusRole))return;
  panel.hidden=false;
  const node=(tag,value)=>{const n=document.createElement(tag);n.textContent=value;return n;};
  async function api(path,body){
    const res=await fetch(path,{cache:"no-store",...(body===undefined?{}:{method:"POST",headers:{"Content-Type":"application/json","X-Nexus-Local":"1"},body:JSON.stringify(body)})});
    if(!res.ok){const d=await res.json().catch(()=>({}));throw Error(typeof d.detail==="string"?d.detail:"Request failed: "+res.status);}
    return res.json();
  }
  let generation=0;
  async function refresh(){
    const ticket=++generation;
    try{
      const data=await api("/api/reviews");
      if(ticket!==generation)return;
      list.replaceChildren();
      for(const row of data.items){
        const card=document.createElement("article");card.className="review-finding";
        card.dataset.reviewId=row.id;
        card.append(node("h3",row.revisions.at(-1).record.finding.title),
          node("p",row.state+" · revision "+row.revision+" · "+row.owner),
          node("p","Review ID: "+row.id),node("p","Retained until "+new Date(row.expires*1000).toLocaleDateString()));
        for(const v of row.revisions){
          const r=v.record,f=r.finding,e=f.evidence;
          const history=document.createElement("details");history.open=v.revision===row.revision;
          history.append(node("summary","Revision "+v.revision+" · "+(v.decision||"pending")),
            node("p",r.scope.repository+" @ "+r.scope.commit),
            node("p","Model: "+r.reported_model+" · request "+r.request_id),
            node("p","Payload hash: "+r.payload_hash),node("p","Evidence hash: "+r.evidence_hash),
            node("p","Record hash: "+v.record_hash),node("p","Title: "+f.title),
            node("p","Suggested priority: "+f.priority+" · "+f.category),
            node("p","Unverified hypothesis: "+f.rationale),node("p","Proposal: "+f.proposal),
            node("p","Verify: "+f.verification),node("p","Literal reference: "+e.path+":"+e.start_line+"–"+e.end_line),
            node("pre",e.excerpt),node("p","Unknowns: "+r.unknowns.join(" · ")));
          if(v.decision)history.append(node("p","Decision: "+v.decision+" · "+v.reviewer+" · "+v.note));
          card.append(history);
        }
        const controls=document.createElement("div");controls.className="task-actions";
        let busy=false;
        async function act(path,body){
          if(busy)return;
          busy=true;for(const b of controls.querySelectorAll("button"))b.disabled=true;
          try{await api(path,body);await refresh();}
          catch(e){status.textContent=e.message+" · Refresh before retrying.";busy=false;for(const b of controls.querySelectorAll("button"))b.disabled=false;}
        }
        if(row.state==="pending"&&row.owner!==window.nexusActor&&["reviewer","admin"].includes(window.nexusRole)){
          const note=document.createElement("textarea");note.maxLength=500;note.placeholder="Required non-sensitive review reasoning";note.setAttribute("aria-label","Review reasoning");
          card.append(note);
          for(const decision of ["accepted","rejected"]){
            const b=node("button",decision==="accepted"?"Accept hypothesis for further work":"Reject finding");b.type="button";
            b.addEventListener("click",()=>{if(!note.value.trim()){status.textContent="Enter review reasoning.";return;}
              act("/api/reviews/"+row.id+"/decision",{revision:row.revision,record_hash:row.revisions.at(-1).record_hash,decision,note:note.value.trim()});});
            controls.append(b);
          }
        }
        if(row.owner===window.nexusActor||window.nexusRole==="admin"){
          const b=node("button","Delete review and history");b.type="button";
          b.addEventListener("click",()=>{if(window.confirm("Delete retained review and all revisions?"))act("/api/reviews/"+row.id+"/delete",{confirm:true});});controls.append(b);
        }
        card.append(controls);list.append(card);
      }
      status.textContent=data.items.length+" retained review(s). Human acceptance is not execution approval.";
    }catch(e){if(ticket===generation)status.textContent=e.message;}
  }
  el("review-refresh").addEventListener("click",refresh);
  window.addEventListener("nexus-reviews-changed",refresh);
  refresh();
})();
