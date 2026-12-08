const $=s=>document.querySelector(s),$$=s=>[...document.querySelectorAll(s)];
async function api(u,o={}){const r=await fetch(u,o);let d={};try{d=await r.json()}catch(e){}if(!r.ok)throw new Error(d.error||r.statusText);return d}
const post=(u,b)=>api(u,{method:"POST",headers:{"Content-Type":"application/json"},body:JSON.stringify(b||{})});
function toast(m,k){const t=$("#toast");t.textContent=m;t.classList.toggle("err",k=="err");t.classList.add("show");clearTimeout(t._t);t._t=setTimeout(()=>t.classList.remove("show"),2600)}
function countUp(el,to){const t0=performance.now(),D=1200;(function f(t){const k=Math.min(1,(t-t0)/D),e=1-Math.pow(1-k,3);el.textContent=Math.round(to*e).toLocaleString();if(k<1)requestAnimationFrame(f)})(t0)}
addEventListener("pointermove",e=>{const s=document.body.style;s.setProperty("--x",e.clientX+"px");s.setProperty("--y",e.clientY+"px")},{passive:true});
document.addEventListener("pointerdown",e=>{const b=e.target.closest(".btn");if(!b||b.disabled)return;const r=b.getBoundingClientRect(),s=document.createElement("span"),d=Math.max(r.width,r.height);s.className="ripple";s.style.cssText=`width:${d}px;height:${d}px;left:${e.clientX-r.left-d/2}px;top:${e.clientY-r.top-d/2}px`;b.appendChild(s);setTimeout(()=>s.remove(),650)});
(function(){const els=$$(".rv");if(!("IntersectionObserver" in window)){els.forEach(e=>e.classList.add("in"));return}const io=new IntersectionObserver(es=>es.forEach(x=>{if(x.isIntersecting){x.target.classList.add("in");io.unobserve(x.target)}}),{threshold:.15});els.forEach((e,i)=>{e.style.transitionDelay=(i%4)*90+"ms";io.observe(e)})})();

function ask(msg,label){return new Promise(res=>{const d=$("#cf");$("#cfm").textContent=msg;$("#cfy").textContent=label||"Confirm";const end=v=>{d.close();res(v)};$("#cfy").onclick=()=>end(true);$("#cfn").onclick=()=>end(false);d.oncancel=()=>res(false);d.showModal()})}
const hb=n=>n<1024?n+" B":n<1048576?(n/1024).toFixed(1)+" KB":(n/1048576).toFixed(1)+" MB";
const fmt=s=>{s=Math.floor(s);if(s<60)return s+"s";const m=Math.floor(s/60);if(m<60)return m+"m "+s%60+"s";const h=Math.floor(m/60);return h<24?h+"h "+m%60+"m":Math.floor(h/24)+"d "+h%24+"h"};
const esc=s=>String(s).replace(/[&<>"]/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
