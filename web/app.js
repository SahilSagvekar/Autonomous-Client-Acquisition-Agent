'use strict';
let state=null,selected=null,campaignId=null,page=1,batch=null,searchTimer=null,refreshVersion=0;
const checked=new Set(),reviewed=new Set();
const zone=Intl.DateTimeFormat().resolvedOptions().timeZone;
const $=id=>document.getElementById(id);
const el=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!==undefined)n.textContent=text;return n;};
function notice(msg,error=false){const n=$('notice');n.hidden=false;n.className=error?'error':'';n.textContent=msg;}
async function api(path,data){const options=data===undefined?{}:{method:'POST',headers:{'Content-Type':'application/json','X-CSRF-Token':state.csrf},body:JSON.stringify(data)};const r=await fetch(path,options);const v=await r.json();if(!r.ok)throw new Error(v.error||'Request failed');return v;}
function action(label,run,cls='muted'){const b=el('button','button '+cls,label);b.onclick=async()=>{b.disabled=true;try{await run();}catch(e){notice(e.message,true);}finally{b.disabled=false;}};return b;}
async function mutate(path,data){const result=await api(path,data);notice(result.message||JSON.stringify(result));await refresh();}
const statusLabel=s=>s.replaceAll('_',' ');
function badge(s){return el('span','badge '+s.toLowerCase(),statusLabel(s));}
async function refresh(){const version=++refreshVersion;try{const params=new URLSearchParams({page:String(page),q:$('search').value,status:$('filter').value});if(campaignId)params.set('campaign_id',campaignId);const result=await api('/api/state?'+params);if(version!==refreshVersion)return;state=result;campaignId=state.campaign.id;page=state.page;render();}catch(e){notice(e.message,true);}}
function render(){
 const {stats,config}=state;$('mode').textContent=config.live?(config.send_note?'Live mode · blocked':'Live mode'):'Dry run · no mail sent';
 $('offer').textContent=state.campaign.legacy?config.offer:state.campaign.offer;
 const ca=state.campaign;
 $('campaign').replaceChildren(...state.campaigns.map(c=>{const o=el('option','',c.name+' ('+c.total+')');o.value=c.id;return o;}));$('campaign').value=ca.id;
 $('campaignInfo').textContent=ca.status+' · '+(ca.legacy?'Legacy drafts require individual approval; create a new campaign for AI batch processing.':ca.objective)+(ca.scheduled_at?' · Send start '+new Date(ca.scheduled_at).toLocaleString():'');
 $('pauseCampaign').textContent=ca.status==='PAUSED'?'Resume':'Pause';
 $('batchReview').disabled=!!ca.legacy;$('styleToggle').disabled=!!ca.legacy;
 const u=state.usage;
 $('budget').textContent='Research / AI operations: '+u.requests+' · Input tokens: '+u.input_tokens+' · Output tokens: '+u.output_tokens+' · Estimated API cost: '+(u.estimated_inr===null?'Not configured':'₹'+u.estimated_inr.toFixed(2))+(u.unpriced?' ('+u.unpriced+' unpriced requests)':'')+' · Daily research/AI caps: '+config.research_limit+'/'+config.ai_limit+' · Telegram '+(config.telegram_connected?'configured':'not configured');
 $('pageInfo').textContent='Page '+page+' of '+state.pages+' · '+state.filtered_total+' contacts';$('prevPage').disabled=page<=1;$('nextPage').disabled=page>=state.pages;

 $('metrics').replaceChildren(...[['All prospects',stats.TOTAL],['Awaiting approval',stats.REVIEW],['Queued',stats.NEW],['Needs verification',stats.UNVERIFIED],['Research review',stats.RESEARCH_REVIEW],['Active / approved',(stats.ACTIVE||0)+(stats.APPROVED||0)],['Interested',stats.INTERESTED],['SMTP accepted',stats.SENT_MESSAGES]].map(([label,n])=>{const d=el('div','metric');d.append(el('div','metric-label',label),el('div','metric-value',String(n||0)));return d;}));
 renderList();renderDetail();updateSelection();
 $('health').replaceChildren(...[config.discovery_enabled&&config.apollo_connected?'Apollo configured':'Discovery disabled / unconfigured',config.research_connected?'Research: '+({website:'Public website (no search fee)',notes:'Imported notes (no search fee)',brave:'Brave Search (paid API)'}[config.resolved_research_mode]||'Configured'):'Research: Brave API key missing',config.ai_connected?'AI configured':'Generic draft mode','Daily cap: '+config.daily_limit,config.send_note||'Live configuration complete','Last cycle: '+(config.last_cycle||'Not yet run')].map(x=>el('span','pill',x)));
 $('events').replaceChildren(...state.events.map(e=>{const row=el('div','event');row.append(el('time','',new Date(e.created_at).toLocaleString()),el('strong','',e.action.replaceAll('_',' ')),el('span','',e.detail));return row;}));
 if(!state.events.length)$('events').append(el('p','empty','No activity yet.'));
}
function when(value){return value?new Date(value).toLocaleString():'Default timing';}
function dateInput(value=''){const n=el('input');n.type='datetime-local';if(value){const d=new Date(value);n.value=new Date(d.getTime()-d.getTimezoneOffset()*60000).toISOString().slice(0,16);}return n;}
function makeLabel(text,input){const l=el('label','',text);l.append(input);return l;}
function targetSelect(){const select=el('select');for(const [value,label] of [['first','Initial email'],['next','Next pending email'],['followup1','Follow-up 1'],['followup2','Follow-up 2']]){const o=el('option','',label);o.value=value;select.append(o);}return select;}
function scheduledLabel(l){const m=l.messages.find(m=>['DRAFT','QUEUED','WAITING'].includes(m.status)&&(m.scheduled_at||(m.step===0&&l.scheduled_at)));const value=m?(m.scheduled_at||l.scheduled_at):(!l.messages.length?l.scheduled_at:'');return value?'Scheduled: '+when(value):'';}
function renderList(){const list=state.leads;$('leadList').replaceChildren(...list.map(l=>{
 const row=el('div','lead-row'+(selected===l.id?' selected':''));
 const check=el('input');check.type='checkbox';check.checked=checked.has(l.id);check.setAttribute('aria-label','Select '+(l.email||l.company));
 check.onchange=()=>{if(check.checked)checked.add(l.id);else checked.delete(l.id);updateSelection();};
 const b=el('button','lead');const info=el('div');info.append(el('strong','',l.company),el('span','sub',[l.name,l.title,l.email].filter(Boolean).join(' · ')||'Contact details pending'));
 const timing=scheduledLabel(l);if(timing)info.append(el('span','schedule-label',timing));
 b.append(info,badge(l.status));b.onclick=()=>{selected=l.id;renderList();renderDetail();};row.append(check,b);return row;
 }));if(!list.length)$('leadList').append(el('p','empty','No matching prospects. Import contacts into this campaign.'));}
