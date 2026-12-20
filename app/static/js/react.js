(function(){
var tok=''; try{tok=localStorage.getItem('vt')||'';}catch(e){}
document.addEventListener('click',function(e){
  var b=e.target.closest('button.rx'); if(!b) return;
  var art=b.closest('.cm'), cur=+art.dataset.mine, v=+b.dataset.v, next=cur===v?0:v;
  b.disabled=true;
  fetch('/api/reactions',{method:'POST',headers:{'Content-Type':'application/json'},
    body:JSON.stringify({vote_id:+art.dataset.vote,side:art.dataset.side,value:next,token:tok})})
  .then(function(r){return r.json();}).then(function(j){
    if(!j.ok) throw 0;
    art.querySelectorAll('button.rx').forEach(function(x){
      var n=x.querySelector('.n'), xv=+x.dataset.v, val=+n.textContent;
      if(xv===cur) val=Math.max(0,val-1);
      if(xv===next) val+=1;
      n.textContent=val; x.classList.toggle('on',xv===next);
    });
    art.dataset.mine=next; document.getElementById('rx-err').hidden=true;
  }).catch(function(){document.getElementById('rx-err').hidden=false;})
  .then(function(){b.disabled=false;});
});})();
