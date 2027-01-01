/* Field Guide detail panel: one side panel shared by index.html and architecture.html.
   Anything with a data-ref attribute opens it. A ref is a graph node id (footprint/graph.py: project:, cluster:, ns:,
   fn:, sql:, ...) or one of the diagram-only refs that footprint/arch.py puts on the architecture SVG (group:,
   nsgroup:, ingress:, edgep:, ext:, vpn:, psa, internet, corp, rel:<type>|<from>|<to>), plus finding:<id> and
   change:<category>/<project>/<name>. Read-only: every fact comes from the snapshot; nothing is classified here. */
(function(){
'use strict';
const esc=s=>String(s??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
const KINDS={project:['Project','--muted'],cluster:['GKE cluster','--k-gke'],ns:['Namespace','--k-gke'],lb:['Load balancer','--k-net'],
  connector:['VPC connector','--k-net'],psc:['PSC endpoints','--k-ext'],topic:['Pub/Sub topic','--k-pubsub'],fn:['Cloud Function','--k-fn'],
  run:['Cloud Run','--k-run'],sql:['Cloud SQL','--k-sql'],redis:['Memorystore Redis','--k-redis'],spanner:['Spanner','--k-spanner'],
  composer:['Composer','--k-composer'],gae:['App Engine','--muted'],secret:['Secret','--k-secret'],tool:['Istio mesh','--k-net'],
  group:['Group','--muted'],nsgroup:['App namespaces','--k-gke'],ingress:['Ingress gateway','--k-net'],edgep:['Edge provider','--k-ext'],
  internet:['Outside GCP','--muted'],corp:['Outside GCP','--muted'],vpn:['HA VPN','--k-net'],psa:['Private Service Access','--k-net'],
  ext:['External SaaS','--k-ext'],topics:['Pub/Sub topics','--k-pubsub'],glb:['Global HTTPS LBs','--k-net'],rel:['Link','--muted'],
  finding:['Finding','--muted'],change:['Change','--muted'],wl:['Workload','--k-gke']};
const SVCK=['fn','run','sql','redis','spanner','composer','gae'];
const WLK={deploy:'Deployment',sts:'StatefulSet',ds:'DaemonSet'};
const SVCN={fn:'Cloud Functions',run:'Cloud Run',sql:'Cloud SQL',redis:'Memorystore Redis',spanner:'Spanner',composer:'Composer',gae:'App Engine'};
const GRAPH_KINDS=new Set(['project','cluster','ns','lb','connector','psc','topic','secret','tool',...SVCK]);
const SOLID='<svg class="fgp-ln" width="30" height="8" aria-hidden="true"><path d="M0 4H30" stroke="currentColor" stroke-width="1.6"/></svg>';
const DASHED='<svg class="fgp-ln" width="30" height="8" aria-hidden="true"><path d="M0 4H30" stroke="currentColor" stroke-width="1.4" stroke-dasharray="5 4"/></svg>';

// Hash-friendly encoding: keeps : / | @ readable (none of them is "!", which separates the panel ref in index.html)
function encRef(r){return encodeURIComponent(r).replace(/%3A/g,':').replace(/%2F/g,'/').replace(/%7C/g,'|').replace(/%40/g,'@')}
function split(ref){const i=ref.indexOf(':');return i<0?[ref,'']:[ref.slice(0,i),ref.slice(i+1)]}
const cut=(s,ch)=>{const i=s.indexOf(ch);return i<0?[s,'']:[s.slice(0,i),s.slice(i+1)]};
const byName=(a,b)=>a.name.localeCompare(b.name);
const wl=v=>v.deploy+v.sts;
const plural=(n,w,ws)=>`${n} ${n===1?w:(ws||w+'s')}`;
// One row per Service: a Service with several forwarding rules (e.g. one per port) shows up once, with a count
function uniqLbs(lbs){const m=new Map();lbs.forEach(l=>{const k=`${l.service}|${l.external}|${l.region}`;m.set(k,{...l,n:(m.get(k)?.n||0)+1})});
  return [...m.values()].sort((a,b)=>a.service.localeCompare(b.service))}
const lbWhy=l=>`${l.external?'external':'internal'} L4 · ${l.region}${l.n>1?` · ${l.n} forwarding rules`:''}`;

// Who to email about a team: team distribution lists from overrides.yaml `contacts:` (copied from the Platform
// Services communication page), else the namespace owner groups. People's names stay on that page.
function teamContact(s,tid){
  const t=(s.teams||[]).find(x=>x.id===tid);if(!t)return null;
  const cs=t.contacts||[],emails=[...new Set(cs.filter(c=>c.email).map(c=>c.email))];
  const d=t.department?(s.departments||[]).find(x=>x.id===t.department):null;
  const dept=d?{id:d.id,name:d.name,lists:(d.contacts||[]).filter(c=>c.email&&!emails.includes(c.email))}:null;   // department-wide lists
  return {t,emails,groups:t.groups||[],listed:cs.length>0,areas:cs.map(c=>c.area),dept,src:s.contacts?.source||null};
}
const mailto=(to,subject,body)=>`mailto:${to.map(encodeURIComponent).join(',')}${subject||body?'?'+[subject&&'subject='+encodeURIComponent(subject),body&&'body='+encodeURIComponent(body)].filter(Boolean).join('&'):''}`;

function FGPanel(o){
  let el=null,cur=null,stack=[],opener=null,G=null,GS=null,IDX=null,IS=null,shown=null;  // shown: change already in the callout
  const S=()=>o.S();
  const link=(v,a)=>o.link(v,a);

  /* ---------- lookups (memoized per snapshot object) ---------- */
  function graph(){
    const s=S();if(G&&GS===s)return G;GS=s;
    // null-prototype maps: refs can come from the URL hash, so "constructor" or "__proto__" must not hit Object.prototype
    const N=Object.assign(Object.create(null),s.graph?.nodes||{}),fwd=Object.create(null),rev=Object.create(null);
    (s.graph?.edges||[]).forEach(([a,b,k,w])=>{(fwd[a]=fwd[a]||[]).push({id:b,k,w});(rev[b]=rev[b]||[]).push({id:a,k,w})});
    return G={N,fwd,rev};
  }
  function idx(){
    const s=S();if(IDX&&IS===s)return IDX;IS=s;
    const dom=Object.create(null),team=Object.create(null);(s.domains||[]).forEach(d=>dom[d.id]=d);(s.teams||[]).forEach(t=>team[t.id]=t);
    return IDX={dom,team};
  }
  const domName=d=>d?(idx().dom[d]?.name||d):'';
  const cluster=a=>{const [p,n]=cut(a,'/');return S().clusters.find(c=>c.project===p&&c.name===n)};
  const item=(k,a)=>{const [p,n]=cut(a,'/');return [p,(S().projects[p]?.services?.[k]||[]).find(x=>x.name===n)]};

  /* ---------- small renderers ---------- */
  const env=e=>e?`<span class="fgp-env${e==='prod'?' prod':''}">${esc(e)}</span>`:'';
  const btn=(ref,label,title)=>`<button type="button" class="fgp-ref" data-pref="${esc(ref)}"${title?` title="${esc(title)}"`:''}>${esc(label??refLabel(ref))}</button>`;
  const a=(href,label)=>`<a href="${esc(href)}">${esc(label)}</a>`;
  const team=id=>{if(!id)return '';const t=idx().team[id];return a(link('teams',id),t?t.name:id)};
  // 'Contact' fact row: the team's lists, or its owner group when the page lists no address for it
  function contact(tid){
    const c=tid&&teamContact(S(),tid);if(!c)return null;
    const ml=e=>`<a href="${esc(mailto([e]))}">${esc(e)}</a>`;
    const page=c.src?.url?`names on the <a href="${esc(c.src.url)}" target="_blank" rel="noopener">contacts page</a>`:'';
    const why=(...xs)=>{xs=xs.filter(Boolean);return xs.length?`<div class="fgp-why">${xs.join(' · ')}</div>`:''};
    if(c.emails.length)return ['Contact',c.emails.map(ml).join(', ')+why(page)];
    if(c.groups.length)return ['Contact',c.groups.map(ml).join(', ')+why(c.listed?'owner group (no team address on the contacts page)':'owner group (team not on the contacts page)',page)];
    return ['Contact','<span class="fgp-warn">No team address known</span>'+why(page)];
  }
  function dept(tid){ // 'Department' row: the contacts-page group the team sits in, and its department-wide lists
    const c=tid&&teamContact(S(),tid);if(!c?.dept)return null;
    return ['Department',esc(c.dept.name)+(c.dept.lists.length?`<div class="fgp-why">department lists: ${c.dept.lists.map(l=>`<a href="${esc(mailto([l.email]))}" title="${esc(l.area)}">${esc(l.email)}</a>`).join(', ')}</div>`:'')];
  }
  const sec=(h,body,n)=>body?`<section class="fgp-sec"><h3>${esc(h)}${n!=null?` <small>${n}</small>`:''}</h3>${body}</section>`:'';
  const facts=rows=>{rows=rows.filter(r=>r&&r[1]!=null&&r[1]!==''&&r[1]!==false);
    return rows.length?`<dl class="fgp-facts">${rows.map(([k,v])=>`<dt>${esc(k)}</dt><dd>${v}</dd>`).join('')}</dl>`:''};
  const note=(h,cls='')=>`<p class="fgp-note ${cls}">${h}</p>`;
  function list(items,cap=25){
    if(!items.length)return '';
    const ul=xs=>`<ul class="fgp-list">${xs.join('')}</ul>`;
    return ul(items.slice(0,cap))+(items.length>cap?`<details class="fgp-more"><summary>${items.length-cap} more</summary>${ul(items.slice(cap))}</details>`:'');
  }
  const li=(ref,label,why,inf)=>`<li${inf?' class="inf"':''}>${btn(ref,label)}${why?` <span class="fgp-why">${why}</span>`:''}</li>`;
  const kindTag=k=>{const [l,c]=KINDS[k]||[k,'--muted'];return `<span class="fgp-kk" style="--c:var(${c})">${esc(l)}</span>`};

  function refLabel(ref){
    const [t,arg]=split(ref),g=graph(),s=S();
    if(g.N[ref])return g.N[ref].n;
    if(t==='project')return arg;
    if(t==='cluster'||t==='ingress'){const n=cut(arg,'/')[1];return t==='ingress'?`Ingress gateway · ${n}`:n}
    if(t==='nsgroup'){const [p,r]=cut(arg,'/'),[c,d]=cut(r,'/');return `${d?domName(d):'Unmapped'} namespaces · ${c}`}
    if(t==='ext')return (s.network?.psc||[]).find(x=>x.external===arg)?.name||arg;
    if(t==='edgep')return (s.network?.edge||[]).find(e=>e.id===arg)?.name||arg;
    if(t==='internet')return 'Internet';
    if(t==='corp')return 'Corporate network';
    if(t==='vpn')return `HA VPN ${arg}`;
    if(t==='psa')return 'Private Service Access';
    if(t==='group'){const [k,r]=cut(arg,':');return `${SVCN[k]||k} in ${cut(r,':')[0]}`}
    if(t==='topics')return `Pub/Sub topics in ${arg}`;
    if(t==='glb')return `Global HTTPS LBs in ${arg}`;
    if(t==='finding')return (s.findings||[]).find(f=>f.id===arg)?.title||arg;
    if(t==='wl')return arg.split('/').pop();
    return cut(arg,'/')[1]||arg||ref;
  }
  function spec(k,i){
    const r=i.region||i.location||'';
    if(k==='fn')return [i.trigger,i.runtime,i.state&&i.state!=='ACTIVE'?i.state:'',i.ingress==='all'?'ingress: all':'',r].filter(Boolean).join(' · ');
    if(k==='sql')return [i.version,i.ha===true?'HA':i.ha===false?'zonal':'',i.vcpu?i.vcpu+' vCPU':'',i.replicaOf?'replica of '+i.replicaOf:'',r].filter(Boolean).join(' · ');
    if(k==='redis')return [({STANDARD_HA:'Standard HA',BASIC:'Basic'})[i.tier]||i.tier,i.sizeGb?i.sizeGb+' GB':'',i.version?'Redis '+i.version:'',r].filter(Boolean).join(' · ');
    return r;
  }

  /* ---------- sections every resource can have ---------- */
  function conns(id){
    const g=graph();if(!g.N[id])return '';
    const ord=e=>(e.k==='inf'?1:0);
    const row=e=>{const n=g.N[e.id];return `<li${e.k==='inf'?' class="inf"':''}>${n?kindTag(n.k):''}${btn(e.id,n?n.n:e.id)} <span class="fgp-why">${esc(e.w)}${e.k==='inf'?' · inferred':''}</span></li>`};
    const sorted=xs=>xs.slice().sort((x,y)=>ord(x)-ord(y)||(g.N[x.id]?.n||'').localeCompare(g.N[y.id]?.n||''));
    const out=sorted(g.fwd[id]||[]),inn=sorted(g.rev[id]||[]);
    return sec('Depends on',list(out.map(row)),out.length)+sec('Depended on by',list(inn.map(row)),inn.length);
  }
  function findings(pred){
    const fs=(S().findings||[]).filter(pred);if(!fs.length)return '';
    return sec('Findings',fs.map(f=>`<div class="fgp-f"><span class="fgp-sev ${esc(f.sev)}">${esc(f.sev)}</span><div><b>${esc(f.title)}</b><div class="fgp-mut">${esc(f.detail)}</div>
      ${f.accepted?`<div class="fgp-mut"><b>Accepted</b> by ${esc(f.accepted.owner)}${f.accepted.until?` until ${esc(f.accepted.until)}`:''}: ${esc(f.accepted.reason)}</div>`:''}
      ${f.stale?`<div class="fgp-warn">Not re-checked today (${esc(f.stale.reason)}); last seen ${esc(f.stale.lastSeen)}.</div>`:''}</div></div>`).join(''),fs.length);
  }
  const fById=id=>f=>f.link==='#blast/'+id;
  function changes(pred){
    const same=c=>shown&&c.change===shown.change&&c.category===shown.category&&c.project===shown.project&&c.name===shown.name;
    const D=o.diff?.();const cs=(D?.changes||[]).filter(c=>pred(c)&&!same(c));if(!cs.length)return '';
    return sec(`Changed since ${D.from}`,cs.map(c=>`<div class="fgp-chg"><span class="w ${esc(c.change)}">${esc(c.change)}</span> ${esc(c.category==='finding'?c.name:(c.detail||c.name))}</div>`).join(''),cs.length);
  }
  function chgRef(c){
    const p=c.project||'',n=c.name||'';
    if(c.category==='project')return 'project:'+n;
    if(c.category==='cluster')return `cluster:${p}/${n}`;
    if(c.category==='namespace'){const [cl,ns]=n.split(' › ');return `ns:${p}/${cl}/${ns}`}
    if(c.category==='shared')return `cluster:${p}/${n.split(' › ')[0]}`;
    if(SVCK.includes(c.category))return `${c.category}:${p}/${n}`;
    if(c.category==='finding'){const f=(S().findings||[]).find(f=>f.title===n&&(f.project||'')===p);if(f)return 'finding:'+f.id}
    return `change:${c.category}/${p}/${n}`;
  }
  const chgFor=ref=>c=>chgRef(c)===ref;
  const acts=(...xs)=>xs.filter(Boolean);
  // "Email team" on a finding: a draft to the team's lists (or owner group), with the finding and a link back
  function mailAct(f){
    const c=f.team&&teamContact(S(),f.team),to=c?(c.emails.length?c.emails:c.groups):[];if(!to.length)return null;
    const url=new URL(`index.html#teams/${encodeURIComponent(f.team)}!finding:${encRef(f.id)}`,location.href).href;   // overview has no panel
    return ['Email team',mailto(to,`[Field Guide] ${f.title}`,`${f.detail}\n\nSeverity: ${f.sev}${f.env?` (${f.env})`:''}\nFinding id: ${f.id}\nDetails: ${url}\n`)];
  }
  const blastAct=id=>graph().N[id]?['Blast radius',link('blast',id)]:null;
  const teamAct=id=>id&&idx().team[id]?['Team page',link('teams',id)]:null;
  const missing=ref=>({missing:true,title:refLabel(ref),body:note(`Not in the ${esc(S().meta.snapshotDate)} snapshot. It may have been removed or renamed.`,'fgp-empty')});

  /* ---------- graph resources ---------- */
  const R=Object.create(null);
  R.project=(p,ref)=>{
    const s=S(),P=s.projects[p];if(!P)return missing(ref);
    const g=graph(),lbs=P.lbs||{},k8=lbs.k8s||[];
    const cls=s.clusters.filter(c=>c.project===p);
    const svc=SVCK.filter(k=>(P.services[k]||[]).length).map(k=>sec(SVCN[k],list(P.services[k].slice().sort(byName).map(i=>li(`${k}:${p}/${i.name}`,i.name,esc(spec(k,i))))),P.services[k].length)).join('');
    const users=new Set();
    Object.entries(g.N).forEach(([id,n])=>{if(id!==ref&&n.p!==p)return;(g.rev[id]||[]).forEach(e=>{if(e.k==='inf'&&g.N[e.id]?.k==='ns')users.add(e.id)})});
    const lbTxt=[k8.length&&`${k8.length} Kubernetes L4 (${k8.filter(x=>x.external).length} external)`,lbs.globalExternal&&`${lbs.globalExternal} global external HTTPS`,
      lbs.regionalExternal&&`${lbs.regionalExternal} regional external`,lbs.internal&&`${lbs.internal} internal`].filter(Boolean).join(' · ');
    const host=s.network?.vpcHost===p;
    return {kind:'project',title:p,env:P.env,meta:esc([domName(P.domain),(P.folders||[]).join(' › ')].filter(Boolean).join(' · ')),
      body:(host?note('Shared VPC host: the network, firewall rules, VPN, PSC endpoints and VPC connectors live here.'):'')
        +facts([['App',esc(domName(P.domain))],['Team',team(P.team)],dept(P.team),contact(P.team),['Note',esc(P.note)],['Labels',esc(Object.entries(P.labels||{}).map(([k,v])=>`${k}=${v}`).join(', '))],['Load balancers',esc(lbTxt)]])
        +sec('GKE clusters',list(cls.map(c=>li(`cluster:${p}/${c.name}`,c.name,esc(`${c.location} · ${Object.values(c.namespaces).reduce((n,v)=>n+wl(v),0)} workloads`)))),cls.length)
        +svc
        +sec('Linked by name from',list([...users].sort().map(id=>li(id,g.N[id].n,esc(g.N[id].sub||''),true)))+(users.size?note('Dashed: these namespaces belong to the same app and environment. Inferred from names, not observed traffic.'):''),users.size)
        +findings(f=>f.project===p)+changes(c=>c.project===p),
      acts:acts(blastAct(ref),teamAct(P.team))};
  };
  R.cluster=(arg,ref)=>{
    const s=S(),c=cluster(arg);if(!c)return missing(ref);
    const nss=Object.entries(c.namespaces),apps=nss.filter(([,v])=>!v.system).sort((x,y)=>wl(y[1])-wl(x[1]));
    const tot=nss.reduce((n,[,v])=>n+wl(v),0),meshed=apps.filter(([,v])=>v.mesh).length;
    const edges={};(s.network?.edge||[]).forEach(e=>edges[e.id]=e.name);
    const ef=c.ingressFrom;
    const ing=ef===undefined?note('Firewall rules were not read for this cluster in this run, so the path from the internet is not verified.','fgp-warn')
      :(Object.entries(ef.edges||{}).map(([id,rules])=>`<div class="fgp-row">${btn('edgep:'+id,edges[id]||id)} <span class="fgp-why">tcp/443 via ${rules.map(esc).join(', ')}</span></div>`).join('')
        ||note('No edge provider rule reaches its nodes on 443.'))
       +(ef.open?.length?note(`<b>Open to the internet</b> (0.0.0.0/0 or a public /8 or wider): ${ef.open.map(esc).join(', ')}`,'fgp-bad'):'');
    const tools=(s.sharedTools||[]).filter(t=>c.tools?.[t.id]).map(t=>`<li>${a(link('shared',t.id),t.name)} <span class="fgp-why">${esc([(c.tools[t.id].versions||[]).join(', '),plural(c.tools[t.id].workloads,'workload')].filter(Boolean).join(' · '))}</span></li>`);
    const nsLbs=uniqLbs((s.projects[c.project]?.lbs?.k8s||[]).filter(l=>c.namespaces[l.service.split('/')[0]]));
    return {kind:'cluster',title:c.name,env:c.env,meta:esc(`${c.project} · ${c.location}`),
      body:facts([['Project',btn('project:'+c.project,c.project)],['Location',esc(c.location)],['Kind',esc(c.kind||'')],['State',c.state==='RUNNING'?esc(c.state):`<span class="fgp-warn">${esc(c.state)}</span>`],
          ['Node pools',esc(c.nodePools)],['Workloads',esc(`${tot} (${plural(apps.length,'app namespace')}, ${nss.length-apps.length} system)`)],
          ['Mesh',c.tools?.istio?esc(`${meshed} of ${apps.length} app namespaces have sidecar injection`):'No Istio on this cluster']])
        +sec('Reachable from the internet',ing)
        +sec('Shared tools',list(tools),tools.length)
        +sec('App namespaces',list(apps.map(([n,v])=>li(`ns:${c.project}/${c.name}/${n}`,n,esc([plural(wl(v),'workload'),domName(v.domain),v.team?idx().team[v.team]?.name||v.team:'',v.mesh?'mesh':''].filter(Boolean).join(' · '))))),apps.length)
        +sec('Kubernetes load balancers',list(nsLbs.map(l=>{const id=`lb:${c.project}/${l.service}`;return graph().N[id]?li(id,l.service,esc(lbWhy(l))):`<li>${esc(l.service)} <span class="fgp-why">${esc(lbWhy(l))}</span></li>`})),nsLbs.length)
        +findings(f=>(f.cluster===c.name&&f.project===c.project)||f.link==='#blast/'+ref)+changes(chgFor(ref)),
      acts:acts(blastAct(ref),['Shared tools',link('shared','')])};
  };
  // Workloads of a namespace (snapshot namespaces[].workloads, from 2026-11-13): Deployments and StatefulSets, then
  // DaemonSets (node agents, not counted as app workloads). Cloud Asset Inventory search has no replicas, images or pods.
  const wlSpec=w=>[w.version&&'v'+String(w.version).replace(/^v/,''),w.chart&&'chart '+w.chart,w.created&&'created '+w.created].filter(Boolean).join(' · ');
  const wlRef=(p,cn,ns,w)=>`wl:${p}/${cn}/${ns}/${w.k}/${w.name}`;
  function wlSecs(p,cn,ns,v){
    if(!v.workloads)return note('This snapshot predates workload names (2026-11-13): only counts are known.');
    const ws=v.workloads,app=ws.filter(w=>w.k!=='ds'),ds=ws.filter(w=>w.k==='ds');
    const row=w=>li(wlRef(p,cn,ns,w),w.name,esc([WLK[w.k],wlSpec(w)].filter(Boolean).join(' · ')));
    return sec('Workloads',list(app.map(row),40),app.length)+sec('DaemonSets',list(ds.map(row),15),ds.length);
  }
  R.wl=(arg,ref)=>{
    const [p,r1]=cut(arg,'/'),[cn,r2]=cut(r1,'/'),[ns,r3]=cut(r2,'/'),[k,name]=cut(r3,'/');
    const c=cluster(`${p}/${cn}`),v=c?.namespaces[ns],w=(v?.workloads||[]).find(x=>x.k===k&&x.name===name);
    if(!w)return missing(ref);
    const nsRef=`ns:${p}/${cn}/${ns}`;
    return {kind:'wl',title:name,env:v.env,meta:esc(`${WLK[k]} · ${ns} · ${cn}`),
      body:facts([['Kind',esc(WLK[k])],['Namespace',btn(nsRef,ns)],['Cluster',btn(`cluster:${p}/${cn}`,cn)],['Project',btn('project:'+p,p)],
          ['App',esc(domName(v.domain))],['Team',team(v.team)],contact(v.team),['Version',esc(w.version)],['Helm chart',esc(w.chart)],['Created',esc(w.created)],
          ['Mesh',k==='ds'?'':v.mesh?'Yes (namespace has sidecar injection)':'No']])
        +(k==='ds'?note('A DaemonSet runs one pod per node: a node agent, so it is not counted as an app workload.'):'')
        +note('From Cloud Asset Inventory once a day: replicas, container images and pods are not collected.')
        +findings(f=>f.link==='#blast/'+nsRef),
      acts:acts(blastAct(nsRef),teamAct(v.team))};
  };
  R.ns=(arg,ref)=>{
    const s=S(),[p,r]=cut(arg,'/'),[cn,ns]=cut(r,'/'),c=cluster(`${p}/${cn}`),v=c?.namespaces[ns];
    if(!v)return missing(ref);
    const lbs=uniqLbs((s.projects[p]?.lbs?.k8s||[]).filter(l=>l.service.split('/')[0]===ns));
    const tools=(s.sharedTools||[]).filter(t=>c.tools?.[t.id]&&(t.tenancy!=='mesh'||v.mesh));
    return {kind:'ns',title:ns,env:v.env,meta:esc(`${cn} · ${p}`),
      body:facts([['Cluster',btn(`cluster:${p}/${cn}`,cn)],['Project',btn('project:'+p,p)],['App',esc(domName(v.domain))],
          ['Team',v.team?team(v.team)+(v.teamFrom==='config'?' <span class="fgp-why">set in overrides.yaml: the namespace has no team owner label</span>':v.teamFrom==='team-label'?' <span class="fgp-why">from the namespace <code>team</code> label: no owner group</span>':''):v.ownerLabel?'Owner label names a person, not a team group':'<span class="fgp-warn">No owner group</span>'],
          dept(v.team),contact(v.team),['Workloads',esc(`${plural(v.deploy,'Deployment')}, ${plural(v.sts,'StatefulSet')}`)],
          ['Mesh',v.mesh?'Yes (sidecar injection label)':c.tools?.istio?'<span class="fgp-warn">No</span>, although the cluster runs Istio':'No Istio on this cluster'],
          ['System',v.system?'System namespace':'']])
        +wlSecs(p,cn,ns,v)
        +sec('Shared tools it is a tenant of',tools.map(t=>a(link('shared',t.id),t.name.replace(/\s*\(.*\)$/,''))).join(' · '))
        +sec('Load balancers',list(lbs.map(l=>li(`lb:${p}/${l.service}`,l.service,esc(lbWhy(l))))),lbs.length)
        +conns(ref)+findings(fById(ref))+changes(chgFor(ref)),
      acts:acts(blastAct(ref),teamAct(v.team))};
  };
  const svc=k=>(arg,ref)=>{
    const s=S(),[p,it]=item(k,arg);if(!it)return missing(ref);
    const P=s.projects[p];
    let f=[['Project',btn('project:'+p,p)],['App',esc(domName(P.domain))],['Team',team(P.team)],contact(P.team),['Location',esc(it.location)]];
    if(k==='fn'){
      f=f.concat([['Generation',esc(it.gen)],['Trigger',esc([it.trigger,it.topic&&'topic '+it.topic].filter(Boolean).join(' · '))],['Runtime',esc(it.runtime)],
        ['State',it.state&&it.state!=='ACTIVE'?`<span class="fgp-warn">${esc(it.state)}</span>`:esc(it.state)],
        ['Ingress',it.ingress==='all'?'<span class="fgp-warn">all</span>: reachable from the internet at the network level (the IAM invoker policy is not collected)':esc(it.ingress)],
        ['Egress',esc(it.egress)],['VPC connector',it.vpcConnector?btn('connector:'+it.vpcConnector,it.vpcConnector):''],['Service account',esc(it.serviceAccount)],
        ['Instances',it.maxInstances!=null||it.minInstances?esc(`min ${it.minInstances||0} · max ${it.maxInstances??'—'}`):''],['Timeout',it.timeoutSec?esc(it.timeoutSec+'s'):''],
        ['Concurrency',esc(it.concurrency)],['Memory',esc(it.memory)],['Last deployed',esc(it.updated)],['team label',esc(it.team)],
        ['Secrets',(it.secrets||[]).map(r=>btn('secret:'+r,cut(r,'/')[1],r)).join(' ')],
        ['Publishes to',(it.publishes||[]).map(t=>{const [tp,tn]=cut(t,'/');return btn(`topic:${tp}/${tn}`,tn)}).join(' ')]]);
    }
    if(k==='sql'){const rep=(graph().fwd[ref]||[]).find(e=>e.w==='read replica of');
      f=f.concat([['Version',esc(it.version)],['Tier',esc(it.tier)],['vCPU',esc(it.vcpu)],['High availability',it.ha===true?'Yes (regional)':it.ha===false?'<span class="fgp-warn">No (zonal)</span>':''],
        ['Replica of',it.replicaOf?(rep?btn(rep.id,it.replicaOf):esc(it.replicaOf)):'']]);}
    if(k==='redis')f=f.concat([['Tier',esc(({STANDARD_HA:'Standard HA',BASIC:'Basic (no replica)'})[it.tier]||it.tier)],['Size',it.sizeGb?esc(it.sizeGb+' GB'):''],['Version',esc(it.version)]]);
    f.push(['app_team label',esc(it.appTeam)]);
    const det=k==='fn'&&!(it.runtime||it.state)?note('Config details are fetched for prod and shared projects only.'):'';
    return {kind:k,title:it.name,env:P.env,meta:esc(`${p} · ${it.region||it.location||''}`),
      body:facts(f)+det+conns(ref)+findings(fById(ref))+changes(chgFor(ref)),acts:acts(blastAct(ref),teamAct(P.team))};
  };
  SVCK.forEach(k=>R[k]=svc(k));
  R.lb=(arg,ref)=>{
    const s=S(),[p,svcName]=cut(arg,'/'),ls=uniqLbs((s.projects[p]?.lbs?.k8s||[]).filter(x=>x.service===svcName));if(!ls.length)return missing(ref);
    return {kind:'lb',title:svcName,env:s.projects[p]?.env,meta:esc(p),
      body:facts([['Type',esc(ls.map(l=>(l.external?'External':'Internal')+' L4 (Kubernetes Service)').join(', '))],['Region',esc([...new Set(ls.map(l=>l.region))].join(', '))],
          ['Forwarding rules',esc(ls.reduce((n,l)=>n+l.n,0))],['Project',btn('project:'+p,p)]])
        +note('Linked to its namespace through the forwarding rule\'s description, which names the Service. That is a config fact.')+conns(ref),acts:acts(blastAct(ref))};
  };
  R.connector=(name,ref)=>{
    const s=S(),net=s.network||{},by={};
    Object.entries(s.projects).forEach(([p,P])=>(P.services.fn||[]).forEach(f=>{if(f.vpcConnector===name)(by[p]=by[p]||[]).push(f)}));
    const users=Object.entries(net.connectorUsers?.[name]||{}).sort((x,y)=>y[1]-x[1]);
    return {kind:'connector',title:name,meta:esc(`Serverless VPC Access · ${net.vpcHost||''}`),
      body:facts([['Host project',net.vpcHost?btn('project:'+net.vpcHost,net.vpcHost):''],['Prod functions',esc(net.connectors?.[name])],
          ['By app',esc(users.map(([d,n])=>`${domName(d)} ${n}`).join(' · '))]])
        +note('Functions name this connector in their own config (vpcConnector), so these links are facts. Only projects whose function details were fetched (prod and shared) are counted.')
        +Object.keys(by).sort().map(p=>sec(p,list(by[p].sort(byName).map(f=>li(`fn:${p}/${f.name}`,f.name,esc(spec('fn',f))))),by[p].length)).join(''),
      acts:acts(blastAct(ref))};
  };
  R.psc=(arg,ref)=>{
    const s=S(),[xid,target]=cut(arg,'/'),xs=(s.network?.psc||[]).filter(x=>x.external===xid&&x.target===target);if(!xs.length)return missing(ref);
    return {kind:'psc',title:`${xs[0].name} · ${target}`,env:xs[0].env,meta:esc(s.network.vpcHost||''),
      body:facts([['External service',btn('ext:'+xid,xs[0].name)],['Target',esc(target)],['Endpoints',esc(xs.map(x=>`${x.count} in ${x.region}`).join(', '))],
          ['In project',s.network.vpcHost?btn('project:'+s.network.vpcHost,s.network.vpcHost):'']])+conns(ref),acts:acts(blastAct(ref))};
  };
  const plain=(k,extra)=>(arg,ref)=>{const n=graph().N[ref];if(!n)return missing(ref);
    return {kind:k,title:n.n,env:n.env,meta:esc([n.p,n.sub].filter(Boolean).join(' · ')),
      body:facts([['Project',n.p?btn('project:'+n.p,n.p):''],['App',esc(domName(n.dom))]])+(extra?extra(arg,n):'')+conns(ref),acts:acts(blastAct(ref))}};
  R.topic=plain('topic');
  R.secret=plain('secret',arg=>note(cut(arg,'/')[1].startsWith('#')?'Snapshots before 2026-11-13 replaced Secret Manager names with a stable hash.':'Secret Manager secret, from the functions\' config (env vars and mounted volumes). Only names are collected, never values.'));
  R.tool=plain('tool',arg=>{const [p,r]=cut(arg,'/'),cn=cut(r,'/')[0];return facts([['Cluster',btn(`cluster:${p}/${cn}`,cn)]])+note('Namespaces with the sidecar-injection label send their traffic through this mesh: a config fact, so failures here are "certain" impact in Blast radius.')});

  /* ---------- diagram-only refs ---------- */
  R.group=(arg,ref)=>{
    const s=S(),[k,r]=cut(arg,':'),[p,scope]=cut(r,':'),P=s.projects[p],xs=(P?.services?.[k]||[]).slice().sort(byName);
    if(!xs.length)return missing(ref);
    const regs=[...new Set(xs.map(i=>i.region||i.location||''))].sort((x,y)=>(y===scope)-(x===scope)||x.localeCompare(y));
    let sum='';
    if(k==='fn'){const cnt=(f)=>{const m={};xs.forEach(i=>{const v=f(i);if(v)m[v]=(m[v]||0)+1});return Object.entries(m).sort((x,y)=>y[1]-x[1]).map(([v,n])=>`${n} ${v}`).join(' · ')};
      sum=facts([['Triggers',esc(cnt(i=>i.trigger))],['Runtimes',esc(cnt(i=>i.runtime))],['VPC connector',esc(cnt(i=>i.vpcConnector))],['Ingress: all',esc(xs.filter(i=>i.ingress==='all').length||'')],
        ['Not active',esc(xs.filter(i=>i.state&&i.state!=='ACTIVE').length||'')]])}
    return {kind:k,title:`${xs.length} ${SVCN[k]||k}`,env:P.env,meta:esc(p),
      body:facts([['Project',btn('project:'+p,p)],['App',esc(domName(P.domain))],['Team',team(P.team)],contact(P.team)])+sum
        +regs.map(rg=>{const ys=xs.filter(i=>(i.region||i.location||'')===rg);return sec(rg+(rg===scope?' (this card)':''),list(ys.map(i=>li(`${k}:${p}/${i.name}`,i.name,esc(spec(k,i)))),40),ys.length)}).join(''),
      acts:acts(blastAct('project:'+p),teamAct(P.team))};
  };
  R.topics=(p,ref)=>{
    const s=S(),P=s.projects[p];if(!P)return missing(ref);
    const by={};(P.services.fn||[]).forEach(f=>{if(f.topic)(by[f.topic]=by[f.topic]||[]).push(f)});
    return {kind:'topics',title:`${Object.keys(by).length} Pub/Sub topics`,env:P.env,meta:esc(p),
      body:note('Topics that trigger this project\'s functions (from each function\'s event trigger).')
        +Object.keys(by).sort().map(t=>{const id=`topic:${p}/${t}`;return sec(t,(graph().N[id]?`<div class="fgp-row">${btn(id,'Open topic')}</div>`:'')+list(by[t].sort(byName).map(f=>li(`fn:${p}/${f.name}`,f.name,esc(spec('fn',f))))),by[t].length)}).join(''),
      acts:acts(blastAct('project:'+p))};
  };
  R.glb=(p,ref)=>{
    const P=S().projects[p];if(!P)return missing(ref);const l=P.lbs||{};
    return {kind:'glb',title:`${l.globalExternal||0} global HTTPS load balancers`,env:P.env,meta:esc(p),
      body:facts([['Project',btn('project:'+p,p)],['Global external',esc(l.globalExternal)],['Regional external',esc(l.regionalExternal)],['Internal',esc(l.internal)]])
        +note('Internet-facing through Google\'s front ends, not the VPC firewall. URL maps and backends are not collected, so the diagram can\'t say which service each one fronts.')};
  };
  R.nsgroup=(arg,ref)=>{
    const [p,r]=cut(arg,'/'),[cn,d]=cut(r,'/'),c=cluster(`${p}/${cn}`);if(!c)return missing(ref);
    const g=graph();
    const rows=Object.entries(c.namespaces).filter(([,v])=>!v.system&&(v.domain||'')===d&&wl(v)>0).sort((x,y)=>wl(y[1])-wl(x[1]));
    const tg=new Map();rows.forEach(([n])=>(g.fwd[`ns:${p}/${cn}/${n}`]||[]).forEach(e=>{if(e.k==='inf')tg.set(e.id,e.w)}));
    const plat=d==='platform'||!d;
    return {kind:'nsgroup',title:`${d?domName(d):'Unmapped'} on ${cn}`,env:c.env,meta:esc(`${plural(rows.length,'namespace')} · ${rows.reduce((n,[,v])=>n+wl(v),0)} workloads`),
      body:facts([['Cluster',btn(`cluster:${p}/${cn}`,cn)],['App',esc(d?domName(d):'none matched')]])
        +(plat?note('Platform tooling or a namespace no app rule matched; drawn faded and never linked to a team project.'):'')
        +sec('Namespaces',list(rows.map(([n,v])=>li(`ns:${p}/${cn}/${n}`,n,esc([plural(wl(v),'workload'),v.team?idx().team[v.team]?.name||v.team:'no owner group',v.mesh?'mesh':''].join(' · '))))),rows.length)
        +(()=>{const ws=rows.flatMap(([n,v])=>(v.workloads||[]).filter(w=>w.k!=='ds').map(w=>[n,w]));
          return sec('Workloads',list(ws.map(([n,w])=>li(wlRef(p,cn,n,w),w.name,esc([n,WLK[w.k],w.version&&'v'+String(w.version).replace(/^v/,'')].filter(Boolean).join(' · ')))),40),ws.length)})()
        +sec('Linked by name to',list([...tg].sort((x,y)=>x[0].localeCompare(y[0])).map(([id,w])=>li(id,g.N[id]?.n||id,esc(`${g.N[id]?.p||''} · ${w}`),true)))
             +(tg.size?note('Dashed in the diagram: same app and environment, matched by name. The inventory does not record which pod talks to which database.'):''),tg.size)};
  };
  R.ingress=(arg,ref)=>{
    const s=S(),c=cluster(arg);if(!c)return missing(ref);
    const gw=uniqLbs((s.projects[c.project]?.lbs?.k8s||[]).filter(l=>l.service.startsWith('istio-system/')||(/nginx/.test(l.service)&&c.namespaces[l.service.split('/')[0]])));
    const r=R.cluster(arg,'cluster:'+arg);
    return {kind:'ingress',title:gw.some(l=>l.service.startsWith('istio-system/'))?'Istio ingress gateway':'NGINX ingress',env:c.env,meta:esc(`${c.name} · ${c.project}`),
      body:facts([['Cluster',btn('cluster:'+arg,c.name)]])
        +sec('Gateway load balancers',list(gw.map(l=>`<li>${esc(l.service)} <span class="fgp-why">${esc(lbWhy(l))}</span></li>`)),gw.length)
        +(r.body.match(/<section class="fgp-sec"><h3>Reachable from the internet[\s\S]*?<\/section>/)?.[0]||'')
        +note('Hierarchical firewall policies are not read; only VPC firewall rules in the Shared VPC host.'),acts:acts(blastAct('cluster:'+arg))};
  };
  R.edgep=(id,ref)=>{
    const s=S(),e=(s.network?.edge||[]).find(x=>x.id===id);if(!e)return missing(ref);
    const cls=s.clusters.filter(c=>c.ingressFrom?.edges?.[id]).sort((x,y)=>(x.env!=='prod')-(y.env!=='prod')||x.name.localeCompare(y.name));
    const from=(e.from||[]).map(f=>f==='internet'?btn('internet','Internet'):btn('edgep:'+f,refLabel('edgep:'+f))).join(', ');
    return {kind:'edgep',title:e.name,meta:esc(e.sub||''),
      body:facts([['Takes traffic from',from],['Contact',(e.contacts||[]).filter(c=>c.email).map(c=>`<a href="${esc(mailto([c.email]))}">${esc(c.email)}</a>`).join(', ')],['Firewall rules',esc((e.rules||[]).map(r=>`${r.name} (${plural(r.ranges,'source range')})`).join(', '))]])
        +note('Who sits behind whom (<code>edge[].from</code>) is hand-kept in overrides.yaml. Which clusters it reaches is read from VPC firewall rules matched to node tags on tcp/443.')
        +sec('Can reach on 443',list(cls.map(c=>li(`cluster:${c.project}/${c.name}`,c.name,`${env(c.env)} ${esc(c.project)}`))),cls.length)};
  };
  R.internet=()=>{
    const s=S(),open=s.clusters.filter(c=>c.ingressFrom?.open?.length);
    return {kind:'internet',title:'Internet',meta:'customers · partners',
      body:(s.network?.firewallRead?note(`Traffic reaches the ingress gateways only through the edge providers below: no VPC firewall rule in ${esc(s.network.vpcHost)} opens a cluster to 0.0.0.0/0${open.length?' <b>except the ones listed</b>':''}.`)
          :note('Firewall rules were not read in this run, so the path from the internet is not verified.','fgp-warn'))
        +sec('Edge providers',list((s.network?.edge||[]).map(e=>li('edgep:'+e.id,e.name,esc(e.sub||'')))))
        +sec('Open to the internet',list(open.map(c=>li(`cluster:${c.project}/${c.name}`,c.name,`${env(c.env)} ${esc(c.ingressFrom.open.join(', '))}`))),open.length)
        +note('Global HTTPS load balancers in team projects are internet-facing through Google\'s front ends; they are on each project\'s card.')};
  };
  R.corp=()=>{
    const s=S(),v=s.network?.vpn||[];
    return {kind:'corp',title:'Corporate network',meta:'stores · DCs · offices',
      body:note(`Connected over HA VPN (IPsec) to the Shared VPC host ${esc(s.network?.vpcHost||'')}. Peer and route details are not collected.`)
        +sec('VPN gateways',list(v.map(x=>li('vpn:'+x.name,x.name,esc(x.region)))),v.length)};
  };
  R.vpn=(name,ref)=>{
    const s=S(),v=(s.network?.vpn||[]).filter(x=>x.name===name);if(!v.length)return missing(ref);
    return {kind:'vpn',title:name,meta:esc(v.map(x=>x.region).join(', ')),
      body:facts([['Regions',esc(v.map(x=>x.region).join(', '))],['Host project',btn('project:'+s.network.vpcHost,s.network.vpcHost)],['Connects to',btn('corp','Corporate network')]])
        +note('HA VPN gateway in the Shared VPC host. Tunnels, peers and routes are not collected.')};
  };
  R.psa=()=>{
    const s=S(),rows=Object.entries(s.projects).filter(([,P])=>P.env==='prod').map(([p,P])=>[p,(P.services.redis||[]).length,(P.services.sql||[]).length]).filter(x=>x[1]+x[2]);
    return {kind:'psa',title:'Private Service Access',meta:esc(s.network?.vpcHost||''),
      body:note('Memorystore Redis and Cloud SQL get private IPs in the Shared VPC through a peered range, so pods and functions reach them without public IPs.')
        +sec('Prod projects using it',list(rows.map(([p,r,q])=>li('project:'+p,p,esc([r&&plural(r,'Redis','Redis'),q&&`${q} Cloud SQL`].filter(Boolean).join(' · '))))),rows.length)};
  };
  R.ext=(xid,ref)=>{
    const s=S(),xs=(s.network?.psc||[]).filter(x=>x.external===xid);if(!xs.length)return missing(ref);
    const use=Object.entries(s.network.externalUsage?.[xid]||{});
    return {kind:'ext',title:xs[0].name,meta:'reached over Private Service Connect',
      body:sec('Used by apps',list(use.map(([d,t])=>`<li>${esc(domName(d))} <span class="fgp-why">prod target ${esc(t)}</span></li>`)),use.length)
        +(use.length?note('Consumers come from <code>externals[].used_by</code> in overrides.yaml (hand-kept), so links to them are drawn dashed.'):'')
        +sec('PSC endpoints',list(xs.slice().sort((x,y)=>x.target.localeCompare(y.target)).map(x=>li(`psc:${xid}/${x.target}`,x.target,`${env(x.env)} ${esc(`${x.count} in ${x.region}`)}`)),40),xs.length)};
  };

  /* ---------- links ---------- */
  const REL=Object.assign(Object.create(null),{
    inf:['Inferred from names',false,(f,t)=>t.startsWith('ext:')
      ?'The app\'s namespaces are linked to this SaaS because <code>externals[].used_by</code> in overrides.yaml says the app uses it. Hand-kept, not observed.'
      :'Same app and environment, matched by name. The inventory does not record which pod talks to which database, so this is a likely dependency, not a fact.'],
    conn:['From resource config',true,()=>'Functions in this project set <code>vpcConnector</code> to this connector, so their egress to private IPs goes through it.'],
    fw:['From resource config',true,()=>'VPC firewall rules in the Shared VPC host allow tcp/443 from the edge providers\' source ranges to this cluster\'s node tags.'],
    open:['From resource config',true,()=>'A VPC firewall rule allows tcp/443 from 0.0.0.0/0, ::/0 or a public /8 or wider to this cluster\'s nodes.'],
    unverified:['Not verified',false,()=>'Firewall rules were not read in this run (a cluster describe failed), so the diagram does not claim which providers can reach this gateway.'],
    internet:['Hand-kept',true,()=>'From <code>edge[].from</code> in overrides.yaml: this provider takes traffic straight from the internet.'],
    behind:['Hand-kept',true,()=>'From <code>edge[].from</code> in overrides.yaml: the second provider sits behind the first.'],
    ipsec:['From resource config',true,()=>'HA VPN gateway in the Shared VPC host. Tunnels, peers and routes are not collected.'],
    replica:['From resource config',true,()=>'The replica\'s <code>masterInstanceName</code> names the primary.'],
  });
  R.rel=(arg,ref)=>{
    const [type,from,to]=arg.split('|'),[label,solid,why]=REL[type]||['Link',true,()=>''];
    let ev='';
    if(type==='conn'){const name=split(from)[1],p=split(to)[1],fs=(S().projects[p]?.services?.fn||[]).filter(f=>f.vpcConnector===name).sort(byName);
      ev=sec('Functions using it',list(fs.map(f=>li(`fn:${p}/${f.name}`,f.name,esc(spec('fn',f))))),fs.length)}
    if(type==='fw'||type==='open'||type==='unverified')ev=R.ingress(split(to)[1],to).body;
    if(type==='inf'&&from.startsWith('nsgroup:'))ev=R.nsgroup(split(from)[1],from).body.match(/<section class="fgp-sec"><h3>Namespaces[\s\S]*?<\/section>/)?.[0]||'';
    return {kind:'rel',kindLabel:'Link',title:`${refLabel(from)} → ${refLabel(to)}`,
      meta:`<span class="fgp-src ${solid?'':'inf'}">${solid?SOLID:DASHED} ${esc(label)}</span>`,
      body:facts([['From',btn(from)],['To',btn(to)]])+note(why(from,to))+ev};
  };

  /* ---------- findings and changes ---------- */
  R.finding=(id,ref)=>{
    const f=(S().findings||[]).find(x=>x.id===id);if(!f)return missing(ref);
    const res=f.link?.startsWith('#blast/')?decodeURIComponent(f.link.slice(7)):'';
    return {kind:'finding',title:f.title,env:f.env,meta:`<span class="fgp-sev ${esc(f.sev)}">${esc(f.sev)}</span> ${esc(o.ruleName?o.ruleName(f.rule):f.rule)}`,
      body:note(esc(f.detail))+facts([['Resource',res?btn(res):''],['Project',f.project?btn('project:'+f.project,f.project):''],
          ['Cluster',f.cluster&&f.project?btn(`cluster:${f.project}/${f.cluster}`,f.cluster):esc(f.cluster)],['Team',team(f.team)],dept(f.team),contact(f.team),['Id',`<code>${esc(f.id)}</code>`],
          ['Accepted',f.accepted?esc(`by ${f.accepted.owner}${f.accepted.until?' until '+f.accepted.until:''}: ${f.accepted.reason}`):''],
          ['Not re-checked',f.stale?esc(`${f.stale.reason}; last seen ${f.stale.lastSeen}`):'']]),
      acts:acts(f.link&&!res?['Open',o.href?o.href(f.link):f.link]:null,res?blastAct(res):null,teamAct(f.team),mailAct(f))};
  };
  function findChange(arg){const [cat,r]=cut(arg,'/'),[p,n]=cut(r,'/');return (o.diff?.()?.changes||[]).find(c=>c.category===cat&&(c.project||'')===p&&c.name===n)}
  R.change=(arg,ref)=>{
    const c=findChange(arg),[cat,r]=cut(arg,'/'),[p,n]=cut(r,'/');
    return {kind:'change',title:n||ref,env:c?.env,meta:esc(cat),
      body:facts([['Project',p&&S().projects[p]?btn('project:'+p,p):esc(p)]])+(c?'':note('This change is not in the diff being shown.','fgp-empty'))};
  };
  function changeBox(c){
    const D=o.diff?.();
    return `<div class="fgp-callout ${esc(c.change)}"><b>${esc(c.change[0].toUpperCase()+c.change.slice(1))}</b>${D?.from?` between ${esc(D.from)} and ${esc(D.to)}`:''}${c.detail?`<div>${esc(c.detail)}</div>`:''}</div>`;
  }
  function pathBox(P){
    const steps=P.steps.map(s=>`<li${s.k==='inf'?' class="inf"':''}><span class="fgp-why">${esc(s.why)}${s.k==='inf'?' · inferred':''}</span>${btn(s.id)}</li>`).join('');
    const head=P.dir==='down'?`If ${esc(refLabel(P.sel))} fails, this is ${P.inf?'<b>possibly</b> affected (the path includes an inferred link)':'<b>certainly</b> affected'}:`
      :`${esc(refLabel(P.sel))} depends on this${P.inf?' (through an inferred link)':''}:`;
    return `<section class="fgp-sec fgp-path"><h3>Why it is in the blast radius</h3><p class="fgp-note">${head}</p><ol class="fgp-chain"><li>${btn(P.sel)} <span class="fgp-why">selected</span></li>${steps}</ol></section>`;
  }

  /* ---------- the panel ---------- */
  function resolve(ref,ctx){
    const [t,arg]=split(ref);
    let r;
    shown=ctx.change||(t==='change'?findChange(arg):null);
    try{r=(R[t]||missing.bind(null,ref))(arg,ref)}catch(e){console.error(e);r={title:ref,body:note(`This item could not be shown: ${esc(e.message)}`,'fgp-warn')}}
    r.kind=r.kind||t;
    // a resource that is gone: show the change that removed it, even when the panel was opened from a link
    const ch=shown||(r.missing?(o.diff?.()?.changes||[]).find(c=>c.change==='removed'&&chgRef(c)===ref):null);
    shown=null;
    r.body=(ctx.path?pathBox(ctx.path):'')+(ch?changeBox(ch):'')+r.body;
    return r;
  }
  function build(){
    el=document.createElement('aside');el.className='fgp';el.hidden=true;el.setAttribute('aria-labelledby','fgp-title');
    el.innerHTML=`<div class="fgp-head"><div class="fgp-bar"><button type="button" class="fgp-back" aria-label="Back" hidden>←</button><span class="fgp-kind"></span><span class="fgp-envs"></span><button type="button" class="fgp-x" aria-label="Close details">×</button></div>
      <h2 id="fgp-title" tabindex="-1"></h2><div class="fgp-meta"></div><div class="fgp-acts"></div></div><div class="fgp-body"></div>`;
    document.body.appendChild(el);
    el.querySelector('.fgp-x').addEventListener('click',()=>close());
    el.querySelector('.fgp-back').addEventListener('click',()=>{if(stack.length<2)return;stack.pop();cur=stack[stack.length-1];draw();o.onOpen?.(cur.ref)});
    el.addEventListener('click',e=>{
      const b=e.target.closest('[data-pref]');if(b){e.preventDefault();open(b.dataset.pref,{},{push:true,focus:true});return}
      const c=e.target.closest('.fgp-copy');if(c){const u=o.permalink(cur.ref);navigator.clipboard?.writeText(u).then(()=>{c.textContent='Copied';setTimeout(()=>c.textContent='Copy link',1500)},()=>{c.textContent='Copy failed'})}
    });
    document.addEventListener('keydown',e=>{if(e.key==='Escape'&&!el.hidden&&!e.defaultPrevented&&!e.target.closest?.('input,select,textarea'))close()});
  }
  function draw(){
    const r=resolve(cur.ref,cur.ctx||{}),[kl,kc]=Object.hasOwn(KINDS,r.kind)?KINDS[r.kind]:['Item','--muted'];
    el.querySelector('.fgp-kind').innerHTML=`<span class="fgp-k" style="--c:var(${kc})">${esc(r.kindLabel||kl)}</span>`;
    el.querySelector('.fgp-envs').innerHTML=env(r.env);
    el.querySelector('#fgp-title').textContent=r.title;
    el.querySelector('.fgp-meta').innerHTML=r.meta||'';
    el.querySelector('.fgp-acts').innerHTML=(r.acts||[]).map(([l,h])=>`<a class="fgp-act" href="${esc(h)}">${esc(l)}</a>`).join('')+'<button type="button" class="fgp-act fgp-copy">Copy link</button>';
    el.querySelector('.fgp-body').innerHTML=r.body||'';
    el.querySelector('.fgp-body').scrollTop=0;
    el.querySelector('.fgp-back').hidden=stack.length<2;
  }
  /* open(ref, ctx, {push, focus}): push = followed from inside the panel (Back returns); focus = moved by the user */
  function open(ref,ctx={},opt={}){
    if(!el)build();
    const same=cur&&cur.ref===ref&&!el.hidden;
    if(same&&!opt.push){cur.ctx={...cur.ctx,...ctx};draw();return}
    if(el.hidden&&!el.contains(document.activeElement))opener=document.activeElement;
    if(!opt.push)stack=[];
    cur={ref,ctx};stack.push(cur);
    draw();el.hidden=false;
    document.documentElement.classList.add('fgp-open');
    o.onOpen?.(ref);
    if(opt.focus)el.querySelector('#fgp-title').focus({preventScroll:true});
  }
  function close(quiet){
    if(!el||el.hidden)return;
    el.hidden=true;cur=null;stack=[];
    document.documentElement.classList.remove('fgp-open');
    o.onClose?.();
    if(!quiet&&opener?.isConnected)opener.focus({preventScroll:true});
    opener=null;
  }
  return {open,close,chgRef,refLabel,get ref(){return cur?.ref||''},get isOpen(){return !!el&&!el.hidden}};
}

/* Clicks and Enter/Space on anything with data-ref inside root open the panel. Ctrl/Cmd/Shift-click keeps the
   element's normal behaviour (a link opens in a new tab). ctxFor(el) adds context, e.g. a blast-radius path. */
FGPanel.bind=function(root,panel,ctxFor){
  const hit=e=>{const t=e.target.closest?.('[data-ref]');return t&&root.contains(t)&&!t.closest('.fgp')?t:null};
  root.addEventListener('click',e=>{
    if(e.defaultPrevented||e.button!==0||e.metaKey||e.ctrlKey||e.shiftKey||e.altKey)return;
    const t=hit(e);if(!t)return;
    e.preventDefault();
    panel.open(t.dataset.ref,ctxFor?ctxFor(t):{},{focus:e.detail===0});
  });
  root.addEventListener('keydown',e=>{
    if(e.key!=='Enter'&&e.key!==' ')return;
    const t=hit(e);if(!t||t!==e.target||t.tagName==='A'||t.tagName==='BUTTON')return;
    e.preventDefault();panel.open(t.dataset.ref,ctxFor?ctxFor(t):{},{focus:true});
  });
};
/* Highlight the element(s) for the open ref inside root (selection survives re-renders when called after them). */
FGPanel.mark=function(root,ref){
  root.querySelectorAll('[data-ref].sel').forEach(x=>x.classList.remove('sel'));
  if(!ref)return;
  root.querySelectorAll('[data-ref]').forEach(x=>{if(x.dataset.ref===ref)x.classList.add('sel')});
};
/* After opening from a link: bring the selected element into view (inside horizontal scrollers too). */
FGPanel.reveal=function(root){const e=root.querySelector('[data-ref].sel');if(e)e.scrollIntoView({block:'center',inline:'center'})};
FGPanel.encRef=encRef;
FGPanel.teamContact=teamContact;
FGPanel.mailto=mailto;
window.FGPanel=FGPanel;
})();
