"use strict";
(() => {
  const el = id => document.getElementById(id);
  const headers = {"Content-Type":"application/json","X-Nexus-Local":"1"};
  async function post(path, body) {
    return fetch(path,{method:"POST",headers,body:JSON.stringify(body),cache:"no-store"});
  }
  async function session() {
    return fetch("/api/auth/me",{cache:"no-store"});
  }
  function showLogin(message="") {
    el("workspace").hidden=true;
    el("login-panel").hidden=false;
    el("login-status").textContent=message;
  }
  el("login-form").addEventListener("submit",async event=>{
    event.preventDefault();
    const form=event.currentTarget;
    const button=form.querySelector("button");
    button.disabled=true;
    try {
      const result=await post("/api/auth/login",Object.fromEntries(new FormData(form)));
      if(result.ok) location.reload();
      else showLogin(result.status===429?"Too many attempts. Try again in a minute.":result.status===401?"Invalid credentials.":"Sign-in unavailable.");
    } catch {showLogin("Sign-in unavailable.");}
    finally {form.elements.password.value="";button.disabled=false;}
  });
  el("logout").addEventListener("click",async()=>{
    try {
      const response=await post("/api/auth/logout",{});
      if(response.ok) location.reload();
      else el("session-status").textContent="Sign-out failed. Try again.";
    } catch {el("session-status").textContent="Sign-out unavailable. Try again.";}
  });
  async function init(){
    try {
      const response=await session();
      if(!response.ok){showLogin(response.status===401?"":"Authentication unavailable.");return;}
      const user=await response.json();
      window.nexusRole=user.role;
      window.nexusActor='user:'+user.username;
      el("session-user").textContent=user.username+" · "+user.role;
      el("workspace").hidden=false;
      for(const src of ["dashboard.js","monitor.js","tasks.js","planning.js","reviews.js","memory.js"]){
        const script=document.createElement("script");script.src="/static/"+src;document.head.append(script);
      }
      setInterval(async()=>{
        try {const response=await session();if(response.status===401)location.reload();}
        catch {/* Network interruption is not a confirmed logout. */}
      },30000);
    }catch{showLogin("Authentication unavailable.");}
  }
  init();
})();
