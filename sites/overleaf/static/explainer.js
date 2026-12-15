(()=>{
 const box=$('.explainer'),img=box.querySelector('img'),poster=img.getAttribute('src');
 const frames=box.dataset.images.split(' '),duration=Number(box.dataset.duration);
 const scrub=box.querySelector('input'),toggle=box.querySelector('.play-toggle'),output=box.querySelector('output');
 let time=0,last=0,playing=false,request;
 function clock(t){return Math.floor(t/60)+':'+String(Math.floor(t%60)).padStart(2,'0')}
 function seek(t){
  time=Math.max(0,Math.min(duration,t));scrub.value=time;
  scrub.style.setProperty('--played',100*time/duration+'%');
  const frame=time===0?poster:frames[Math.min(frames.length-1,Math.floor(time/10))];
  if(frame!==img.getAttribute('src'))img.src=frame;
  output.textContent=clock(time)+' / '+clock(duration);
 }
 function tick(now){
  if(!playing)return;
  seek(time+(now-last)/1000);last=now;
  if(time>=duration)play(false);else request=requestAnimationFrame(tick);
 }
 function play(on){
  playing=on;toggle.ariaLabel=playing?'Pause':'Play';
  toggle.firstElementChild.textContent=playing?'pause':'play_arrow';
  cancelAnimationFrame(request);
  if(on){if(time>=duration)seek(0);last=performance.now();request=requestAnimationFrame(tick)}
 }
 toggle.onclick=img.onclick=()=>play(!playing);
 scrub.oninput=()=>{last=performance.now();seek(Number(scrub.value))};
 const full=box.querySelector('.expand-video');
 full.onclick=()=>document.fullscreenElement?document.exitFullscreen():box.requestFullscreen();
 document.addEventListener('fullscreenchange',()=>full.ariaLabel=document.fullscreenElement?'Exit full screen':'Full screen');
 document.addEventListener('visibilitychange',()=>{if(document.hidden)play(false)});
 seek(0);
})();
