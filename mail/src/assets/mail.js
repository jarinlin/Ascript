let mails=[],filter='all',sel=0,query='',opened=false,box='inbox',srcFilter='',selId='',errorText='';
let total=0,hasMore=false,loading=false,searchTimer=0,pendingFiles=[],loadSeq=0;
const PAGE=40;
const TOKEN=new URLSearchParams(location.search).get('token')||localStorage.getItem('mail_token')||'';
if(TOKEN){localStorage.setItem('mail_token',TOKEN);document.cookie='mail_token='+encodeURIComponent(TOKEN)+';path=/;SameSite=Lax'}
function apiUrl(path){
 const u=new URL(path,location.origin);
 const endpoint=u.pathname.replace(/^\/api\//,'');
 const params=new URLSearchParams(u.search);
 params.delete('token');
 params.set('endpoint',endpoint);
 return '/cgi-bin/mail?'+params.toString();
}
function api(url,opt){
 opt=opt||{};
 opt.headers=Object.assign({},opt.headers||{},TOKEN?{Authorization:'Bearer '+TOKEN}:{});
 if(!opt.signal){
  const send=String(url).includes('/api/send')||String(url).includes('endpoint=send');
  opt.signal=AbortSignal.timeout(send?90000:25000);
 }
 return fetch(apiUrl(url),opt);
}
const mobile=()=>matchMedia('(max-width:900px)').matches;
const folderName=()=>({inbox:'INBOX',sent:'Sent Messages',junk:'Junk',deleted:'Deleted Messages',archive:'Archive'}[box]||'INBOX');
function toast(text){const t=document.getElementById('toast');t.textContent=text;t.classList.add('show');setTimeout(()=>t.classList.remove('show'),2800)}
function syncWindow(){document.querySelector('.window').classList.toggle('open-mail',opened&&mobile())}
async function openMail(){const m=view()[sel];if(!m)return;opened=true;selId=m.id;syncWindow();render();document.getElementById('reading').scrollTop=0;if(m.unread)await act('read',m.id)}
function closeMail(){opened=false;syncWindow();render()}
function focusSearch(){const el=document.getElementById(mobile()?'qm':'q');if(!el)return;el.focus();el.select()}
function setFilter(next){filter=next;sel=0;opened=false;syncWindow();load(true)}
async function showBox(nextBox,nextFilter){box=nextBox;filter=nextFilter||'all';srcFilter='';sel=0;opened=false;selId='';query='';syncWindow();await load(true)}
async function act(action,id){
 const r=await api('/api/action',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({action,id,folder:folderName()})});
 const d=await r.json();
 if(r.status===401){toast('需要访问令牌');return false}
 if(!d.ok){toast(d.error||'操作失败');return false}
 await load(true);
 return true}