function updateSelection(){
 $('selectionCount').textContent=checked.size+' selected';
 $('bulkControls').hidden=!checked.size;$('clearSelection').disabled=!checked.size;
 const visible=state?.leads||[];const n=visible.filter(l=>checked.has(l.id)).length;
 $('selectPage').checked=visible.length>0&&n===visible.length;$('selectPage').indeterminate=n>0&&n<visible.length;
 $('selectAll').textContent='Select all '+(state?.filtered_total||0)+' matching';
 $('selectAll').disabled=!state?.filtered_total;
}
function resetSelection(){checked.clear();$('bulkResult').hidden=true;$('batchPanel').hidden=true;batch=null;updateSelection();}
function reportBulk(result){
 const panel=$('bulkResult');panel.hidden=false;panel.replaceChildren(el('strong','',result.message||'Preview ready'));
 if(result.skipped?.length){const details=el('details');details.append(el('summary','',result.skipped.length+' skipped — view reasons'));for(const r of result.skipped)details.append(el('p','small',r.company+' (#'+r.id+'): '+r.reason));panel.append(details);}
}
function scheduleControls(l){
 const box=el('div','schedule-box');const target=targetSelect();const date=dateInput(l.scheduled_at);
 const status=el('p','small');const update=()=>{const step={first:0,followup1:1,followup2:2}[target.value];const m=target.value==='next'?l.messages.find(m=>['DRAFT','QUEUED','WAITING'].includes(m.status)):l.messages.find(m=>m.step===step);
 const value=m?.scheduled_at||((m?.step===0||(!m&&['first','next'].includes(target.value)))?l.scheduled_at:'');
 date.value=dateInput(value).value;status.textContent='Current override: '+when(value)+(m?.due_at?' · Default due: '+when(m.due_at):'');};
 target.onchange=update;update();
 const change=async(clear)=>{if(!clear&&!date.value)throw new Error('Choose a date and time');if(!confirm(clear?'Clear this schedule? Approved emails may become due now.':'Schedule this email for '+when(new Date(date.value).toISOString())+'? Approval and send limits still apply.'))return;
 const result=await api('/api/bulk',{campaign_id:campaignId,ids:[l.id],action:clear?'clear_schedule':'schedule',target:target.value,scheduled_at:clear?'':new Date(date.value).toISOString(),confirm:true});notice(result.skipped.length?result.skipped[0].reason:result.message,!!result.skipped.length);await refresh();};
 const buttons=el('div','actions');buttons.append(action('Save email schedule',()=>change(false),'primary'),action('Clear schedule',()=>change(true)));
 box.append(el('h3','','Email scheduling'),makeLabel('Email',target),makeLabel('Earliest send time ('+zone+')',date),status,buttons,el('p','small','Scheduled messages still require approval; follow-ups wait for the previous email.'));
 return box;
}
function renderDetail(){
 const d=$('detail');const l=state.leads.find(x=>x.id===selected);d.replaceChildren();
 if(!l){d.append(el('p','empty','Select a prospect to see its sources and messages.'));return;}
 const heading=el('div','detail-title');heading.append(el('h3','',l.company),el('p','',[l.name,l.title].filter(Boolean).join(' · ')),el('p','',l.email||'No business email yet'),badge(l.status),el('p','small','Source: '+l.source+' · '+(l.verified?'Address verified / operator confirmed':'Unverified')));d.append(heading);
 if(!["REJECTED","SUPPRESSED","REPLIED","INTERESTED","NOT_INTERESTED","BOUNCED","COMPLETE","SEND_REVIEW"].includes(l.status))d.append(scheduleControls(l));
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
  else{box.append(el('strong','',m.subject),el('pre','',m.body));if(m.due_at)box.append(el('p','small','Default due: '+when(m.due_at)));if(m.error)box.append(el('p','small',m.error));}
  const override=m.scheduled_at||(m.step===0?l.scheduled_at:'');if(override&&['DRAFT','QUEUED','WAITING'].includes(m.status))box.append(el('p','schedule-label','Scheduled: '+when(override)));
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
  if(['ACTIVE','COMPLETE','REPLIED','INTERESTED','SEND_REVIEW'].includes(l.status)){actions.append(action('Mark replied',()=>mutate('/api/stop',{id:l.id,action:'replied'})),action('Mark interested',()=>mutate('/api/stop',{id:l.id,action:'interested'})),action('Not interested',()=>mutate('/api/stop',{id:l.id,action:'not_interested'})));}
 }d.append(actions);
}
$('refresh').onclick=refresh;
$('search').oninput=()=>{clearTimeout(searchTimer);resetSelection();renderList();searchTimer=setTimeout(()=>{page=1;refresh();},250);};
$('filter').onchange=()=>{resetSelection();page=1;refresh();};
$('prevPage').onclick=()=>{page--;selected=null;refresh();};
$('nextPage').onclick=()=>{page++;selected=null;refresh();};
$('campaign').onchange=()=>{resetSelection();$('stylePanel').hidden=true;$('campaignTiming').hidden=true;campaignId=Number($('campaign').value);page=1;selected=null;batch=null;$('batchPanel').hidden=true;refresh();};
$('newCampaign').onclick=()=>$('campaignForm').hidden=!$('campaignForm').hidden;
$('createCampaign').onclick=async()=>{try{
 const time=$('campaignSchedule').value;
 const data=await api('/api/campaign',{name:$('campaignName').value,offer:$('campaignOffer').value,objective:$('campaignObjective').value,instructions:$('campaignInstructions').value,examples:$('campaignExamples').value,scheduled_at:time?new Date(time).toISOString():''});
 resetSelection();$('campaignTiming').hidden=true;campaignId=data.id;page=1;selected=null;$('campaignForm').hidden=true;notice(data.message);await refresh();
}catch(e){notice(e.message,true);}};
$('styleToggle').onclick=()=>{const p=$('stylePanel');p.hidden=!p.hidden;if(!p.hidden){$('styleInstructions').value=state.campaign.instructions||'';$('styleExamples').value=state.campaign.examples||'';}};
$('saveStyle').onclick=async()=>{try{await mutate('/api/campaign/style',{id:campaignId,instructions:$('styleInstructions').value,examples:$('styleExamples').value});$('stylePanel').hidden=true;}catch(e){notice(e.message,true);}};
$('pauseCampaign').onclick=async()=>{try{const next=state.campaign.status==='PAUSED'?'ACTIVE':'PAUSED';if(confirm(next==='ACTIVE'?'Resume processing and approved sends?':'Pause campaign processing and sending?'))await mutate('/api/campaign/status',{id:campaignId,status:next});}catch(e){notice(e.message,true);}};
function displayBatch(result){
 batch=result;reviewed.clear();const manual=batch.kind==='manual';$('batchPanel').hidden=false;
 $('batchSummary').textContent=batch.count+' exact sequences. '+(batch.skipped?.length?batch.skipped.length+' skipped (see bulk results). ':'')+(manual?'Read each sequence and check its review box.':'Review all messages below.')+' Edits, schedules or changed status invalidate this preview.';
 const blocks=batch.samples.map(l=>{const d=el('details','batch-item');d.append(el('summary','',l.company+' · '+l.email),el('p','small',l.reason));for(const m of l.messages){d.append(el('strong','',m.step===0?'Initial: '+m.subject:'Follow-up '+m.step+': '+m.subject),el('pre','',m.body));const timing=m.scheduled_at||(m.step===0?l.scheduled_at:'');if(timing)d.append(el('p','schedule-label','Scheduled: '+when(timing)));}
 if(manual){const check=el('input');check.type='checkbox';check.onchange=()=>{if(check.checked)reviewed.add(l.id);else reviewed.delete(l.id);$('approveBatch').disabled=reviewed.size!==batch.count;};const label=makeLabel('I reviewed this entire sequence',check);label.className='check-label';d.append(label);}return d;});
 $('batchSamples').replaceChildren(...blocks);blocks.slice(0,manual?1:3).forEach(d=>d.open=true);$('approveBatch').disabled=manual;
 $('batchPanel').scrollIntoView({behavior:'smooth',block:'start'});
}
$('batchReview').onclick=async()=>{try{displayBatch(await api('/api/batch/preview',{campaign_id:campaignId}));}catch(e){notice(e.message,true);}};
$('closeBatch').onclick=()=>{$('batchPanel').hidden=true;batch=null;};
$('approveBatch').onclick=async()=>{try{if(!batch)throw new Error('Preview a batch first');if(confirm('Approve all '+batch.count+' exact sequences including follow-ups? Live mode may send automatically.')){
 const manual=batch.kind==='manual';await mutate(manual?'/api/bulk/approve':'/api/batch/approve',{token:batch.token,campaign_id:campaignId,reviewed_ids:[...reviewed],confirm:true});$('batchPanel').hidden=true;batch=null;
 }}catch(e){notice(e.message,true);}};
