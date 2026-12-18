'use strict';
let state=null,selected=null,campaignId=null,page=1,batch=null,searchTimer=null;
const $=id=>document.getElementById(id);
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function notice(msg,error=false){const n=$('notice');n.hidden=false;n.className=error?'error':'';n.textContent=msg;}
async function api(path,data){const options=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':state.csrf},body:JSON.stringify(data)};const r=await fetch(path,options);const v=await r.json();if(!r.ok)throw new Error(v.error||'Request failed');return v;}
function action(label,run,cls='muted'){const b=el('button','button '+cls,label);b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){notice(e.message,true);}finally{b.disabled=false;}};return b;}
async function mutate(path,data){const result=await api(path,data);notice(result.message||JSON.stringify(result));await refresh();}
const statusLabel=s=>s.replaceAll('_',' ');
function badge(s){return el('span','badge '+s.toLowerCase(),statusLabel(s));}
async function refresh(){try{const params=new URLSearchParams({page:String(page),q:$('search').value,status:$('filter').value});if(campaignId)params.set('campaign_id',campaignId);state=await api('/api/state?'+params);campaignId=state.campaign.id;page=state.page;render();}catch(e){notice(e.message,true);}}
function render(){
 const {stats,config}=state;$('mode').textContent=config.live?(config.send_note?'Live mode · blocked':'Live mode'):'Dry run · no mail sent';
 $('offer').textContent=state.campaign.legacy?config.offer:state.campaign.offer;
 const ca=state.campaign;
 $('campaign').replaceChildren(...state.campaigns.map(c=>{const o=el('option','',c.name+' ('+c.total+')');o.value=c.id;return o;}));$('campaign').value=ca.id;
 $('campaignInfo').textContent=ca.status+' · '+(ca.legacy?'Legacy drafts require individual approval; create a new campaign for AI batch processing.':ca.objective)+(ca.scheduled_at?' · Send start '+new Date(ca.scheduled_at).toLocaleString():'');
 $('pauseCampaign').textContent=ca.status==='PAUSED'?'Resume':'Pause';
 $('batchReview').disabled=!!ca.legacy;
 const u=state.usage;
 $('budget').textContent='Research / AI operations: '+u.requests+' · Input tokens: '+u.input_tokens+' · Output tokens: '+u.output_tokens+' · Estimated API cost: '+(u.estimated_inr===null?'Not configured':'₹'+u.estimated_inr.toFixed(2))+(u.unpriced?' ('+u.unpriced+' unpriced requests)':'')+' · Daily research/AI caps: '+config.research_limit+'/'+config.ai_limit+' · Telegram '+(config.telegram_connected?'configured':'not configured');
 $('pageInfo').textContent='Page '+page+' of '+state.pages+' · '+state.filtered_total+' contacts';$('prevPage').disabled=page<=1;$('nextPage').disabled=page>=state.pages;

 $('metrics').replaceChildren(...[['All prospects',stats.TOTAL],['Awaiting approval',stats.REVIEW],['Queued',stats.NEW],['Needs verification',stats.UNVERIFIED],['Research review',stats.RESEARCH_REVIEW],['Active / approved',(stats.ACTIVE||0)+(stats.APPROVED||0)],['Interested',stats.INTERESTED],['SMTP accepted',stats.SENT_MESSAGES]].map(([label,n])=>{const d=el('div','metric');d.append(el('div','metric-label',label),el('div','metric-value',String(n||0)));return d;}));
 renderList();renderDetail();
 $('health').replaceChildren(...[config.discovery_enabled&&config.apollo_connected?'Apollo configured':'Discovery disabled / unconfigured',config.research_connected?'Research: '+({website:'Public website (no search fee)',notes:'Imported notes (no search fee)',brave:'Brave Search (paid API)'}[config.resolved_research_mode]||'Configured'):'Research: Brave API key missing',config.ai_connected?'AI configured':'Generic draft mode','Daily cap: '+config.daily_limit,config.send_note||'Live configuration complete','Last cycle: '+(config.last_cycle||'Not yet run')].map(x=>el('span','pill',x)));
 $('events').replaceChildren(...state.events.map(e=>{const row=el('div','event');row.append(el('time','',new Date(e.created_at).toLocaleString()),el('strong','',e.action.replaceAll('_',' ')),el('span','',e.detail));return row;}));
 if(!state.events.length)$('events').append(el('p','empty','No activity yet.'));
}
function renderList(){const list=state.leads;$('leadList').replaceChildren(...list.map(l=>{const b=el('button','lead'+(selected===l.id?' selected':''));const info=el('div');info.append(el('strong','',l.company),el('span','sub',[l.name,l.title,l.email].filter(Boolean).join(' · ')||'Contact details pending'));b.append(info,badge(l.status));b.onclick=()=>{selected=l.id;renderList();renderDetail();};return b;}));if(!list.length)$('leadList').append(el('p','empty','No matching prospects. Import contacts into this campaign.'));}
function renderDetail(){
 const d=$('detail');const l=state.leads.find(x=>x.id===selected);d.replaceChildren();
 if(!l){d.append(el('p','empty','Select a prospect to see its sources and messages.'));return;}
 const heading=el('div','detail-title');heading.append(el('h3','',l.company),el('p','',[l.name,l.title].filter(Boolean).join(' · ')),el('p','',l.email||'No business email yet'),badge(l.status),el('p','small','Source: '+l.source+' · '+(l.verified?'Address verified / operator confirmed':'Unverified')));d.append(heading);
 if(((l.status==='NEW'||l.status==='CONTACT_REVIEW')&&!l.verified)||l.status==='RESEARCH_REVIEW'){
  const box=el('div','verify');const email=el('input');email.type='email';email.value=l.email||'';email.placeholder='name@company.com';const domain=el('input');domain.value=l.domain||'';domain.placeholder='company.com';
  box.append(el('label','','Business email'),email,el('label','','Company domain'),domain,action('Confirm / correct business email',async()=>{if(confirm('Have you independently verified this is the correct business email?'))await mutate('/api/verify',{id:l.id,email:email.value,domain:domain.value});}));d.append(box);
 }
 if(!state.campaign.legacy&&['NEW','RESEARCH_REVIEW'].includes(l.status)){
  const notes=el('textarea');notes.value=l.notes||'';notes.maxLength=1000;notes.placeholder='Add relevant, independently checked company context. Do not invent facts.';notes.setAttribute('aria-label','Company research notes');
  const box=el('div','verify');box.append(el('label','','Research notes (optional)'),notes,action('Save notes and requeue',()=>mutate('/api/notes',{id:l.id,notes:notes.value})));d.append(box);
 }
 if(l.status==='RESEARCH_REVIEW')d.append(action('Retry research',()=>mutate('/api/retry',{id:l.id})));
 if(l.reason)d.append(el('p','small','Fit score: '+l.score+'/100 · '+l.reason));
 d.append(el('h3','','Research evidence'));
 if(!l.evidence.length)d.append(el('p','small','No live source evidence. Do not claim company-specific facts.'));
 for(const s of l.evidence){const block=el('div','source');const link=el('a','',s.title||s.url);if(s.url.startsWith('https://')){link.href=s.url;link.target='_blank';link.rel='noopener noreferrer';}block.append(link,el('p','',s.text),el('p','small',s.retrieved_at));d.append(block);}
 if(l.messages.length)d.append(el('h3','','Outreach sequence'));
 for(const m of l.messages){const box=el('div','message');const head=el('div','message-head');head.append(el('strong','',m.step===0?'Initial email':'Follow-up '+m.step),badge(m.status));box.append(head);
  if(m.status==='DRAFT'){const subject=el('input');subject.value=m.subject;subject.setAttribute('aria-label','Email subject');const body=el('textarea');body.value=m.body;body.setAttribute('aria-label','Email body');box.append(subject,body,action('Save changes',()=>mutate('/api/edit',{id:l.id,step:m.step,subject:subject.value,body:body.value})));}
  else{box.append(el('strong','',m.subject),el('pre','',m.body));if(m.due_at)box.append(el('p','small','Due: '+new Date(m.due_at).toLocaleString()));if(m.error)box.append(el('p','small',m.error));}
  d.append(box);
 }
 if(l.messages.length)d.append(el('p','small','The sender address and unsubscribe-by-reply instructions are appended automatically. Follow-ups: 3 and 7 days after initial send if no reply (subject to send limits).'));
 const actions=el('div','actions');
 if(l.status==='REVIEW')actions.append(action('Approve saved sequence',async()=>{
  const fields=Array.from(d.querySelectorAll('.message input, .message textarea'));
  const saved=l.messages.filter(m=>m.status==='DRAFT').flatMap(m=>[m.subject,m.body]);
  if(fields.some((f,i)=>f.value!==saved[i]))throw new Error('Save all edited drafts before approving the sequence.');
  if(confirm('Approve all saved messages for this prospect? Live mode may send automatically.'))await mutate('/api/approve',{id:l.id,confirm:true});},'primary'));
 if(!['REJECTED','SUPPRESSED','BOUNCED','NOT_INTERESTED'].includes(l.status)){
  actions.append(action('Stop / suppress',async()=>{if(confirm('Stop future contact to this address?'))await mutate('/api/stop',{id:l.id,action:'suppress'});},'danger'));
  if(['REVIEW','NEW','CONTACT_REVIEW','RESEARCH_REVIEW'].includes(l.status))actions.append(action('Reject',()=>mutate('/api/stop',{id:l.id,action:'reject'})));
  if(['ACTIVE','COMPLETE','REPLIED','INTERESTED','SEND_REVIEW'].includes(l.status)){actions.append(action('Mark interested',()=>mutate('/api/stop',{id:l.id,action:'interested'})),action('Not interested',()=>mutate('/api/stop',{id:l.id,action:'not_interested'})));}
 }d.append(actions);
}
$('refresh').onclick=refresh;
$('search').oninput=()=>{clearTimeout(searchTimer);searchTimer=setTimeout(()=>{page=1;refresh();},250);};
$('filter').onchange=()=>{page=1;refresh();};
$('prevPage').onclick=()=>{page--;selected=null;refresh();};
$('nextPage').onclick=()=>{page++;selected=null;refresh();};
$('campaign').onchange=()=>{campaignId=Number($('campaign').value);page=1;selected=null;batch=null;$('batchPanel').hidden=true;refresh();};
$('newCampaign').onclick=()=>$('campaignForm').hidden=!$('campaignForm').hidden;
$('createCampaign').onclick=async()=>{try{
 const time=$('campaignSchedule').value;
 const data=await api('/api/campaign',{name:$('campaignName').value,offer:$('campaignOffer').value,objective:$('campaignObjective').value,instructions:$('campaignInstructions').value,scheduled_at:time?new Date(time).toISOString():''});
 campaignId=data.id;page=1;selected=null;$('campaignForm').hidden=true;notice(data.message);await refresh();
}catch(e){notice(e.message,true);}};
$('pauseCampaign').onclick=async()=>{try{const next=state.campaign.status==='PAUSED'?'ACTIVE':'PAUSED';if(confirm(next==='ACTIVE'?'Resume processing and approved sends?':'Pause campaign processing and sending?'))await mutate('/api/campaign/status',{id:campaignId,status:next});}catch(e){notice(e.message,true);}};
$('batchReview').onclick=async()=>{try{
 batch=await api('/api/batch/preview',{campaign_id:campaignId});
 $('batchPanel').hidden=false;$('batchSummary').textContent=batch.count+' exact sequences. Review all messages below. Approve only if suitable; edits or changed status invalidate this batch.';
 const blocks=batch.samples.map(l=>{const d=el('details','batch-item');d.append(el('summary','',l.company+' · '+l.email),el('p','small',l.reason));for(const m of l.messages){d.append(el('strong','',m.step===0?'Initial: '+m.subject:'Follow-up '+m.step+': '+m.subject),el('pre','',m.body));}return d;});
 $('batchSamples').replaceChildren(...blocks);blocks.slice(0,3).forEach(d=>d.open=true);
}catch(e){notice(e.message,true);}};
$('closeBatch').onclick=()=>{$('batchPanel').hidden=true;batch=null;};
$('approveBatch').onclick=async()=>{try{if(!batch)throw new Error('Preview a batch first');if(confirm('Approve all '+batch.count+' exact sequences including follow-ups? Live mode may send automatically.')){await mutate('/api/batch/approve',{token:batch.token,confirm:true});$('batchPanel').hidden=true;batch=null;}}catch(e){notice(e.message,true);}};
$('importToggle').onclick=()=>$('importPanel').hidden=!$('importPanel').hidden;
$('import').onclick=async()=>{const b=$('import');b.disabled=true;try{const f=$('file').files[0];if(!f)throw new Error('Select a CSV or XLSX');if(f.size>20000000)throw new Error('File too large (20 MB maximum)');if(state.campaign.legacy&&!confirm('Legacy campaign creates individually reviewed drafts. Continue?'))return;
 const a=new Uint8Array(await f.arrayBuffer());let binary='';for(let i=0;i<a.length;i+=32768)binary+=String.fromCharCode(...a.subarray(i,i+32768));
 await mutate('/api/import',{campaign_id:campaignId,filename:f.name,file:btoa(binary)});page=1;await refresh();
}catch(e){notice(e.message,true);}finally{b.disabled=false;}};
$('run').onclick=async()=>{try{const result=await api('/api/run',{});notice(result.message);setTimeout(refresh,3500);}catch(e){notice(e.message,true);}};
refresh();