const esc=s=>String(s).replace(/[&<>"]/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
function linkify(text){return esc(text).replace(/(https?:\/\/[^\s<]+)/g,'<a href="$1" target="_blank" rel="noopener noreferrer">$1</a>')}
const icon=p=>`<svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.5">${p}</svg>`;
function fmt(ts){const d=new Date(ts*1000),n=new Date();
 if(d.toDateString()===n.toDateString())return d.toTimeString().slice(0,5);
 if(d.toDateString()===new Date(n-864e5).toDateString())return'昨天';
 return(d.getMonth()+1)+'月'+d.getDate()+'日'}
function groupOf(ts){const d=new Date(ts*1000),n=new Date();
 if(d.toDateString()===n.toDateString())return'今天';
 if(d.toDateString()===new Date(n-864e5).toDateString())return'昨天';return'更早'}
function view(){return mails.filter(m=>srcFilter?m.src===srcFilter:true).filter(m=>filter==='code'?m.code:filter==='important'?(m.unread||m.code):true)}
function boxTitle(){return box==='sent'?'已发送':box==='junk'?'垃圾邮件':box==='deleted'?'已删除':box==='archive'?'归档':filter==='starred'?'星标':filter==='code'?'验证码':'收件箱'}
function bindSearch(el){
 if(!el||el.dataset.bound)return;
 el.dataset.bound='1';
 el.addEventListener('compositionstart',()=>{window._ime=1});
 el.addEventListener('compositionend',()=>{window._ime=0;queueSearch(el.value)});
 el.addEventListener('input',()=>{if(window._ime)return;queueSearch(el.value)});
}
function queueSearch(value){
 query=value.trim();
 clearTimeout(searchTimer);
 searchTimer=setTimeout(()=>load(true),280);
}
function render(){
 const un=mails.filter(m=>m.unread).length,cd=mails.filter(m=>m.code&&m.unread).length;
 document.getElementById('unreadline').textContent=(total?total+' 封 · ':'')+un+' 封未读';
 document.getElementById('boxtitle').textContent=boxTitle();
 const banner=document.getElementById('banner');banner.textContent=errorText;banner.classList.toggle('show',!!errorText);
 if(!document.getElementById('q'))document.getElementById('side').innerHTML=`
 <input class="searchbox" id="q" placeholder="搜索全部邮件" style="width:100%;outline:0;font:inherit">
 <button class="nav" data-nav="inbox" onclick="showBox('inbox','all')">${icon('<path d="M3 9h18v11H3zM3 9l3-5h12l3 5"/>')}收件箱${un?`<span class="n badge">${un}</span>`:''}</button>
 <button class="nav" data-nav="sent" onclick="showBox('sent','all')">${icon('<path d="M4 12h16M13 5l7 7-7 7"/>')}已发送</button>
 <button class="nav" data-nav="starred" onclick="showBox('inbox','starred')">${icon('<path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.1 6-5.4-3-5.4 3 1.1-6L3.2 9.4l6.1-.8z"/>')}星标</button>
 <button class="nav" data-nav="code" onclick="showBox('inbox','code')">${icon('<rect x="4" y="10" width="16" height="10" rx="2"/><path d="M8 10V7a4 4 0 0 1 8 0v3"/>')}验证码<span class="n">${cd}</span></button>
 <button class="nav" data-nav="archive" onclick="showBox('archive','all')">${icon('<path d="M3 7h18v13H3zM3 7l3-4h12l3 4"/>')}归档</button>
 <button class="nav" data-nav="junk" onclick="showBox('junk','all')">${icon('<path d="M3 6h18M8 6V4h8v2m-9 0 1 14h8l1-14"/>')}垃圾邮件</button>
 <button class="nav" data-nav="deleted" onclick="showBox('deleted','all')">${icon('<path d="M4 7h16M9 7V5h6v2m-8 0 1 13h8l1-13"/>')}已删除</button>
 <button class="nav" data-nav="settings" onclick="openSettings()">${icon('<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.7 1.7 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.7 1.7 0 0 0-1.8-.3 1.7 1.7 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.7 1.7 0 0 0-1-1.5 1.7 1.7 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.7 1.7 0 0 0 .3-1.8 1.7 1.7 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.7 1.7 0 0 0 1.5-1 1.7 1.7 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.7 1.7 0 0 0 1.8.3H9a1.7 1.7 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.7 1.7 0 0 0 1 1.5 1.7 1.7 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.7 1.7 0 0 0-.3 1.8V9c.3.6.9 1 1.5 1H21a2 2 0 1 1 0 4h-.1a1.7 1.7 0 0 0-1.5 1z"/>')}设置</button>
 <div class="label">来源</div>
 <button class="src" data-src="Gmail 转发" onclick="toggleSrc('Gmail 转发')"><span class="dot" style="background:#dc2626"></span>Gmail 转发</button>
 <button class="src" data-src="a@jarin.online" onclick="toggleSrc('a@jarin.online')"><span class="dot" style="background:#0071e3"></span>a@jarin.online</button>
 <button class="src" data-src="QQ 邮箱" onclick="toggleSrc('QQ 邮箱')"><span class="dot" style="background:#d97706"></span>QQ 邮箱</button>
 <div class="user"><div class="ava">J</div><div><b>Jarin</b><span>2979509783@qq.com</span></div></div>`;
 bindSearch(document.getElementById('q'));
 bindSearch(document.getElementById('qm'));
 const b=document.querySelector('.nav .badge');if(b)b.textContent=un;
 document.querySelectorAll('.nav .n:not(.badge)').forEach(e=>e.textContent=cd);
 document.querySelectorAll('.nav').forEach(btn=>{
  const key=btn.dataset.nav;
  btn.classList.toggle('on',box==='sent'?key==='sent':box==='junk'?key==='junk':box==='deleted'?key==='deleted':box==='archive'?key==='archive':key==='starred'?filter==='starred':key==='code'?filter==='code':key==='inbox'&&box==='inbox'&&filter!=='starred'&&filter!=='code')
 });
 document.querySelectorAll('#mobilenav button').forEach(btn=>{
  const key=btn.dataset.m;
  btn.classList.toggle('on',box==='sent'?key==='sent':box==='junk'?key==='junk':box==='deleted'?key==='deleted':key==='starred'?filter==='starred':key==='inbox'&&box==='inbox'&&filter!=='starred')
 });
 document.querySelectorAll('.src').forEach(btn=>btn.classList.toggle('on',btn.dataset.src===srcFilter));
 document.querySelectorAll('#seg button').forEach(btn=>btn.classList.toggle('on',btn.dataset.f===filter||((filter==='starred'||box!=='inbox')&&btn.dataset.f==='all')));
 ['q','qm'].forEach(id=>{const el=document.getElementById(id);if(el&&document.activeElement!==el)el.value=query});
 syncWindow();
 const v=view();
 if(selId){const i=v.findIndex(m=>m.id===selId);if(i>=0)sel=i}
 if(sel>=v.length)sel=Math.max(0,v.length-1);
 if(v[sel])selId=v[sel].id;
 let last='',html='';
 v.forEach((m,i)=>{const g=groupOf(m.ts);if(g!==last){html+=`<div class="group">${g}</div>`;last=g}
 html+=`<div class="item ${i===sel?'on':''}" data-i="${i}">
 <div class="row1"><span class="from ${m.unread?'':'read'}">${esc(box==='sent'?(m.to||m.from):m.from)}</span><span class="time">${fmt(m.ts)}</span></div>
 <div class="sub">${esc(m.subject)}</div><div class="prev">${esc(m.preview)}</div>
 ${(m.src||m.code)?`<div class="tags">${m.src?`<span class="tag">${esc(m.src)}</span>`:''}${m.code?`<span class="tag code">${esc(m.code)}</span>`:''}</div>`:''}
 </div>`});
 if(hasMore)html+=`<button class="more" id="morebtn" ${loading?'disabled':''}>${loading?'加载中…':'加载更多'}</button>`;
 document.getElementById('list').innerHTML=html||`<div class="group">${loading?'正在加载邮件…':'没有符合条件的邮件'}</div>`;
 document.querySelectorAll('.item').forEach(el=>el.onclick=()=>{sel=+el.dataset.i;openMail()});
 const more=document.getElementById('morebtn');if(more)more.onclick=()=>loadMore();
 const m=v[sel];
 const restore=box==='deleted'||box==='junk'?`<button class="btn" onclick="act('restore','${m.id}')">移回收件箱</button>`:'';
 document.getElementById('reading').innerHTML=m?`
 <div class="crumb"><button class="backbtn" type="button" onclick="closeMail()">${icon('<path d="M15 18 9 12l6-6"/>')}返回</button><span>${esc(boxTitle())}</span><span>/</span><span>${esc(m.from)}</span>
 <div class="tools">
 <button class="tool ${m.flagged?'on':''}" title="星标" onclick="act('${m.flagged?'unstar':'star'}','${m.id}')">${icon('<path d="m12 3 2.7 5.6 6.1.8-4.5 4.2 1.1 6-5.4-3-5.4 3 1.1-6L3.2 9.4l6.1-.8z"/>')}</button>
 <button class="tool" title="${m.unread?'标为已读':'标为未读'}" onclick="act('${m.unread?'read':'unread'}','${m.id}')">${icon(m.unread?'<path d="M20 6 9 17l-5-5"/>':'<path d="M4 4h16v16H4z"/>')}</button>
 </div></div>
 <div class="title">${esc(m.subject)}</div>
 <div class="meta"><div class="ava">${esc((m.from||'?').slice(0,1).toUpperCase())}</div>
 <div><b>${esc(m.from)}</b><span>${esc(m.addr)}${m.to?' · 至 '+esc(m.to):''}</span></div>
 <time>${new Date(m.ts*1000).toLocaleString('zh-CN',{month:'long',day:'numeric',hour:'2-digit',minute:'2-digit'})}</time></div>
 ${m.code?`<div class="codecard"><small>VERIFICATION CODE</small><div class="bigcode">${esc(m.code)}</div>
 <button class="copy" onclick="copyCode('${esc(m.code)}',this)">复制验证码</button></div>`:''}
 <div class="text">${linkify(m.body||m.preview)}</div>
 ${m.attachments&&m.attachments.length?`<div class="tags attach" style="margin:20px 0 0">${m.attachments.map(a=>`<a class="tag" href="${apiUrl('/api/attach?folder='+encodeURIComponent(folderName())+'&id='+encodeURIComponent(m.id)+'&name='+encodeURIComponent(a))}">${esc(a)}</a>`).join('')}</div>`:''}
 <div class="actions"><button class="btn primary" onclick="replyMail()">回复</button>
 <button class="btn" onclick="forwardMail()">转发</button>
 ${restore}
 <button class="btn" onclick="act('archive','${m.id}')">归档</button>
 <button class="btn" onclick="act('spam','${m.id}')">移到垃圾邮件</button>
 <button class="btn" onclick="compose('','')">写邮件</button><button class="btn" onclick="if(confirm('删除这封邮件？'))act('delete','${m.id}')">删除</button></div>`
 :'<div class="group">选择一封邮件</div>'}
function toggleSrc(src){srcFilter=srcFilter===src?'':src;sel=0;opened=false;render()}
function copyCode(code,btn){navigator.clipboard.writeText(code).then(()=>{btn.textContent='已复制';btn.classList.add('done');setTimeout(()=>{btn.textContent='复制验证码';btn.classList.remove('done')},1200)}).catch(()=>toast('复制失败'))}
function listUrl(offset){
 const params=new URLSearchParams({folder:folderName(),offset:String(offset),limit:String(PAGE),q:query,filter:filter==='unread'||filter==='starred'?filter:'all'});
 return '/api/list?'+params.toString();
}
async function load(reset){
 if(location.protocol==='file:'){mails=[];errorText='请通过本地服务打开';render();return}
 const seq=++loadSeq;
 loading=true;
 try{
  const r=await api(listUrl(0));
  const d=await r.json();
  if(seq!==loadSeq)return;
  errorText=r.status===401?'需要访问令牌':(d.error||'');
  const next=d.mails||[];
  if(!reset){
   const old=new Set(mails.map(m=>m.id));
   const fresh=next.filter(m=>m.unread&&!old.has(m.id));
   if(fresh.length&&old.size)toast('新邮件 · '+fresh[0].subject);
   const keep=mails.filter(m=>!next.some(x=>x.id===m.id));
   mails=next.concat(keep);
  }else{
   mails=next;sel=0;opened=false;
  }
  total=d.total||mails.length;
  hasMore=!!d.has_more||mails.length<total;
 }catch(e){if(seq===loadSeq)errorText=e.name==='TimeoutError'?'加载超时，正在重试':'无法连接邮箱服务'}
 if(seq!==loadSeq)return;
 loading=false;
 render();
 if(errorText&&!mails.length)setTimeout(()=>{if(!loading&&!mails.length)load(true)},1200);
}
async function loadMore(){
 if(loading||!hasMore)return;
 const seq=loadSeq;
 loading=true;render();
 try{
  const d=await(await api(listUrl(mails.length))).json();
  if(seq!==loadSeq)return;
  const extra=(d.mails||[]).filter(m=>!mails.some(x=>x.id===m.id));
  mails=mails.concat(extra);
  total=d.total||total;
  hasMore=!!d.has_more;
 }catch(e){toast('加载更多失败')}
 if(seq!==loadSeq)return;
 loading=false;render();
}
document.getElementById('seg').onclick=e=>{if(!e.target.dataset.f)return;if(box!=='inbox'){showBox('inbox',e.target.dataset.f);return}setFilter(e.target.dataset.f)};
document.getElementById('mobilenav').onclick=e=>{const key=e.target.dataset.m;if(!key)return;
 if(key==='settings')openSettings();else if(key==='sent')showBox('sent','all');else if(key==='junk')showBox('junk','all');else if(key==='deleted')showBox('deleted','all');else showBox('inbox',key==='starred'?'starred':'all')};
document.getElementById('list').addEventListener('scrollend',()=>{
 const el=document.getElementById('list');
 if(el.scrollTop+el.clientHeight>el.scrollHeight-80)loadMore();
});
document.onkeydown=e=>{
 if(document.getElementById('composer').open||document.getElementById('settings').open)return;
 const typing=e.target.closest&&e.target.closest('input,textarea,[contenteditable]');
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();focusSearch();return}
 if(e.key==='/'&&!typing){e.preventDefault();focusSearch();return}
 if(e.key==='Escape'){if(typing){e.target.blur();return}if(opened&&mobile())closeMail();return}
 if(typing)return;
 const v=view();
 if(e.key==='j'){sel=Math.min(sel+1,Math.max(v.length-1,0));selId=v[sel]?.id||'';render();document.querySelector('.item.on')?.scrollIntoView({block:'nearest',behavior:'smooth'})}
 if(e.key==='k'){sel=Math.max(sel-1,0);selId=v[sel]?.id||'';render();document.querySelector('.item.on')?.scrollIntoView({block:'nearest',behavior:'smooth'})}
 if(e.key==='Enter'){e.preventDefault();openMail()}};
function currentMail(){return view()[sel]}
function replyMail(){const m=currentMail();if(!m)return;compose(m.addr,'Re: '+m.subject,'\n\n---- 原始邮件 ----\n'+(m.body||''))}
function forwardMail(){const m=currentMail();if(!m)return;compose('','Fwd: '+m.subject,'\n\n---- 转发邮件 ----\n发件人: '+(m.from||'')+' <'+(m.addr||'')+'>\n主题: '+(m.subject||'')+'\n\n'+(m.body||''))}
function compose(to,subject,body){
 document.getElementById('composeTitle').textContent=subject&&subject.startsWith('Re:')?'回复':subject&&subject.startsWith('Fwd:')?'转发':'写邮件';
 document.getElementById('cto').value=to||'';
 document.getElementById('ccc').value='';
 document.getElementById('csubj').value=subject||'';
 document.getElementById('cbody').value=body||'';
 document.getElementById('cfile').value='';
 pendingFiles=[];document.getElementById('filelist').textContent='';
 document.getElementById('composer').showModal()}
document.getElementById('ccancel').onclick=()=>document.getElementById('composer').close();
document.getElementById('cfile').onchange=e=>{
 pendingFiles=[...e.target.files];
 document.getElementById('filelist').textContent=pendingFiles.map(f=>f.name).join('、');
};
function readFile(file){return new Promise((resolve,reject)=>{const r=new FileReader();r.onload=()=>resolve(String(r.result).split(',')[1]||'');r.onerror=reject;r.readAsDataURL(file)})}
document.getElementById('composeForm').onsubmit=async e=>{
 e.preventDefault();
 const to=document.getElementById('cto').value.trim();
 const cc=document.getElementById('ccc').value.trim();
 const subject=document.getElementById('csubj').value;
 const body=document.getElementById('cbody').value;
 if(!to){toast('请填写收件人');return}
 try{
  const attachments=[];
  for(const file of pendingFiles)attachments.push({name:file.name,data:await readFile(file)});
  const d=await(await api('/api/send',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({to,cc,subject,body,attachments})})).json();
  if(d.ok){document.getElementById('composer').close();toast('已发送');if(box==='sent')load(true)}
  else toast('发送失败 '+(d.error||''));
 }catch(err){toast('发送失败')}
};
async function openSettings(){
 const d=await(await api('/api/settings')).json();
 document.getElementById('swurl').value=d.webhook_url||'';
 document.getElementById('swid').value=d.webhook_app_id||'';
 document.getElementById('swkey').value='';
 document.getElementById('swkey').placeholder=d.webhook_app_key_set?'app_key 已保存，留空则不修改':'app_key';
 document.getElementById('semail').value=d.email||'';
 document.getElementById('sauthcode').value='';
 document.getElementById('sauthcode').placeholder=d.auth_ready?'授权码已保存，留空则不修改':'QQ 邮箱授权码';
 document.getElementById('sauth').textContent=d.auth_ready?'当前已加载加密保存的邮箱授权码。':'尚未加载授权码。请在上方填写 QQ 邮箱和授权码后保存。';
 document.getElementById('settings').showModal();
}
document.getElementById('scancel').onclick=()=>document.getElementById('settings').close();
document.getElementById('settingsForm').onsubmit=async e=>{
 e.preventDefault();
 try{
  const d=await(await api('/api/settings',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({
   email:document.getElementById('semail').value.trim(),
   auth_code:document.getElementById('sauthcode').value.trim(),
   webhook_url:document.getElementById('swurl').value.trim(),
   webhook_app_id:document.getElementById('swid').value.trim(),
   webhook_app_key:document.getElementById('swkey').value.trim()
  })})).json();
  if(d.ok){document.getElementById('settings').close();toast('设置已保存')}
  else toast(d.error||'保存失败');
 }catch(err){toast('保存失败')}
};
document.getElementById('stest').onclick=async()=>{
 try{
  const d=await(await api('/api/speak-test',{method:'POST',headers:{'Content-Type':'application/json'},body:'{}'})).json();
  toast(d.ok?'已发送测试播报':(d.error||'测试失败'));
 }catch(err){toast('测试失败')}
};
addEventListener('resize',()=>{if(!mobile())opened=false;syncWindow()});
bindSearch(document.getElementById('qm'));
loading=true;
render();
load(true);setInterval(()=>{if(query||loading)return;if(errorText&&!mails.length)load(true);else if(mails.length&&mails.length<=PAGE)load(false)},5000);