$('selectPage').onchange=()=>{for(const l of state.leads){if($('selectPage').checked)checked.add(l.id);else checked.delete(l.id);}renderList();updateSelection();};
$('selectAll').onclick=async()=>{try{const cid=campaignId,q=$('search').value,status=$('filter').value;const result=await api('/api/selection?'+new URLSearchParams({campaign_id:cid,q,status}));if(cid!==campaignId||q!==$('search').value||status!==$('filter').value)return;for(const id of result.ids)checked.add(id);renderList();updateSelection();}catch(e){notice(e.message,true);}};
$('clearSelection').onclick=()=>{resetSelection();renderList();};
function renderBulkInputs(){
 const area=$('bulkInputs');area.replaceChildren();const kind=$('bulkAction').value;
 if(['schedule','clear_schedule'].includes(kind)){const target=targetSelect();target.id='bulkTarget';area.append(makeLabel('Email',target));if(kind==='schedule'){const date=dateInput();date.id='bulkDate';area.append(makeLabel('Earliest send time ('+zone+')',date));}area.append(el('p','small','Applies the same schedule to each selected prospect. Approval, campaign timing and sending limits still apply.'));}
 else if(kind==='notes'){const notes=el('textarea');notes.id='bulkNotes';notes.maxLength=1000;area.append(makeLabel('Append to existing research notes',notes));}
 else if(kind==='replace'){const field=el('select');field.id='bulkField';for(const v of ['body','subject']){const o=el('option','',v);o.value=v;field.append(o);}const find=el('textarea');find.id='bulkFind';const repl=el('textarea');repl.id='bulkReplace';area.append(makeLabel('Draft field',field),makeLabel('Exact text to find',find),makeLabel('Replace with',repl),el('p','small','Only matching unapproved drafts change; review them again before approval.'));}
 else if(kind==='verify')area.append(el('p','small','Only confirm addresses you have independently checked and have a basis to contact. This is not an automatic deliverability check.'));
 else if(kind==='approve')area.append(el('p','small','Review up to 100 selected sequences per batch. Only valid pending drafts will be included.'));
}
$('bulkAction').onchange=renderBulkInputs;renderBulkInputs();
$('applyBulk').onclick=async()=>{const button=$('applyBulk');button.disabled=true;try{
 const ids=[...checked],kind=$('bulkAction').value,cid=campaignId;if(!ids.length)throw new Error('Select prospects first');
 if(kind==='approve'){const result=await api('/api/bulk/preview',{campaign_id:cid,ids});if(cid!==campaignId)return;reportBulk({...result,message:result.count+' sequences ready for review'});displayBatch(result);return;}
 const data={campaign_id:cid,ids,action:kind,confirm:true};
 if(['schedule','clear_schedule'].includes(kind)){data.target=$('bulkTarget').value;if(kind==='schedule'){if(!$('bulkDate').value)throw new Error('Choose a date and time');data.scheduled_at=new Date($('bulkDate').value).toISOString();}}
 if(kind==='notes')data.notes=$('bulkNotes').value;
 if(kind==='replace')Object.assign(data,{field:$('bulkField').value,find:$('bulkFind').value,replacement:$('bulkReplace').value});
 const label=$('bulkAction').selectedOptions[0].textContent;
 const prompt=kind==='verify'?'I independently checked these business addresses and my basis to contact them. Confirm '+ids.length+' selected?':label+' for '+ids.length+' selected prospects?'+(kind==='clear_schedule'?' Approved emails may become due immediately.':'');
 if(!confirm(prompt))return;
 const result=await api('/api/bulk',data);if(cid!==campaignId)return;notice(result.message);reportBulk(result);await refresh();
 }catch(e){notice(e.message,true);}finally{button.disabled=false;}};
