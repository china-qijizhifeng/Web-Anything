const $ = selector => document.querySelector(selector);
const all = selector => Array.from(document.querySelectorAll(selector));
function show(id) {
  const dialog = document.getElementById(id);
  if (dialog) dialog.showModal();
}
document.addEventListener('click', async event => {
  const node = event.target.closest('button,a,summary,dialog');
  all('details.pop[open]').forEach(menu => {
    if (!menu.contains(event.target)) menu.open = false;
  });
  if (!node) return;
  const data = node.dataset;
  if (node.tagName === 'DIALOG' && event.target === node) {
    const rect = node.getBoundingClientRect();
    if (event.clientX < rect.left || event.clientX > rect.right ||
        event.clientY < rect.top || event.clientY > rect.bottom) node.close();
  }
  if (data.open) show(data.open);
  if ('close' in data) node.closest('dialog').close();
  if (data.show) {
    const element = document.getElementById(data.show);
    element.hidden = !element.hidden;
    if (!element.hidden) element.focus();
  }
  if (data.more) {
    all(data.more).forEach(el => el.hidden = false);
    node.hidden = true;
  }
  if (data.copy) {
    const url = location.origin + data.copy;
    try {
      await navigator.clipboard.writeText(url);
      node.textContent = 'Copied!';
    } catch { node.textContent = url; }
  }
  if (data.note) {
    all('[name=id]').forEach(x => x.checked = x.value === data.note);
  }
});
document.addEventListener('keydown', event => {
  if (event.target.matches('input,textarea,select')) return;
  if (event.key === '/' || (event.key === 'k' && (event.metaKey || event.ctrlKey))) {
    event.preventDefault();
    show('search');
  }
  if (event.key === 't' && !event.metaKey && !event.ctrlKey) show('find');
  if (event.key === 'Escape') all('details.pop').forEach(el => el.open = false);
});
$('#search input').dataset.filter = '#suggestions a';
all('[data-filter]').forEach(input => input.addEventListener('input', () => {
  all(input.dataset.filter).forEach(el => {
    el.hidden = !el.textContent.toLowerCase().includes(input.value.toLowerCase());
  });
}));
all('[data-submit]').forEach(el => el.onchange = () => el.form.requestSubmit());
$('#notifications')?.addEventListener('change', event => {
  const checks = all('[name=id]');
  if (event.target.id === 'all') checks.forEach(el => el.checked = event.target.checked);
  $('#all').checked = checks.length > 0 && checks.every(el => el.checked);
  $('#bulk').hidden = !checks.some(el => el.checked);
});
$('#suggest')?.addEventListener('click', event => {
  $('[name=name]').value = event.target.textContent;
});
$('[name=description]')?.addEventListener('input', event => {
  if ($('#length')) $('#length').textContent = event.target.value.length + ' / 350 characters';
});
$('[name=readme]')?.addEventListener('change', event => {
  $('#switchtext').textContent = event.target.checked ? 'On' : 'Off';
});
$('#upload')?.addEventListener('change', async event => {
  const file = event.target.files[0];
  if (!file) return;
  if ($('[name=new]')) $('[name=path]').value = file.name;
  $('.editor').value = await file.text();
});
document.addEventListener('click',event=>{
 const el=event.target.closest('[data-starter],[data-prompt],[data-card]');
 if(!el) return;
 if('starter' in el.dataset) $('#starter').value=el.dataset.starter;
 if(el.dataset.prompt){const field=$('.chat textarea'); field.value=el.dataset.prompt;field.focus()}
 if(el.dataset.card && !event.target.closest('a,button,form,input,select,summary,label') && !getSelection().toString()) location.assign(el.dataset.card);
});
$('[data-mode]')?.addEventListener('change',e=>{
 const form=e.target.form, chat=e.target.value==='Interactive';
 form.method=chat?'post':'get';form.action=chat?'/copilot':'/search';e.target.name=chat?'':'type';
});
if ($('[data-mode]')?.value && $('[data-mode]').value!=='Interactive') $('[data-mode]').dispatchEvent(new Event('change'));
$('[data-copytext]')?.addEventListener('click',async e=>{
 const btn=e.currentTarget;
 const source=$(btn.dataset.copytext);
 const text=[...source.children].map(node=>({H2:'## ',H3:'### ',LI:'- '}[node.tagName]||'')+node.innerText).join('\n\n');
 try{await navigator.clipboard.writeText(text);btn.textContent='Copied!'}catch{const range=document.createRange();range.selectNodeContents(source);getSelection().removeAllRanges();getSelection().addRange(range)}
});
document.addEventListener('change',event=>{
 if(!event.target.matches('#selectissues,[name=ticket]'))return;
 const checks=all('[name=ticket]');
 if(event.target.id==='selectissues')checks.forEach(x=>x.checked=event.target.checked);
 $('#selectissues').checked=checks.length>0&&checks.every(x=>x.checked);
 $('#bulkissues').hidden=!checks.some(x=>x.checked);
});
document.addEventListener('click',async event=>{
 const btn=event.target.closest('[data-clipboard]');
 if(!btn)return;
 try{await navigator.clipboard.writeText(btn.dataset.clipboard);btn.textContent='Copied!'}
 catch{
  const target=btn.closest('.repo-setup') && (btn.closest('pre') || btn.parentNode.querySelector('input[readonly],code'));
  if(target instanceof HTMLInputElement){
   target.focus();
   target.select();
  }else{
   const range=document.createRange();
   range.selectNodeContents(target||btn.parentNode);
   getSelection().removeAllRanges();
   getSelection().addRange(range);
  }
  if(target){
   try{if(document.execCommand('copy')){btn.textContent='Copied!';return}}catch{}
   btn.title='Use your keyboard to copy the selected text';
  }
 }
});
$('.clear-query')?.addEventListener('click', event => {
  const form=event.currentTarget.form;
  form.elements.q.value='';
  form.querySelector('input[name=label]')?.remove();
  form.elements.q.focus();
});
const openedPanel = document.querySelector('.private-code dialog[data-auto-open]');
if (openedPanel) {
  openedPanel.showModal();
  const address = new URL(location.href);
  address.searchParams.delete('lists');
  address.searchParams.delete('access');
  history.replaceState(null, '', address.pathname + address.search);
}
document.querySelector('.remote-line input[readonly]')?.addEventListener('click', e => e.currentTarget.select());
