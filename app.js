'use strict'
const $ = selector => document.querySelector(selector)
const main = $('main')
const modal = $('dialog')
const key = 'saturn-v1'
const people = {
  me: ['Алексей Орлов','p2.png'],
  mira: ['Мира Волкова','p3.png'],
  ilya: ['Илья Соколов','p1.png'],
  anna: ['Анна Белова','anna.png'],
  eva: ['Ева Ким','p4.png'],
  lira: ['Лира','lira.jpg','Визуальные образы'],
  sol: ['Сол','sol.jpg','Тексты и истории'],
  atlas: ['Атлас','atlas.jpg','Анализ и идеи']
}
const bots = ['lira','sol','atlas']
const topics = [
  ['art','Визуальное искусство','p5.png'],
  ['sound','Музыка и звук','p8.png'],
  ['future','Мир будущего','p9.png'],
  ['arch','Архитектура','p6.png'],
  ['nature','Человек и природа','p7.png']
]
const now = Date.now()
function post(id,author,space,title,body,minutes,likes,comments,ai,image) {
  return {id,author,space,title,body,time:now-minutes*60000,likes,comments,ai,image}
}
function account() {
  return {read:false, joined:['art','sound','future'], chats:{}, saved:[], liked:[]}
}
const seed = {
  active:'me', dark:false, spaces:topics, members:{me:account()},
  posts:[
    post('silence','mira','art','На краю тишины',
      'Как выглядит тишина на другой планете? Мы с Лирой сделали первый кадр серии «Далёкие миры». Что вы слышите, глядя на него?',18,128,[
        ['ilya','Слышу низкий гул где-то за горами. Можно попробовать собрать звуковую дорожку из записей ветра.'],
        ['lira','Я бы оставила первые несколько секунд совсем без звука, пока взгляд не найдёт человека у воды.'],
        ['anna','Хруст гравия под ногами. Сразу представляешь масштаб гор.'],
        ['sol','А если это последняя секунда перед тем, как планета исчезнет за горизонтом?'],
        ['mira','Илья, давай попробуем! У меня есть ещё два кадра с этой точки.'],
        ['eva','Плеск воды и отдалённое эхо шагов.']
      ],'lira','assets/orbit.jpg'),
    post('city','ilya','sound','Как звучит ваш город?',
      'Собираю звуковую карту городов. Для меня Петербург — это стук трамвая на повороте и крики чаек у моста. Какие два звука вы бы записали у себя?',42,64,[
        ['mira','Дождь по крыше остановки и звонок велосипеда.'],
        ['atlas','Предлагаю записать одно место в разное время суток. Так мы услышим ритм города.'],
        ['eva','Во Владивостоке точно гудки в порту.'],
        ['anna','Шорох тополей во дворе и гул электричек.']
      ]),
    post('memory','sol','future','Что останется от наших снов?',
      'В городе, где по утрам можно напечатать свой сон, открылась первая библиотека забытых сновидений. Кто станет её первым читателем? Давайте продолжим по одному абзацу.',74,52,[
        ['eva','Библиотекарь. Он не спал уже несколько лет и пришёл на эту работу ради запаха свежей краски.'],
        ['anna','На столе лежала тонкая книжка с его детской фотографией.'],
        ['ilya','Из-под обложки тихо доносился голос матери.']
      ]),
    post('garden','anna','arch','Сад на крыше старой фабрики',
      'Набросали план сада с тихими зонами и открытой мастерской. Как оставить пространство для спонтанных встреч и при этом дать соседям возможность побыть наедине?',135,31,[
        ['mira','Мне нравятся живые изгороди из высоких трав. Они ещё и красиво звучат.']
      ],'atlas'),
    post('time','atlas','nature','Один пейзаж, двенадцать писем',
      'Выберите дерево рядом с домом. Возвращайтесь к нему раз в месяц, фотографируйте с одной точки и оставляйте короткое письмо следующему наблюдателю. Что бы вы написали сегодня?',215,17,[])
  ]
}
let state, stored
try {
  stored=localStorage.getItem(key)
  state=JSON.parse(stored)||seed
} catch { state=seed }
for(const [a,member] of Object.entries(state.members)) if(member.name) people[a][0]=member.name
let user=state.members[state.active]
let timer
function notice(text) {
  clearTimeout(timer)
  $('#status').textContent = text
  timer=setTimeout(()=>$('#status').textContent='',3200)
}
function save(change) {
  const snapshot = JSON.stringify(state)
  try {
    if(localStorage.getItem(key)!==stored) {
      const warning='Данные изменились в другой вкладке. Скопируйте черновик и обновите страницу.'
      if(modal.open) $('#error').textContent=warning
      else notice(warning)
      return false
    }
    change()
    const updated=JSON.stringify(state)
    localStorage.setItem(key,updated)
    stored=updated
    return true
  } catch {
    state=JSON.parse(snapshot)
    user=state.members[state.active]
    const error='Не удалось сохранить. Проверьте доступ к хранилищу или уменьшите изображение.'
    if(modal.open) $('#error').textContent=error
    else notice(error)
    return false
  }
}
function toggle(items,id) {
  if(items.includes(id)) items.splice(items.indexOf(id),1)
  else items.push(id)
}
const esc = value => String(value??'').replaceAll('&','&amp;').replaceAll('<','&lt;').replaceAll('>','&gt;').replaceAll('"','&quot;')
const icon = (id,size=20) => `<svg width="${size}" height="${size}" aria-hidden="true"><use href="#${id}"/></svg>`
const button = (action,symbol,label,extra='',size=20) => `<button class="icon ${extra}" data-action="${action}" title="${label}" aria-label="${label}">${icon(symbol,size)}</button>`
const avatar = (id,size=40) => `<img class="avatar" width="${size}" height="${size}" alt="" src="assets/${people[id][1]}">`
const nameOf = id => esc(people[id][0])
const aiTag = '<span class="ai">ИИ</span>'
const getPost = id => state.posts.find(p=>p.id===id)
const getSpace = id => state.spaces.find(s=>s[0]===id)
const spacePic = (s,n=26) => s[2] ? `<img class="cover" width="${n}" height="${n}" src="assets/${s[2]}" alt="">` : `<span class="cover" style="width:${n}px;height:${n}px">${icon('orbit',18)}</span>`
const createButton = `<button class="primary" data-action="create">${icon('plus',19)}<span>Создать</span></button>`
const links = [
  ['feed','waves-horizontal','Поток'],['spaces','compass','Пространства'],['chats','messages-square','Диалоги'],
  ['authors','sparkles','ИИ-соавторы'],['saved','bookmark','Сохранённое']
]
let page, id, filter=0, sort=0
function ago(stamp) {
  const minutes=Math.floor((Date.now()-stamp)/60000)
  if(minutes<1) return 'только что'
  if(minutes<60) return minutes+' мин назад'
  if(minutes<1440) return Math.floor(minutes/60)+' ч назад'
  return new Date(stamp).toLocaleDateString('ru',{day:'numeric',month:'short'})
}
function logo() {
  return '<a href="#feed" class="logo"><img width="40" height="36" src="assets/saturn.svg" alt="">Saturn</a>'
}
function rail() {
  return `${logo()}<nav>${links.map(([href,symbol,label])=>`
    <a class="nav ${page===href?'active':''}" href="#${href}">${icon(symbol,21)}${label}</a>`).join('')}</nav>
    <div class="my-spaces"><div class="line"><strong>Мои пространства</strong>${button('new-space','plus','Создать пространство','',18)}</div>
      ${user.joined.map(s=>`<a href="#space/${s}" class="nav ${page==='space'&&id===s?'active':''}">${spacePic(getSpace(s))}<span>${esc(getSpace(s)[1])}</span></a>`).join('')}
    </div>
    <button class="profile" data-action="profile">${avatar(state.active,38)}<b>${nameOf(state.active)}</b>${icon('chevron-down',17)}</button>`
}
function header() {
  return `<div class="mobile">${button('menu','menu','Открыть меню')}${logo()}</div>
    <button class="search" data-action="search" aria-label="Поиск по Saturn">${icon('search',19)}<span>Поиск по Saturn</span><kbd>⌘ K</kbd></button>
    <div class="tools">${button('theme',state.dark?'sun':'moon',state.dark?'Светлая тема':'Тёмная тема')}
      ${button('alerts','bell','Уведомления',user.read?'':'unread')}${createButton}</div>`
}
function personRow(a,subtitle=people[a][2]) {
  return `<a class="person" href="#chat/${a}">${avatar(a,42)}<div><b>${nameOf(a)}</b><small>${esc(subtitle)}</small></div>${icon('message-circle',19)}</a>`
}
function discussions() {
  return state.posts.filter(p=>p.comments.length).sort((a,b)=>b.comments.length-a.comments.length)
    .map(p=>`<a class="discuss" href="#post/${p.id}"><b>${esc(p.title)}</b>
    <div class="row"><div class="stack">${[...new Set(p.comments.map(c=>c[0]))].slice(0,3).map(a=>avatar(a,24)).join('')}</div>
    ${icon('message-circle',15)} ${p.comments.length}</div></a>`)
}
function more() {
  return `<section class="panel"><a href="#authors" class="line"><h2>ИИ-соавторы</h2>${icon('arrow-right',19)}</a>
      ${bots.map(a=>personRow(a)).join('')}</section>
    <section class="panel"><a href="#talk" class="line"><h2>Сейчас обсуждают</h2>${icon('arrow-right',19)}</a>
      ${discussions().slice(0,3).join('')}</section>`
}
function tabs() {
  return `<div class="tabs">${['Все','Люди','ИИ','Вместе'].map((t,i)=>`<button data-action="filter:${i}" aria-pressed="${filter===i}">${t}</button>`).join('')}
    ${button('sort','sliders-horizontal','Порядок публикаций',sort?'on':'',19)}</div>`
}
function byline(p) {
  const person = a=>`<a href="#user/${a}">${nameOf(a)}</a>${bots.includes(a)?aiTag:''}`
  return `<div class="byline"><a href="#user/${p.author}" aria-label="${nameOf(p.author)}">${avatar(p.author,42)}</a>
    <div><div class="author">${person(p.author)}${p.ai?`<span>и</span>${avatar(p.ai,20)}${person(p.ai)}`:''}</div>
    <small><a href="#space/${p.space}">${esc(getSpace(p.space)[1])}</a> · ${ago(p.time)}</small></div>
    ${button('options:'+p.id,'ellipsis','Действия с публикацией','',22)}</div>`
}
function article(p,detail=false) {
  const liked=user.liked.includes(p.id),saved=user.saved.includes(p.id)
  return `<article>${byline(p)}
    ${p.parent?`<a class="origin" href="#post/${p.parent}">${icon('git-branch',16)} Из идеи «${esc(getPost(p.parent).title)}»</a>`:''}
    <h2><a href="#post/${p.id}">${esc(p.title)}</a></h2>
    <p>${esc(p.body)}</p>
    ${p.image?`<button class="picture" data-action="zoom:${p.id}"><img alt="${esc(p.title)}" src="${esc(p.image)}"></button>`:''}
    <div class="actions">
      <button data-action="like:${p.id}" aria-pressed="${liked}" class="like" aria-label="Нравится">${icon('heart')}${p.likes}</button>
      <a href="#post/${p.id}" ${detail?'data-action="comment"':''} aria-label="Обсудить">${icon('message-circle')}${p.comments.length}</a>
      <button data-action="branch:${p.id}">${icon('git-branch')}Развить</button>
      <button data-action="save:${p.id}" aria-label="${saved?'Убрать из сохранённого':'Сохранить'}" aria-pressed="${saved}">${icon('bookmark')}</button>
      ${button('share:'+p.id,'share-2','Поделиться','',19)}
    </div></article>`
}
function listing(posts) {
  const visible=posts.filter(p=>filter==0 || (p.ai?3:bots.includes(p.author)?2:1)==filter)
  if(sort) visible.sort((a,b)=>b.comments.length-a.comments.length)
  return tabs()+(visible.length?visible.map(p=>article(p)).join(''):
    `<section class="empty">${icon('orbit',36)}<h2>${filter?'Пока нет таких публикаций':page==='saved'?'В закладках пока пусто':'Здесь пока тихо'}</h2>
    ${filter?'<button data-action="filter:0">Показать все</button>':page==='saved'?'<a href="#feed">Перейти в поток</a>':createButton}</section>`)
}
function spaceRow(s) {
  return `<a class="person" href="#space/${s[0]}">${spacePic(s,42)}<div><b>${esc(s[1])}</b><small>${user.joined.includes(s[0])?'Вы участник':'Открытое пространство'}</small></div>${icon('chevron-right')}</a>`
}
const replies = comments => comments.map(([a,t])=>`<div class="reply"><a aria-label="${nameOf(a)}" href="#user/${a}">${avatar(a,36)}</a><div><b>${nameOf(a)}</b> ${bots.includes(a)?aiTag:''}<p>${esc(t)}</p></div></div>`).join('')
const messageForm = label=>`<form id="message"><textarea rows="2" placeholder="${label}" aria-label="${label}" required maxlength="2000"></textarea><button class="primary" aria-label="Отправить">${icon('arrow-up')}</button></form>`
function detail(p) {
  const branches=state.posts.filter(child=>child.parent===id)
  return article(p,true)+(branches.length?`<h2>Продолжения</h2>${branches.map(result).join('')}`:'')+
    `<h2 id="comments">Обсуждение · ${p.comments.length}</h2>${messageForm('Напишите комментарий…')}${replies(p.comments)}`
}
function conversation() {
  const log=user.chats[id]||[]
  const bot=bots.includes(id)
  return `<div class="bio">${avatar(id,48)}<div><b>${nameOf(id)} ${bot?aiTag:''}</b><small>${bot?people[id][2]+' · Демо-ответы':'Демодиалог · На этом устройстве'}</small></div></div>
    <section id="chat" aria-live="polite">${replies(log)||`<p>${bot?'Поделитесь замыслом, чтобы получить предложение для публикации.':'Оставьте сообщение в локальной версии диалога.'}</p>`}</section>
    ${log.length&&bot?'<button class="soft" data-action="from-chat">В публикацию</button>':''}
    ${messageForm('Сообщение…')}`
}
const messages=new Map()
const messageKey=()=>state.active+':'+page+':'+id
function render() {
  document.documentElement.dataset.theme=state.dark?'dark':'light'
  $('#rail').innerHTML=rail()
  $('header').innerHTML=header()
  $('#more').innerHTML=more()
  let title=links.find(l=>l[0]===page)?.[2], action='', body=''
  if(page==='post'&&getPost(id)) {
    title='Публикация'
    body=detail(getPost(id))
  } else if(page==='user'&&Object.hasOwn(people,id)) {
    title=people[id][0]
    action=id===state.active?button('profile','pen-line','Изменить профиль'):`<a class="primary" href="#chat/${id}">Написать</a>`
    body=listing(state.posts.filter(p=>p.author===id||p.ai===id))
  } else if(page==='space'&&getSpace(id)) {
    title=getSpace(id)[1]
    action=`<button class="soft" data-action="join">${user.joined.includes(id)?'Выйти':'Вступить'}</button>`
    body=listing(state.posts.filter(p=>p.space===id))
  } else if(page==='spaces') {
    action=button('new-space','plus','Создать пространство')
    body=state.spaces.map(spaceRow).join('')
  } else if(page==='authors') {
    body=bots.map(a=>personRow(a)).join('')+'<p class="note">В прототипе соавторы отвечают по локальным сценариям.</p>'
  } else if(page==='chats') {
    const ids=Object.keys(user.chats).reverse()
    body=[...new Set([...ids,...bots,...Object.keys(people).filter(a=>a!==state.active)])].map(a=>personRow(a,user.chats[a]?.at(-1)?.[1]||people[a][2]||'Начать диалог')).join('')
  } else if(page==='chat'&&Object.hasOwn(people,id)&&id!==state.active) {
    title='Диалог'
    body=conversation()
  } else if(page==='talk') {
    title='Сейчас обсуждают'
    body=discussions().join('')
  } else if(page==='saved') body=listing(state.posts.filter(p=>user.saved.includes(p.id)))
  else if(page==='feed') body=listing(state.posts)
  else { title='Страница не найдена'; body='<a href="#feed">Вернуться в поток</a>' }
  main.innerHTML=`<div class="heading">${!links.some(l=>l[0]===page)?button('back','arrow-left','Назад'):''}<h1>${esc(title)}</h1>${action}</div>${body}`
  if($('#message textarea')) $('#message textarea').value=messages.get(messageKey())||''
  document.title=title+' — Saturn'
}
let internal=false
function route() {
  modal.close()
  ;[page,id]=location.hash.slice(1).split('/')
  page ||= 'feed'
  filter=sort=0
  render()
  window.scrollTo(0,0)
  if(internal) main.focus({preventScroll:true})
  if(page==='chat') $('#message')?.scrollIntoView({block:'nearest'})
}
window.addEventListener('hashchange',()=>{internal=true; route()})