document.querySelectorAll('.zone').forEach(n=>n.textContent='('+zone+')');
$('scheduleCampaignToggle').onclick=()=>{const box=$('campaignTiming');box.hidden=!box.hidden;if(!box.hidden)$('campaignTime').value=dateInput(state.campaign.scheduled_at).value;};
async function updateCampaignTime(clear){
 try{const input=$('campaignTime');if(!clear&&!input.value)throw new Error('Choose a date and time');if(!confirm(clear?'Clear campaign timing? Approved emails may become due now.':'Apply this earliest send time to the whole campaign?'))return;await mutate('/api/campaign/schedule',{campaign_id:campaignId,scheduled_at:clear?'':new Date(input.value).toISOString(),clear,confirm:true});$('campaignTiming').hidden=true;}catch(e){notice(e.message,true);}
}
$('saveCampaignTime').onclick=()=>updateCampaignTime(false);$('clearCampaignTime').onclick=()=>updateCampaignTime(true);
$('importToggle').onclick=()=>$('importPanel').hidden=!$('importPanel').hidden;
$('import').onclick=async()=>{const b=$('import');b.disabled=true;try{const f=$('file').files[0];if(!f)throw new Error('Select a CSV or XLSX');if(f.size>20000000)throw new Error('File too large (20 MB maximum)');if(state.campaign.legacy&&!confirm('Legacy campaign creates individually reviewed drafts. Continue?'))return;
 const a=new Uint8Array(await f.arrayBuffer());let binary='';for(let i=0;i<a.length;i+=32768)binary+=String.fromCharCode(...a.subarray(i,i+32768));
 await mutate('/api/import',{campaign_id:campaignId,filename:f.name,file:btoa(binary)});page=1;await refresh();
}catch(e){notice(e.message,true);}finally{b.disabled=false;}};
$('run').onclick=async()=>{try{const result=await api('/api/run',{});notice(result.message);setTimeout(refresh,3500);}catch(e){notice(e.message,true);}};
refresh();
