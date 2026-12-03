"""The page that draws the graph of the base.

It is one self-contained HTML file, with no build step and no library. It holds no
data: it asks for a token and then reads ``/v1/graph`` and ``/v1/graph/metrics``
as the agent that owns the token.
"""

from __future__ import annotations

GRAPH_PAGE = r"""<!doctype html>
<html lang="pt-BR">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Hippocampus: grafo da memória</title>
<style>
:root{color-scheme:dark light;--bg:#0f1115;--fg:#e6e8ee;--mut:#8b91a1;--pan:#171a21;--line:#2a2f3a;--acc:#6ea8fe}
@media(prefers-color-scheme:light){:root{--bg:#f6f7f9;--fg:#1c1f26;--mut:#667085;--pan:#fff;--line:#d9dde5;--acc:#2563eb}}
*{box-sizing:border-box}body{margin:0;font:14px system-ui,sans-serif;background:var(--bg);color:var(--fg);display:flex;height:100vh;overflow:hidden}
#side{width:320px;max-width:42vw;background:var(--pan);border-right:1px solid var(--line);overflow:auto;padding:12px;flex:none}
#main{flex:1;position:relative;min-width:0}canvas{width:100%;height:100%;display:block}
h1{font-size:15px;margin:0 0 8px}h2{font-size:12px;text-transform:uppercase;letter-spacing:.06em;color:var(--mut);margin:16px 0 6px}
input,button,select{font:inherit;color:var(--fg);background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:5px 8px}
input[type=text],input[type=password]{width:100%}button{cursor:pointer}button:hover{border-color:var(--acc)}
.row{display:flex;gap:6px;align-items:center;margin:4px 0}.row>*{flex:1}.row>button{flex:none}
.item{padding:3px 4px;border-radius:4px;cursor:pointer;display:flex;justify-content:space-between;gap:8px}.item:hover{background:var(--bg)}
.item span:last-child{color:var(--mut);flex:none}.dot{display:inline-block;width:9px;height:9px;border-radius:50%;margin-right:6px}
.mut{color:var(--mut)}.kpi{display:flex;gap:10px;flex-wrap:wrap}.kpi div{background:var(--bg);border:1px solid var(--line);border-radius:6px;padding:4px 8px}.kpi b{display:block;font-size:16px}
#login{position:absolute;inset:0;display:flex;align-items:center;justify-content:center;background:var(--bg);z-index:5}#login form{width:340px}
#tip{position:absolute;pointer-events:none;background:var(--pan);border:1px solid var(--line);border-radius:6px;padding:4px 8px;display:none;max-width:320px}
#err{color:#e5484d;margin-top:6px}
</style>
</head>
<body>
<div id="login"><form id="lf"><h1>Hippocampus: grafo da memória</h1>
<p class="mut">Cole o token de um agente. Ele fica só nesta aba do navegador e vai apenas para este servidor.</p>
<input type="password" id="tok" placeholder="token" autocomplete="off"><div class="row"><button>Entrar</button></div><div id="err"></div></form></div>
<div id="side">
<h1>Grafo da memória</h1>
<input type="text" id="q" placeholder="Buscar nota…">
<div class="row"><select id="mode"><option value="all">Base inteira</option><option value="near">Vizinhança da nota</option></select>
<select id="depth"><option>1</option><option selected>2</option><option>3</option></select></div>
<div class="row"><label><input type="checkbox" id="orph"> destacar órfãs</label><button id="fit">Centralizar</button><button id="out">Sair</button></div>
<h2>Resumo</h2><div class="kpi" id="kpi"></div>
<h2>Tipos</h2><div id="types"></div>
<h2>Hubs (mais linkadas)</h2><div id="hubs"></div>
<h2>Órfãs</h2><div id="orphans"></div>
<h2>Links quebrados</h2><div id="broken"></div>
<h2>Nota selecionada</h2><div id="sel" class="mut">Clique num nó.</div>
</div>
<div id="main"><canvas id="c"></canvas><div id="tip"></div></div>
<script>
(function(){
var $=function(i){return document.getElementById(i)};
var token=sessionStorage.getItem('hippo_token')||'';
var data={nodes:[],edges:[]},metrics=null,byId={},sel=null,hover=null,hiddenTypes={};
var cv=$('c'),ctx=cv.getContext('2d'),W=0,H=0,dpr=window.devicePixelRatio||1;
var view={x:0,y:0,k:1},alpha=1;
var PAL=['#6ea8fe','#7ee0a1','#f7b267','#e58fb4','#b79cff','#6fd6d6','#e5c15c','#ff8a80','#9aa5b8','#a5d86e'];
var colorOf={};
function col(t){if(!colorOf[t])colorOf[t]=PAL[Object.keys(colorOf).length%PAL.length];return colorOf[t]}
function esc(s){return String(s).replace(/[&<>"]/g,function(c){return{'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]})}
function api(path){return fetch(path,{headers:{Authorization:'Bearer '+token}}).then(function(r){
 if(r.status===401||r.status===403){throw new Error('Token recusado.')}
 if(!r.ok){return r.json().then(function(j){throw new Error((j.error&&j.error.message)||r.statusText)},function(){throw new Error(r.statusText)})}
 return r.json()})}
function resize(){W=cv.clientWidth;H=cv.clientHeight;cv.width=W*dpr;cv.height=H*dpr}
window.addEventListener('resize',function(){resize();draw()});
function load(){
 var near=$('mode').value==='near'&&sel;
 var url='/v1/graph'+(near?'?note='+encodeURIComponent(sel)+'&depth='+$('depth').value:'');
 return Promise.all([api(url),metrics?Promise.resolve(metrics):api('/v1/graph/metrics?top=20')]).then(function(r){
  metrics=r[1];setData(r[0]);panel();$('login').style.display='none'});
}
function setData(g){
 data=g;byId={};
 var n=g.nodes.length,R=Math.sqrt(n)*30;
 g.nodes.forEach(function(d,i){var a=i*2.399963,r=R*Math.sqrt((i+.5)/n);d.x=Math.cos(a)*r;d.y=Math.sin(a)*r;d.vx=0;d.vy=0;byId[d.id]=d;col(d.type)});
 g.edges.forEach(function(e){e.s=byId[e.source];e.t=byId[e.target]});
 alpha=1;moved=false;view={x:W/2,y:H/2,k:Math.min(1,Math.max(.25,600/(R*2+1)))};tick();
}
function rad(d){return 3+Math.sqrt(d.links_in+d.links_out)*1.8}
function step(){
 var N=data.nodes,i,j,a,b,dx,dy,d2,f;
 for(i=0;i<N.length;i++){a=N[i];
  for(j=i+1;j<N.length;j++){b=N[j];dx=a.x-b.x;dy=a.y-b.y;d2=dx*dx+dy*dy+.01;if(d2>90000)continue;f=900/d2;a.vx+=dx*f;a.vy+=dy*f;b.vx-=dx*f;b.vy-=dy*f}
  a.vx-=a.x*.004;a.vy-=a.y*.004}
 data.edges.forEach(function(e){dx=e.t.x-e.s.x;dy=e.t.y-e.s.y;var d=Math.sqrt(dx*dx+dy*dy)+.01;f=(d-60)*.02/d;e.s.vx+=dx*f;e.s.vy+=dy*f;e.t.vx-=dx*f;e.t.vy-=dy*f});
 N.forEach(function(d){if(d.fixed){d.vx=d.vy=0;return}d.vx*=.6;d.vy*=.6;d.x+=d.vx*alpha;d.y+=d.vy*alpha});
 alpha*=.985;
}
var raf=0;
function fit(){var N=data.nodes.filter(function(d){return !hiddenTypes[d.type]});if(!N.length)return;
 var x0=1e9,x1=-1e9,y0=1e9,y1=-1e9;N.forEach(function(d){x0=Math.min(x0,d.x);x1=Math.max(x1,d.x);y0=Math.min(y0,d.y);y1=Math.max(y1,d.y)});
 var k=Math.min(2,Math.max(.1,Math.min((W-60)/(x1-x0+1),(H-60)/(y1-y0+1))));view={x:W/2-(x0+x1)/2*k,y:H/2-(y0+y1)/2*k,k:k}}
var moved=false;
function tick(){if(raf)return;raf=requestAnimationFrame(function(){raf=0;if(alpha>.02){step();step()}if(!moved&&alpha<.5)fit();draw();if(alpha>.02)tick()})}
function nbrs(id){var s={};s[id]=1;data.edges.forEach(function(e){if(e.source===id)s[e.target]=1;if(e.target===id)s[e.source]=1});return s}
function draw(){
 ctx.setTransform(dpr,0,0,dpr,0,0);ctx.clearRect(0,0,W,H);ctx.translate(view.x,view.y);ctx.scale(view.k,view.k);
 var focus=hover||sel,nb=focus?nbrs(focus):null,fg=getComputedStyle(document.body).color,orph=$('orph').checked;
 ctx.lineWidth=1/view.k;
 data.edges.forEach(function(e){if(hiddenTypes[e.s.type]||hiddenTypes[e.t.type])return;
  var on=nb&&(e.source===focus||e.target===focus);
  ctx.globalAlpha=nb?(on?.9:.06):.28;ctx.strokeStyle=on?'#6ea8fe':fg;ctx.beginPath();ctx.moveTo(e.s.x,e.s.y);ctx.lineTo(e.t.x,e.t.y);ctx.stroke()});
 data.nodes.forEach(function(d){if(hiddenTypes[d.type])return;
  var isO=d.links_in+d.links_out===0;
  ctx.globalAlpha=nb&&!nb[d.id]?.15:1;ctx.fillStyle=col(d.type);ctx.beginPath();ctx.arc(d.x,d.y,rad(d),0,6.2832);ctx.fill();
  if(orph&&isO){ctx.strokeStyle='#e5484d';ctx.lineWidth=2/view.k;ctx.stroke();ctx.lineWidth=1/view.k}
  if(d.id===sel){ctx.strokeStyle=fg;ctx.lineWidth=2/view.k;ctx.stroke();ctx.lineWidth=1/view.k}});
 ctx.globalAlpha=1;ctx.fillStyle=fg;ctx.font=(11/view.k)+'px system-ui';
 data.nodes.forEach(function(d){if(hiddenTypes[d.type])return;
  var show=(nb&&nb[d.id])||view.k>1.4||(view.k>.8&&d.links_in>=4);
  if(show){ctx.globalAlpha=nb&&!nb[d.id]?.2:.9;ctx.fillText(d.title,d.x+rad(d)+3,d.y+3)}});
}
function at(px,py){var x=(px-view.x)/view.k,y=(py-view.y)/view.k,best=null,bd=1e9;
 data.nodes.forEach(function(d){if(hiddenTypes[d.type])return;var dx=d.x-x,dy=d.y-y,q=dx*dx+dy*dy,r=rad(d)+3;if(q<r*r&&q<bd){bd=q;best=d}});return best}
var drag=null,pan=null;
cv.addEventListener('mousedown',function(e){var d=at(e.offsetX,e.offsetY);if(d){drag=d;d.fixed=true;alpha=Math.max(alpha,.3);tick()}else{pan={x:e.offsetX-view.x,y:e.offsetY-view.y};moved=true}});
window.addEventListener('mouseup',function(){if(drag){drag.fixed=false;drag=null}pan=null});
cv.addEventListener('mousemove',function(e){
 if(drag){drag.x=(e.offsetX-view.x)/view.k;drag.y=(e.offsetY-view.y)/view.k;alpha=Math.max(alpha,.1);tick();return}
 if(pan){view.x=e.offsetX-pan.x;view.y=e.offsetY-pan.y;draw();return}
 var d=at(e.offsetX,e.offsetY),h=d?d.id:null,t=$('tip');
 if(h!==hover){hover=h;draw()}
 if(d){t.style.display='block';t.style.left=(e.offsetX+14)+'px';t.style.top=(e.offsetY+14)+'px';t.innerHTML='<b>'+esc(d.title)+'</b><br><span class="mut">'+esc(d.type)+' · '+esc(d.id)+' · '+d.links_in+' entram, '+d.links_out+' saem</span>'}else t.style.display='none'});
cv.addEventListener('click',function(e){var d=at(e.offsetX,e.offsetY);select(d?d.id:null)});
cv.addEventListener('wheel',function(e){e.preventDefault();var k=Math.min(6,Math.max(.1,view.k*(e.deltaY<0?1.12:.89))),r=k/view.k;
 moved=true;view.x=e.offsetX-(e.offsetX-view.x)*r;view.y=e.offsetY-(e.offsetY-view.y)*r;view.k=k;draw()},{passive:false});
function select(id){
 sel=id;var box=$('sel');
 if(!id){box.className='mut';box.textContent='Clique num nó.';draw();return}
 var d=byId[id];if(!d){return}
 var outs=[],ins=[];data.edges.forEach(function(e){if(e.source===id)outs.push(e.t);if(e.target===id)ins.push(e.s)});
 function list(a){return a.map(function(n){return '<div class="item" data-id="'+esc(n.id)+'"><span>'+esc(n.title)+'</span><span>'+esc(n.type)+'</span></div>'}).join('')||'<div class="mut">nenhuma</div>'}
 box.className='';box.innerHTML='<b>'+esc(d.title)+'</b><div class="mut">'+esc(d.type)+' · '+esc(d.path)+'</div>'+
  '<div class="row"><button id="nearbtn">Ver vizinhança</button></div><div class="mut">Links que saem ('+outs.length+')</div>'+list(outs)+'<div class="mut">Links que entram ('+ins.length+')</div>'+list(ins);
 $('nearbtn').onclick=function(){$('mode').value='near';load().catch(fail)};
 draw();
}
document.addEventListener('click',function(e){var it=e.target.closest&&e.target.closest('.item[data-id]');if(!it)return;
 var id=it.getAttribute('data-id');if(byId[id]){select(id);center(byId[id])}else{sel=id;$('mode').value='near';load().catch(fail)}});
function center(d){view.x=W/2-d.x*view.k;view.y=H/2-d.y*view.k;draw()}
function items(a,f){return a.map(f).join('')||'<div class="mut">nenhuma</div>'}
function panel(){
 var m=metrics;
 $('kpi').innerHTML=[['notas',m.notes],['links',m.links],['órfãs',m.orphans.count],['grupos',m.groups.count],['quebrados',m.broken_links.count]].map(function(x){return '<div><b>'+x[1]+'</b>'+x[0]+'</div>'}).join('');
 $('types').innerHTML=items(m.clusters.by_type,function(c){return '<div class="item" data-type="'+esc(c.label)+'"><span><i class="dot" style="background:'+col(c.label)+(hiddenTypes[c.label]?';opacity:.25':'')+'"></i>'+esc(c.label)+'</span><span>'+c.notes+(c.orphans?' · '+c.orphans+' órfãs':'')+'</span></div>'});
 $('hubs').innerHTML=items(m.hubs,function(h){return '<div class="item" data-id="'+esc(h.id)+'"><span>'+esc(h.title)+'</span><span>'+h.links_in+'</span></div>'});
 $('orphans').innerHTML=items(m.orphans.notes.slice(0,40),function(o){return '<div class="item" data-id="'+esc(o.id)+'"><span>'+esc(o.title)+'</span><span>'+esc(o.type)+'</span></div>'})+(m.orphans.count>40?'<div class="mut">e mais '+(m.orphans.count-40)+'</div>':'');
 $('broken').innerHTML=items(m.broken_links.links.slice(0,20),function(b){return '<div class="item" data-id="'+esc(b.from)+'"><span>'+esc(b.from)+'</span><span>→ '+esc(b.to)+'</span></div>'});
}
$('types').addEventListener('click',function(e){var it=e.target.closest('.item[data-type]');if(!it)return;var t=it.getAttribute('data-type');hiddenTypes[t]=!hiddenTypes[t];panel();draw();e.stopPropagation()});
$('q').addEventListener('input',function(){var v=$('q').value.toLowerCase();if(!v)return;
 var f=data.nodes.filter(function(d){return d.title.toLowerCase().indexOf(v)>=0||d.id.indexOf(v)>=0})[0];if(f){select(f.id);center(f)}});
$('orph').onchange=draw;$('fit').onclick=function(){moved=false;fit();draw()};
$('mode').onchange=function(){if($('mode').value==='all'||sel)load().catch(fail)};$('depth').onchange=function(){if($('mode').value==='near'&&sel)load().catch(fail)};
$('out').onclick=function(){sessionStorage.removeItem('hippo_token');token='';metrics=null;$('login').style.display='flex'};
function fail(e){$('login').style.display='flex';$('err').textContent=e.message;if(/Token/.test(e.message)){sessionStorage.removeItem('hippo_token')}}
$('lf').addEventListener('submit',function(e){e.preventDefault();token=$('tok').value.trim();$('tok').value='';$('err').textContent='';
 sessionStorage.setItem('hippo_token',token);load().catch(fail)});
resize();if(token){load().catch(fail)}
})();
</script>
</body>
</html>
"""
