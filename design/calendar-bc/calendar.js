const $=s=>document.querySelector(s), modes=['День','Неделя','Месяц','Список'],days='Пн Вт Ср Чт Пт Сб Вс'.split(' '),types=['Суд','Личное','Срок','Задача'],states=['Подтверждено','Перенесено','Отменено','По плану']
const rows=[
[12,'09:15','Заседание','Западный',11],[12,'13:00','Подать отзыв','Северный',12,3,2],[12,'16:30','Тренировка','',0,3,1],
[13,'10:00','Апелляция','Окружной',13],[13,'11:45','Допрос свидетеля','Южный',14,2],[13,'14:00','Прения','Западный',15],[13,'17:00','Сверить расчёт','',0,3,3],
[14,'09:00','Предварительное заседание','Северный',16],
[14,'10:30','Рассмотрение жалобы','Окружной',17],
[14,'10:30','Прения сторон','Западный',18],
[14,'12:15','Обед','',0,3,1],
[14,'14:00','Исследование доказательств','Южный',19,1],
[14,'15:30','Оглашение решения','Северный',20,2],
[14,'16:15','Подать возражения','Окружной',21,3,2],
[14,'18:00','Бассейн','',0,3,1],
[15,'09:30','Заседание','Западный',22],[15,'12:00','Подготовить отзыв','',0,3,3],[15,'15:15','Апелляция','Окружной',23],
[16,'10:15','Прения сторон','Южный',24],[16,'14:00','Экспертиза','Северный',25],[17,'11:00','Велопрогулка','',0,3,1],
[5,'10:30','Апелляция','Окружной',26],[7,'14:30','Заседание','Южный',27],[20,'11:00','Прения','Северный',28],[22,'14:00','Заседание','Южный',29],[26,'12:00','Подать жалобу','Западный',30,3,2],[29,'14:30','Прения','Северный',31]
].map(([d,t,title,c,n,s=0,k=0],id)=>({d,t,title,c:c?c+' суд':'',num:n?'ДМ-'+n+'/26':'',s,k,id,h:n?1+n%6:''}))
let m=0,d=14,f=-1
const range=n=>Array.from({length:n},(_,i)=>i), date=i=>new Date(2026,9,i),fmt=(i,opt={day:'numeric',month:'long'})=>date(i).toLocaleDateString('ru',opt),mon=i=>i-(date(i).getDay()+6)%7,day=i=>date(i).getDate(), on=i=>rows.filter(r=>r.d==i&&(f<0||r.k==f)).sort((x,y)=>x.t.localeCompare(y.t)),hit=r=>r.s!=2&&rows.some(x=>x!=r&&x.s!=2&&x.d==r.d&&x.t==r.t)
const icons={left:'M15 5l-7 7 7 7',right:'M9 5l7 7-7 7',filter:'M3 7h6m4 0h8M3 17h10m4 0h4M9 4h4v6H9zM13 14h4v6h-4z',add:'M12 4v16M4 12h16',0:'M2 9l10-6 10 6H2zm3 3v6m5-6v6m4-6v6m5-6v6M2 21h20',1:'M16 8a4 4 0 1 1-8 0 4 4 0 1 1 8 0M4 21a8 7 0 0 1 16 0',2:'M5 22V3h14l-3 5 3 5H5',3:'M4 4h16v16H4zM8 12l3 3 5-6',cal:'M3 5h18v16H3zM7 3v4m10-4v4M3 10h18M8 15h2m4 0h2'}
const icon=i=>'<svg aria-hidden="true" viewBox="0 0 24 24"><path d="'+icons[i]+'"/></svg>',btn=(label,action,cl='',attrs='')=>'<button class="'+cl+'" onclick="'+action+'" '+attrs+'>'+label+'</button>',go=i=>'d='+i+';m=0;render()',status=r=>'<span class="state s'+r.s+'">'+['✓ ','→ ','× ',''][r.s]+states[r.s]+'</span>',conf=r=>hit(r)?'<strong class="warn">! Совпадение</strong>':'',kind=r=>'<span class="kind k'+r.k+'">'+icon(r.k)+types[r.k]+'</span>'
function eventRow(r,style='line'){
const where=r.c?r.c+' · зал '+r.h:'',time='<b class="time">'+(r.s==1?'<del>13:00</del>':'')+r.t+'</b>',title='<b class="title">'+r.title+'</b>',loc='<span class="loc">'+where+'</span>',num='<span class="num">'+r.num+'</span>'
let content=style=='tile'?time+kind(r)+title+(where?'<span class="venue">'+where+' · '+r.num+'</span>':'')+'<section>'+status(r)+conf(r)+'</section>':time+kind(r)+loc+num+title+'<section>'+status(r)+conf(r)+'</section>'
return btn(content,'detail('+r.id+')',style+' st'+r.s+(hit(r)?' clash':''))
}
function details(r){return '<div class="info">'+kind(r)+'<h2>'+(r.id==8?'Рассмотрение апелляционной жалобы на определение об обеспечении иска по договору поставки':r.title)+'</h2>'+status(r)+'<hr><small>Дата и время</small><b>'+fmt(r.d)+' '+date(r.d).getFullYear()+' · '+r.t+'</b>'+(r.s==1?'<p>Прежнее время <del>13:00</del></p>':'')+(r.c?'<small>Суд</small><b>'+(r.id==8?'Окружной суд Верхнеречного демонстрационного округа':r.c)+'</b><small>Дело и зал</small><b>'+r.num+' · зал '+r.h+'</b><small>Адрес</small><b>ул. Модельная, '+(10+r.h)+'</b>':'')+(hit(r)?'<article>Одновременно в '+r.t+rows.filter(x=>x!=r&&x.t==r.t&&x.d==r.d&&x.s!=2).map(x=>btn(x.title+' · '+(x.c||types[x.k])+' '+x.num,'detail('+x.id+')')).join('')+'</article>':'')+'</div>'}
function popup(s){let q=$('dialog');q.innerHTML=s+btn('Закрыть',"this.closest('dialog').close()",'close');q.querySelector('h2').id='dialogTitle';if(!q.open)q.showModal();q.querySelector('input,button.close').focus();q.scrollTop=0}
function detail(i){popup(details(rows[i]))}
function add(){popup('<h2>Личная запись</h2><p>Только в этом макете до перезагрузки страницы.</p><form><label>Дата<input type=date required value="'+[date(d).getFullYear(),String(date(d).getMonth()+1).padStart(2,'0'),String(day(d)).padStart(2,'0')].join('-')+'"></label><label>Время<input required type=time value="11:00"></label><label>Название<input required maxlength=60 pattern=".*\\S.*"></label><button class="primary">Добавить</button></form>');$('form').onsubmit=e=>{e.preventDefault();let [dt,t,v]=e.target.elements;d=1+(dt.valueAsNumber-Date.UTC(2026,9,1))/86400000;rows.push({d,t:t.value,title:v.value.replaceAll('&','&amp;').replaceAll('<','&lt;'),id:rows.length,c:'',num:'',k:1,s:3});m=0;f=-1;$('dialog').close();render()}}
function filters(){popup('<h2>Тип записи</h2>'+['Все записи',...types].map((x,i)=>btn(x,'f='+(i-1)+';this.closest(\'dialog\').close();render()',f==i-1?'primary':'')).join(' '))}
function shift(n){d=m==2?d-day(d)+1+(n>0?new Date(date(d).getFullYear(),date(d).getMonth()+1,0).getDate():-new Date(date(d).getFullYear(),date(d).getMonth(),0).getDate()):d+n*(m?7:1);render()}
function grid(mini=false){let first=d-day(d)+1,start=mon(first),count=Math.ceil((first-start+new Date(date(d).getFullYear(),date(d).getMonth()+1,0).getDate())/7)*7
return '<div class="grid '+(mini?'mini':'')+'">'+days.map(x=>'<small>'+x+'</small>').join('')+range(count).map(j=>{let i=start+j,l=on(i);return btn('<b>'+day(i)+'</b>'+(mini?'':l.slice(0,2).map(r=>'<span class="brief s'+r.s+'">'+r.t+' '+['✓','→','×',''][r.s]+' '+(r.k==2?'Срок':r.c||r.title)+'</span>').join('')+(l.length>2?'<small>Ещё '+(l.length-2)+'</small>':''))+(l.some(hit)?'<strong class="collision">!</strong>':'')+(l.length?'<em>'+l.length+'</em>':''),go(i),(i==d?'active ':date(i).getMonth()!=date(d).getMonth()?'dim ':'')+(l.length?'has':''),'aria-label="'+fmt(i)+', записей '+l.length+(l.some(hit)?', конфликт':'')+'"')}).join('')+'</div>'}
const empty='<div class="empty">Нет записей. '+btn('Добавить личную','add()')+'</div>'
const narrow=matchMedia('(max-width:950px)')
narrow.addEventListener('change',()=>render())
function render(){
 const focus=document.activeElement.dataset.key
 const first=mon(d),week=range(7).map(i=>first+i),l=on(d)
 const month=fmt(d,{month:'long',year:'numeric'}).replace(' г.','')
 const period=m==2?month:m?fmt(first)+' - '+fmt(first+6):fmt(d)+', '+fmt(d,{weekday:'long'})
 const top='<nav><b>'+icon('cal')+' CourtMonitor</b><span>Календарь юриста</span><small>Концепция B + C</small></nav>'
 const tools='<header><h1 tabindex="-1" aria-live="polite">'+period+'</h1><div>'+
 btn(icon('left'),'shift(-1)','','data-key="back" aria-label="Предыдущий период"')+
 btn('Сегодня','d=14;render()','','data-key="now"')+
 btn(icon('right'),'shift(1)','','data-key="next" aria-label="Следующий период"')+'</div>'+
 '<div class="modes" role="group" aria-label="Вид календаря">'+
 modes.map((x,i)=>btn(x,'m='+i+';render()',i==m?'active':'','data-key="mode'+i+'" aria-pressed="'+(m==i)+'"')).join('')+'</div><div>'+
 btn(icon('filter')+(f<0?'Фильтры':types[f]),'filters()',f<0?'':'active','data-key="filter"')+
 btn(icon('add')+'Добавить','add()','primary','data-key="new"')+'</div></header>'
 const strip='<div class="strip">'+week.map((i,j)=>btn(days[j]+' <b>'+day(i)+'</b><small>'+on(i).length+'</small>',
 m==1?'d='+i+';render()':go(i),i==d?'active':'','data-key="day'+j+'" aria-pressed="'+(d==i)+'" aria-label="'+fmt(i)+', записей '+on(i).length+'"')).join('')+'</div>'
 const table=list=>list.map(r=>eventRow(r)).join('')||empty
 const head='<div class="line labels"><span>Время</span><span>Тип</span><span>Суд и зал</span><span>Дело</span><span>Событие</span><span>Статус</span></div>'
 const summary='<div class="summary"><b>Всего '+l.length+'</b><span>Заседаний без отмен: '+l.filter(r=>!r.k&&r.s!=2).length+'</span>'+
 (l.some(hit)?btn('! Конфликт в '+[...new Set(l.filter(hit).map(x=>x.t))].join(', '),'detail('+l.find(hit).id+')','warn'):'')+'</div>'
 const column=j=>'<section>'+btn(days[j]+' '+day(first+j)+'<small>'+on(first+j).length+'</small>',go(first+j),first+j==d?'active':'','aria-label="Открыть '+fmt(first+j)+', записей '+on(first+j).length+'"')+
 (on(first+j).map(r=>eventRow(r,'tile')).join('')||'<p>Нет записей</p>')+'</section>'
 const panorama=narrow.matches?strip+summary+(l.map(r=>eventRow(r,'tile')).join('')||empty):
 '<div class="week">'+range(7).map(column).join('')+'</div>'
 const list=week.filter(i=>on(i).length).map(i=>'<h3>'+fmt(i,{weekday:'long',day:'numeric',month:'long'})+'</h3>'+table(on(i))).join('')
 const view=[strip+summary+head+table(l),panorama,grid(),list?'<div class="list">'+head+list+'</div>':empty]
 $('main').innerHTML=top+tools+view[m]+'<footer>Вымышленные данные · Сегодня в макете 14 октября 2026 года · Московское время</footer>'
 if(focus)($('[data-key="'+focus+'"]')||$('h1')).focus({preventScroll:true})
 else if(document.body.dataset.ready)$('h1').focus({preventScroll:true})
 document.body.dataset.ready=1
}
document.addEventListener('keydown',e=>{
 if($('dialog').open||e.altKey||e.ctrlKey||e.metaKey||e.shiftKey)return
 const b=e.target.closest('.strip button,.modes button,.grid button')
 if(!b||!['ArrowRight','ArrowLeft','ArrowDown','ArrowUp'].includes(e.key))return
 e.preventDefault()
 const group=[...b.parentElement.querySelectorAll('button')]
 const step=b.closest('.grid')&&['ArrowDown','ArrowUp'].includes(e.key)?7:1
 group[group.indexOf(b)+step*(['ArrowDown','ArrowRight'].includes(e.key)?1:-1)]?.focus()
})
render()
