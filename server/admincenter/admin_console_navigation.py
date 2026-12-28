"""Dormant navigation projection; not authentication or a mutation route."""
from dataclasses import dataclass
from html import escape

DOMAINS=('infrastructure','product','website')
TITLES=('Сервер','CourtMonitor','Сайт')
STATES=('verified','attention','unavailable','unknown')
LABELS={'verified':'Подтверждено','attention':'Требуется внимание','unavailable':'Недоступно','unknown':'Нет подтверждённых данных','stale':'Данные устарели','locked':'Нет доступа к разделу'}
ACTIONS=(('Резервная копия','Проверка восстановления'),('Выпуск обновления','Лицензии','Платежи'),('Черновик','Предпросмотр','Публикация','Возврат версии'))
MAX_AGE=300

@dataclass(frozen=True, repr=False)
class ReadGrant:
    domain: str
    operator_binding: str
    mfa_verified: bool
    expires_at: int

@dataclass(frozen=True, repr=False)
class Observation:
    domain: str
    state: str
    observed_at: int


def navigation(*,enabled=False, operator_binding=None, grants=(), observations=(), now=None):
    # Trusted domain adapters establish authentication and each read permission before construction.
    if enabled is not True: return None
    if type(now) is not int or now<0 or type(operator_binding) is not str or not 1<=len(operator_binding)<=128: return None
    if type(grants) is not tuple or len(grants)>3 or type(observations) is not tuple or len(observations)>3: return None
    allowed=set(); seen=set()
    for g in grants:
        if type(g) is not ReadGrant or type(g.domain) is not str or g.domain not in DOMAINS or g.domain in seen: return None
        seen.add(g.domain)
        if type(g.operator_binding) is not str or g.operator_binding!=operator_binding or g.mfa_verified is not True or type(g.expires_at) is not int: continue
        if g.expires_at>now: allowed.add(g.domain)
    if not allowed: return None
    states={}; seen=set()
    for o in observations:
        if type(o) is not Observation or type(o.domain) is not str or o.domain not in DOMAINS or o.domain in seen: return None
        seen.add(o.domain)
        if o.domain not in allowed: continue
        if type(o.state) is not str or o.state not in STATES or type(o.observed_at) is not int or not 0<=o.observed_at<=now: continue
        states[o.domain]=o.state if now-o.observed_at<=MAX_AGE else 'stale'
    return tuple((d,t,states.get(d,'unknown') if d in allowed else 'locked',a if d in allowed else ()) for d,t,a in zip(DOMAINS,TITLES,ACTIONS))


def render_navigation(**kwargs):
    rows=navigation(**kwargs)
    if rows is None: return None
    html=['<main lang="ru"><h1>Панель управления CourtMonitor</h1><p>Просмотр. Операции изменения пока не подключены.</p><nav aria-label="Разделы">']
    for d,t,state,_ in rows:
        html.append('<a href="#console-'+escape(d)+'">'+escape(t)+'</a>')
    html.append('</nav>')
    for d,t,state,actions in rows:
        html.append('<section id="console-'+escape(d)+'"><h2>'+escape(t)+'</h2><p>'+escape(LABELS[state])+'</p>')
        for a in actions: html.append('<button type="button" disabled>'+escape(a)+'</button>')
        html.append('</section>')
    html.append('</main>')
    return ''.join(html)
