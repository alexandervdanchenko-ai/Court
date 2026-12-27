from pathlib import Path
from PIL import Image, ImageDraw, ImageFont
import numpy as np
import hashlib, fitz, json, os
reference=Path(os.getenv("DESK_REFERENCE","../desk583"))
out=Path("proof")
sha=lambda p:hashlib.sha256(Path(p).read_bytes()).hexdigest()
font=lambda size,bold=True: ImageFont.truetype('courtmon/desk_fonts/IBMPlexSans_'+('700Bold' if bold else '400Regular')+'.ttf',size)
data=[]
for f in ['1','1.25','1.5']:
    assert Path('native-'+f+'.log').read_text().rstrip().endswith("PASS")
    for i in range(3):
        for width,height in ((1440,900),(1024,768),(800,600)):
            file=out/f'{i}-{width}-{float(f)}.png'
            im=Image.open(file)
            assert im.size==(int(width*float(f)),int(height*float(f)))
            data.append(dict(mode='ABC'[i],logical=[width,height],dpr=f,physical=im.size,sha256=sha(file)))
(out/'measurements.json').write_text(json.dumps(data,indent=2))
titles=['A   Реестр','B   Журнал изменений','C   По доверителям']
notes=['У реестра остались штатные счётчики и строка состояния. В компактном виде срок показан от ширины таблицы 1150 px.',
       'Дата и время в каждой строке. Сводка связана с идентификатором дела. При отсутствии карточки действия отключены.',
       'Указатель использует точное имя. На узком экране выбор доверителя переносится выше списка. Одна запись без доверителя.']
ink='#212C36'; accent='#354F70';muted='#4F5C67'
doc=fitz.open()
def start(t,sub):
    global im,d
    im=Image.new('RGB',(3000,1280),'white')
    d=ImageDraw.Draw(im)
    d.text((46,20),t,font=font(48),fill=accent)
    d.text((46,98),sub,font=font(32,False),fill=ink)
def paste(file,x,y,w,h):
    a=Image.open(file).convert('RGB')
    a.thumbnail((w,h),Image.Resampling.LANCZOS)
    im.paste(a,(x,y));d.rectangle((x-1,y-1,x+a.width,y+a.height),outline='#BAC6CE',width=2)
def finish(name):
    f=out/(name+'.png');im.save(f)
    page=doc.new_page(width=1500,height=640)
    page.insert_image(page.rect,filename=str(f))
for i,title in enumerate(titles):
    start(title+'    /    1440 × 900',notes[i])
    ref=reference/f'{i}-1440-0.png'; native=out/f'{i}-1440-1.0.png'
    for j,(label,file) in enumerate([('Утверждённая структура   ·   HTML до смены палитры',ref),('Кандидат   ·   Qt 6.8.3, Linux offscreen, 100 %',native)]):
        x=40+1480*j
        d.text((x,171),label,font=font(32),fill=accent)
        paste(file,x,236,1440,900)
    a,b=[np.array(Image.open(x).convert('RGB')).astype('int16') for x in [ref,native]]
    diff=np.abs(a-b)
    changed=np.max(diff,axis=2)>24
    pct=changed.mean()*100
    print(title,'delta>24',round(pct,2),'MAE',round(diff.mean(),2))
    Image.fromarray(np.where(changed[:,:,None],np.array([53,79,112]),np.array([244,246,248])).astype('uint8')).save(out/f'diff-{i}.png')
    d.text((46,1180),f'Изменено {pct:.1f} % пикселей при пороге 24/255 хотя бы по одному каналу RGB. Учтены цвет, шрифт, высота строк и положение элементов.',font=font(30,False),fill=muted)
    finish('pair-'+str(i))
for i,title in enumerate(titles):
    start(title+'    /    компактное окно','Слева 1024 × 768 при 125 %, справа 800 × 600 при 150 %. Подписи части команд на узком экране заменяют иконки с подсказками.')
    paste(out/f'{i}-1024-1.25.png',97,210,1280,960)
    paste(out/f'{i}-800-1.5.png',1600,210,1200,900)
    finish('sizes-'+str(i))
start('A   Панель разделов','Справа панель раскрыта. При ширине менее 1100 px открывается штатное меню разделов. Календарь не изменён.')
paste(out/'0-1440-1.0.png',40,216,1440,900);paste(out/'open-1.0.png',1520,216,1440,900)
finish('rail')
start('Проверка и границы кандидата','Qt 6.8.3 на Linux, рендер offscreen. Фактические размеры PNG проверены по заголовкам всех 27 файлов.')
for j,(left,right) in enumerate([
 ('Логическое окно','100 %                                 125 %                                 150 %'),
 ('1440 × 900','1440 × 900                         1800 × 1125                       2160 × 1350'),
 ('1024 × 768','1024 × 768                         1280 × 960                         1536 × 1152'),
 ('800 × 600','800 × 600                           1000 × 750                         1200 × 900'),
 ('Данные','200 синтетических дел, из них 192 вне архива и 178 отслеживаемых. В журнале 36 записей.'),
 ('Проверка','Ctrl+R передаёт одно выбранное дело, Ctrl+Shift+R передаёт все 178. Служба заменена тестовым объектом.'),
 ('Ограничения','Окно-стенд с CasesTab и ChangesTab. Системный DPI Windows, EXE, реальные сайты и база не проверялись.'),
 ('Основной вид','A при запуске кандидата. В меню «Ещё» доступны все 27 полей. Профиль цветов не создаётся.')]):
    y=210+93*j;d.text((50,y),left,font=font(33),fill=accent);d.text((620,y),right,font=font(32,False),fill=ink)
for n,(col,label) in enumerate([('#354F70','Действие'),('#E9F0F8','Выбор'),('#1B674D','Проверено'),('#824C09','Внимание'),('#A32B36','Сбой'),('#4F5C67','Нет данных')]):
    x=50+485*n;d.rectangle((x,1000,x+425,1058),fill=col)
    d.text((x,1080),label,font=font(32),fill=ink);d.text((x,1138),col,font=font(28,False),fill=muted)
finish('checks')
doc.save("CourtMonitor-Qt-ABC.pdf",deflate=True,garbage=4)
book=fitz.open('CourtMonitor-Qt-ABC.pdf')
assert len(book)==8
mont=Image.new('RGB',(1200,1040),'#d4dce2')
for i,page in enumerate(book):
    pix=page.get_pixmap(matrix=fitz.Matrix(.395,.395))
    mont.paste(Image.frombytes('RGB',(pix.width,pix.height),pix.samples),(i%2*600,i//2*260))
mont.save(out/'mont.png')