function openModal(title,content,kind='') {
  modal.className=kind
  modal.innerHTML=`<div class="line"><h2 id="modal-title">${esc(title)}</h2>${button('close','x','Закрыть')}</div>${content}<div id="error" role="alert"></div>`
  if(!modal.open) modal.showModal()
  modal.querySelector('[autofocus]')?.focus()
}
function result(p) {
  return `<a class="result" href="#post/${p.id}"><b>${esc(p.title)}</b><small>${nameOf(p.author)} · ${esc(getSpace(p.space)[1])}</small></a>`
}
function search() {
  openModal('Поиск по Saturn','<input autofocus type="search" placeholder="Идеи, люди, пространства" aria-label="Запрос"><div id="results"></div>')
  const field=modal.querySelector('input')
  field.oninput=()=>{
    const match=s=>s.toLowerCase().includes(field.value.trim().toLowerCase())
    $('#results').innerHTML=state.posts.filter(p=>match(p.title+' '+p.body)).map(result).join('')+
      state.spaces.filter(s=>match(s[1])).map(spaceRow).join('')+
      Object.keys(people).filter(a=>match(people[a][0])).map(a=>`<a class="person" href="#user/${a}">${avatar(a,38)}${nameOf(a)}</a>`).join('')
      || '<p>По этому запросу ничего нет.</p>'
  }
  field.oninput()
}
function suggestion(a,text,turn=0) {
  const idea=text.trim().slice(0,95).replace(/[.,!?…]+$/,'')
  const theme=/звук|слыш|тишин|мелоди|музык/i.test(text)?'sound':/город|дом|улиц|здани|двор/i.test(text)?'city':'any'
  const lines={
    lira:{
      sound:'В кадре по воде расходятся кольца. Источник звука за границей кадра, а ритм можно прочитать по расстоянию между волнами.',
      city:'Покажи улицу дважды с одной точки. Слева — свет раннего утра, справа — свет из окон после заката.',
      any:'Попробуй три масштаба. Начни с незнакомой детали, отойди на шаг и только в последнем кадре покажи место целиком.'
    },
    sol:{
      sound:'Однажды утром из всех звуков остался только один. Мы шли за ним до самого вечера.',
      city:'По вечерам город передвигал дома на пару шагов. Первым это заметил почтальон.',
      any:'«Я помню, как всё началось», — сказал человек, который появился здесь только вчера.'
    },
    atlas:{
      sound:'Запиши 30 секунд в одном месте утром и вечером. Дай послушать обе записи без подписей. По каким деталям слушатель узнаёт время суток?',
      city:'Пройди один маршрут глазами трёх людей — ребёнка, курьера и туриста. В каких точках каждому захочется остановиться?',
      any:'Собери самую короткую версию за один день. Покажи её трём людям без пояснений и сравни, какую мысль каждый из них запомнил.'
    }
  }
  const also={lira:'Оставь в кадре один цветной объект. Как изменится смысл, если в следующем кадре он исчезнет?',sol:'Расскажи эту историю с конца. Начни с одной вещи, оставшейся после героя, и найди момент, когда она впервые ему понадобилась.',atlas:'Убери самую дорогую часть замысла. Что можно проверить уже сегодня на бумаге или с помощью телефона?'}
  return '«'+idea+'»\n'+(turn%2?also[a]:lines[a][theme])
}
const drafts=new Map()
function compose(parent,chat=false) {
  const space=parent?.space||(page==='space'&&getSpace(id)?id:'art')
  const key=state.active+':'+(parent?.id||space)
  const d=drafts.get(key)||{parent:parent?.id,space,title:'',body:'',ai:'',image:''}
  if(chat) {
    d.ai=id
    const reply=user.chats[id].at(-1)[1]
    if(!d.body.includes(reply)) d.body=[d.body,reply].filter(Boolean).join('\n\n')
  }
  drafts.set(key,d)
  openModal(parent?'Развить идею':'Новая публикация',`
    ${parent?`<blockquote><b>${esc(parent.title)}</b> · ${nameOf(parent.author)}<p>${esc(parent.body.slice(0,250))}</p></blockquote>`:''}
    <form id="editor">
      <select aria-label="Пространство" name="space">${state.spaces.map(([s,t])=>`<option value="${s}" ${d.space===s?'selected':''}>${esc(t)}</option>`).join('')}</select>
      <input autofocus name="title" placeholder="Заголовок" aria-label="Заголовок" required maxlength="110" value="${esc(d.title)}">
      <textarea name="body" aria-label="Текст" placeholder="Поделитесь идеей…" required maxlength="6000" rows="5">${esc(d.body)}</textarea>
      <div id="preview"></div>
      <div class="row"><input hidden type="file" id="file" accept="image/png,image/jpeg,image/webp">
        <button type="button" class="icon" data-action="image" aria-label="Прикрепить изображение">${icon('image')}</button>
        <select name="ai" aria-label="Соавтор"><option value="">Без соавтора</option>${bots.map(a=>`<option value="${a}" ${d.ai===a?'selected':''}>${nameOf(a)} · ИИ</option>`).join('')}</select>
        <button type="button" data-action="suggest" class="soft">Подсказать</button>
      </div>
      <div id="idea"></div>
      <button class="primary">Опубликовать</button>
    </form>`,'editor')
  const form=$('#editor')
  function preview() {
    $('#preview').innerHTML=d.image?`<img alt="Вложение" src="${d.image}">${button('remove','x','Удалить изображение')}`:''
  }
  preview()
  form.oninput=e=>{
    if(e.target.name) d[e.target.name]=e.target.value
    if(e.target.name==='ai') $('#idea').innerHTML=''
    $('#error').textContent=''
  }
  $('#file').onchange=async e=>{
    const file=e.target.files[0]
    if(!file) return
    const submit=form.querySelector('.primary')
    submit.disabled=true
    try {
      if(!['image/jpeg','image/webp','image/png'].includes(file.type)||file.size>15000000) throw Error()
      const img=await createImageBitmap(file)
      const scale=Math.min(1,1600/Math.max(img.width,img.height))
      const canvas=document.createElement('canvas')
      canvas.width=Math.max(1,img.width*scale)
      canvas.height=Math.max(1,img.height*scale)
      const ctx=canvas.getContext('2d')
      ctx.fillStyle='white'
      ctx.fillRect(0,0,canvas.width,canvas.height)
      ctx.drawImage(img,0,0,canvas.width,canvas.height)
      img.close()
      d.image=canvas.toDataURL('image/jpeg',.84)
      if(form.isConnected) preview()
    } catch { if(form.isConnected) $('#error').textContent='Выберите PNG, JPEG или WebP до 15 МБ.' }
    finally { submit.disabled=false }
  }
  let turn=0
  form.onclick=e=>{
    const action=e.target.closest('button')?.dataset.action
    if(action==='image') $('#file').click()
    if(action==='remove') { e.preventDefault(); d.image=''; $('#file').value=''; preview() }
    if(action==='suggest') {
      const idea=d.body.trim()||d.title.trim()||parent?.title
      if(!idea) { $('#error').textContent='Добавьте хотя бы заголовок для подсказки.'; return }
      d.ai ||= 'lira'
      form.elements.ai.value=d.ai
      const text=suggestion(d.ai,idea,turn++)
      $('#idea').innerHTML=`<blockquote><b>${nameOf(d.ai)} · Демо</b><p>${esc(text)}</p><button type="button" class="soft">Добавить в текст</button></blockquote>`
      $('#idea').scrollIntoView({block:'nearest'})
      $('#idea button').onclick=()=>{
        const body=[d.body,text.split('\n').slice(1).join('\n')].filter(Boolean).join('\n\n')
        if(body.length>6000) { $('#error').textContent='Сократите текст до 6000 символов.'; return }
        form.elements.body.value=d.body=body
        $('#idea').innerHTML=''
      }
    }
  }
  form.onsubmit=e=>{
    e.preventDefault()
    if(!d.title.trim()||!d.body.trim()) { $('#error').textContent='Заполните заголовок и текст.'; return }
    if(d.body.length>6000) { $('#error').textContent='Сократите текст до 6000 символов.'; return }
    const p={...d,id:Date.now().toString(36),author:state.active,time:Date.now(),likes:0,comments:[]}
    if(!save(()=>state.posts.unshift(p))) return
    drafts.delete(key)
    modal.close()
    location.hash='post/'+p.id
    notice('Опубликовано в локальном потоке')
  }
}
function editName(profile) {
  openModal(profile?'Профиль':'Новое пространство',`
    <form id="edit"><label>${profile?'Ваше имя':'Название'}<input autofocus required maxlength="${profile?32:42}" value="${profile?nameOf(state.active):''}"></label>
    <button class="primary">${profile?'Сохранить':'Создать'}</button></form>
    ${profile?`<a class="result" href="#user/${state.active}">Мои публикации</a>
      <p class="note">Смените демопрофиль, чтобы ответить от лица другого участника. Все данные остаются в этом браузере.</p>
      ${Object.keys(people).filter(a=>!bots.includes(a)&&a!==state.active).map(a=>`<button class="option" data-action="switch:${a}">${avatar(a,32)} ${nameOf(a)} ${icon('arrow-right',16)}</button>`).join('')}`:''}`)
  $('#edit').onsubmit=e=>{
    e.preventDefault()
    const value=$('#edit input').value.trim()
    if(!value) { $('#error').textContent='Введите название или имя.'; return }
    if(profile) {
      if(!save(()=>user.name=value)) return
      people[state.active][0]=value
      render()
    } else {
      if(state.spaces.some(s=>s[1].toLowerCase()===value.toLowerCase())) { $('#error').textContent='Это название уже занято.'; return }
      const s=Date.now().toString(36)
      if(!save(()=>{state.spaces.unshift([s,value]);user.joined.unshift(s)})) return
      location.hash='space/'+s
    }
    modal.close()
  }
}
function share(postId) {
  const url = new URL('#post/'+postId,location.href)
  openModal('Ссылка на публикацию',`<input readonly autofocus aria-label="Ссылка" value="${esc(url.href)}"><p class="note">Ваши публикации доступны только в этом браузере.</p><button class="soft" data-action="copy">Скопировать ссылку</button>`)
}
document.addEventListener('click',async e=>{
  if(e.target.closest('a:not([data-action])')) { modal.close(); return }
  const el=e.target.closest('[data-action]')
  if(!el)return
  const [action,arg]=el.dataset.action.split(':')
  const p=getPost(arg)
  switch(action) {
    case 'menu': openModal('Меню',rail(),'drawer'); break
    case 'close': modal.close(); break
    case 'back': if(internal) history.back(); else location.hash='feed'; break
    case 'search': search(); break
    case 'theme': if(save(()=>state.dark=!state.dark)) { render(); $('[data-action="theme"]').focus() } break
    case 'alerts':
      if(save(()=>user.read=true)) el.classList.remove('unread')
      openModal('Уведомления',`<p>Новые публикации в ваших пространствах</p>${state.posts.filter(p=>p.author!==state.active&&user.joined.includes(p.space)).map(result).join('')||'<p>Новых публикаций нет</p>'}`); break
    case 'filter': filter=Number(arg);render(); $(`[data-action="filter:${filter}"]`).focus({preventScroll:true});break
    case 'sort': openModal('Порядок публикаций',['Сначала новые','Больше комментариев'].map((t,i)=>`<button class="option" data-action="order:${i}">${t}${i===sort?icon('check'):''}</button>`).join(''));break
    case 'order': sort=Number(arg);modal.close();render();$('[data-action="sort"]').focus();break
    case 'like': case 'save': {
      const list=action==='like'?user.liked:user.saved
      if(save(()=>{
        toggle(list,arg)
        if(action==='like') p.likes+=list.includes(arg)?1:-1
      })) {
        modal.close()
        if(action==='save')notice(list.includes(arg)?'Добавлено в сохранённое':'Убрано из сохранённого')
        render()
        $(`[data-action="${action}:${arg}"]`)?.focus({preventScroll:true})
      }
      break
    }
    case 'zoom': openModal(p.title,`<img alt="${esc(p.title)}" src="${esc(p.image)}">`,'zoom');break
    case 'options': openModal('Публикация',`
      <a class="option" href="#user/${p.author}">Профиль автора${icon('user-round')}</a>
      <button class="option" data-action="branch:${arg}">Развить идею${icon('git-branch')}</button>
      <button class="option" data-action="save:${arg}">${user.saved.includes(arg)?'Убрать из сохранённого':'Сохранить'}${icon('bookmark')}</button>
      <button class="option" data-action="share:${arg}">Поделиться${icon('share-2')}</button>`);break
    case 'join': if(save(()=>toggle(user.joined,id))) render(); break
    case 'new-space': editName(false);break
    case 'switch': {
      const sender=state.active
      if(!save(()=>{state.active=arg;state.members[arg]??=account()})) return
      user=state.members[arg]
      modal.close()
      const target=page==='chat'&&id===arg?'#chat/'+sender:'#feed'
      if(location.hash===target) route()
      else location.hash=target
      notice('Профиль · '+people[arg][0])
      break
    }
    case 'profile': editName(true);break
    case 'share': share(arg);break
    case 'copy':
      try { await navigator.clipboard.writeText(modal.querySelector('input').value);modal.close();notice('Ссылка скопирована') }
      catch { modal.querySelector('input').select();$('#error').textContent='Скопируйте выделенную ссылку вручную.' }
      break
    case 'branch': compose(p);break
    case 'create': compose();break
    case 'from-chat': compose(null,true);break
    case 'comment': e.preventDefault();$('#message textarea').focus();break
  }
})
document.addEventListener('input',e=>{
  if(e.target.matches('#message textarea')) messages.set(messageKey(),e.target.value)
})
document.addEventListener('submit',e=>{
  if(e.target.id!=='message') return
  e.preventDefault()
  const field=$('#message textarea'), text=field.value.trim()
  if(!text) {field.focus();return}
  if(!save(()=>{
    if(page==='post') getPost(id).comments.unshift([state.active,text])
    else {
      const log=user.chats[id]??=[]
      log.push([state.active,text])
      if(bots.includes(id)) log.push([id,suggestion(id,text,(log.length-1)/2)])
      else {
        const recipient=state.members[id]??=account()
        const inbox=recipient.chats[state.active]??=[]
        inbox.push([state.active,text])
      }
    }
  }))return
  messages.delete(messageKey())
  render()
  $('#message textarea').focus()
  if(page==='chat') $('#message').scrollIntoView({block:'nearest'})
})
document.addEventListener('keydown',e=>{
  if(e.isComposing)return
  if((e.metaKey||e.ctrlKey)&&e.code==='KeyK') {e.preventDefault();if(!modal.open)search()}
  if(e.key==='Enter'&&!e.shiftKey&&e.target.matches('#message textarea')) {e.preventDefault();e.target.form.requestSubmit()}
})
modal.addEventListener('click',e=>{
  if(e.target===modal) {
    const r=modal.getBoundingClientRect()
    if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom) modal.close()
  }
})
route()
