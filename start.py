"""Sentinel desk. One process per edition, loopback only; received images stay on this device."""
from localweb import *
import atexit,hashlib,subprocess,socket,urllib.request
from datetime import timedelta
from collections import Counter
write_lock=threading.RLock()
workers={}
NAMES=['客流预警','车辆穿行','倒地观察','近身交互','异常聚集','物品复核','图片溯源','遮面与包裹','语义查图']
MODULES={f'{i:02}':name for i,name in enumerate(NAMES,1)}
STATUSES=['待复核','已确认','误报','已处置']
FULL=ID=='00'
def init():
    with db() as c:
        c.executescript('''
        create table if not exists events(id integer primary key, day text, ts text, kind text, camera text, title text, note text, status text, image blob, digest text unique, demo int);
        create table if not exists actions(id integer primary key, event_id int, ts text, operator text, status text, memo text);
        create index if not exists event_date on events(day,demo);
        create index if not exists action_id on actions(event_id);
        create table if not exists reports(day text,demo int,ts text,content text,primary key(day,demo));
        ''')
def report(c,day,demo):
    rows=c.execute('select status,kind,camera from events where day=? and demo=?',(day,demo)).fetchall()
    states=dict(Counter(r['status'] for r in rows))
    content=dict(total=len(rows),states={s:states.get(s,0) for s in STATUSES},by_kind=dict(Counter(r['kind'] for r in rows)),by_camera=dict(Counter(r['camera'] for r in rows)),updated=stamp(),day=day,demo=demo)
    c.execute('insert or replace into reports values (?,?,?,?)',(day,demo,stamp(),json.dumps(content,ensure_ascii=False)))
    return content
def add(c,d,raw,demo=0,ts=None):
    kind=d['module']
    if kind not in MODULES:raise ValueError('来源题号无效')
    camera=d['camera']
    if camera not in list('ABCD'):raise ValueError('请选择 A–D 模拟点位')
    title=str(d['title']).strip()[:70];note=str(d['note']).strip()[:500]
    if not title:raise ValueError('请填写提示标题')
    ts=ts or stamp();day=ts[:10]
    digest=hashlib.sha256(raw+json.dumps([demo,kind,camera,title,note,day]).encode()).hexdigest()
    existing=c.execute('select id from events where digest=?',(digest,)).fetchone()
    if existing:return {'id':existing[0],'duplicate':True}
    cursor=c.execute('insert into events(day,ts,kind,camera,title,note,status,image,digest,demo) values(?,?,?,?,?,?,?,?,?,?)',(day,ts,kind,camera,title,note,STATUSES[0],raw,digest,demo))
    event=cursor.lastrowid
    c.execute('insert into actions(event_id,ts,operator,status,memo) values(?,?,?,?,?)',(event,ts,'模拟数据' if demo else '本机接收',STATUSES[0],MODULES[kind]+' · 图片已附'))
    report(c,day,demo)
    return {'id':event,'duplicate':False}
def action(c,d,ts=None):
    ident=int(d['id']);who=str(d['operator']).strip()[:30];memo=str(d['memo']).strip()[:320];status=d['status']
    if not who or not memo:raise ValueError('请填写值班代号和复核依据')
    event=c.execute('select * from events where id=?',(ident,)).fetchone()
    if not event:raise ValueError('记录不存在')
    old=event['status']
    if d.get('expected')!=old:raise ValueError('状态已更新，请刷新后再核对')
    allowed={'待复核':['已确认','误报'],'已确认':['已处置','误报','待复核'],'误报':['待复核'],'已处置':['待复核']}
    if status not in allowed[old]:raise ValueError('请按顺序复核，处置前需先确认')
    c.execute('update events set status=? where id=?',(status,ident))
    c.execute('insert into actions(event_id,ts,operator,status,memo) values(?,?,?,?,?)',(ident,ts or stamp(),who,status,memo))
    report(c,event['day'],event['demo'])
    return {'id':ident}
def seed(c,day):
    # Explicitly separated demonstration data; seeds never enter the imported queue.
    if c.execute('select 1 from events where day=? and demo=1',(day,)).fetchone():return
    titles=['东门区域密度接近阈值','步行区出现车辆候选','持续平卧姿态待核对','连续快速交互待复核','广场入口人数短时上升','长条物体局部核对','物品外观检索线索','大件包裹候选','中文检索结果待核对']
    now=datetime.now()
    for i in [8,9,7,6,4,3,2,5,1]:
        raw=next((BASE/'demo').glob(str(i)+'.*')).read_bytes()
        ts=max(datetime.combine(now.date(),datetime.min.time()),now-timedelta(minutes=i*7)).isoformat(timespec='seconds')
        eid=add(c,{'module':f'{i:02}','camera':'ABCDCBADD'[i-1],'title':titles[i-1],'note':'模拟提示 · AI 合成配图，仅示范复核流程，不是模型推理结果。'},raw,1,ts)['id']
        old=STATUSES[0]
        for status in {9:['已确认','已处置'],8:['误报'],7:['已确认'],6:['误报'],4:['已确认','已处置']}.get(i,[]):
            action(c,dict(id=eid,status=status,operator='演示席',memo={'已确认':'查看了模拟证据，保留线索。','已处置':'演示值班记录已归档。','误报':'核对示例后排除。'}[status],expected=old),ts)
            old=status
def dataset(day,demo):
    datetime.strptime(day,'%Y-%m-%d')
    if demo not in (0,1):raise ValueError('数据源错误')
    with write_lock,db() as c:
        c.execute('BEGIN IMMEDIATE')
        if demo and day==stamp()[:10]:seed(c,day)
        out=[dict(x) for x in c.execute('select id,day,ts,kind,camera,title,note,status,demo from events where day=? and demo=? order by ts desc,id desc',(day,demo))]
        events={x['id']:x for x in out}
        for x in out:x['history']=[]
        for x in c.execute('select a.* from actions a join events e on a.event_id=e.id where e.day=? and e.demo=? order by a.id',(day,demo)):
            events[x['event_id']]['history'].append(dict(x))
        saved=c.execute('select content from reports where day=? and demo=?',(day,demo)).fetchone()
        return dict(rows=out,report=json.loads(saved[0]) if saved else report(c,day,demo))
# Windows job closes local children when exiting the parent, including the 08 inference worker.
job=None
def job_start():
    global job
    if os.name!='nt':return
    import ctypes as ct
    from ctypes import wintypes as wt
    k=ct.WinDLL('kernel32',use_last_error=True)
    k.CreateJobObjectW.restype=wt.HANDLE
    h=wt.HANDLE(k.CreateJobObjectW(None,None))
    # JOBOBJECT_EXTENDED_LIMIT_INFORMATION: LimitFlags at offset 16 on Win64.
    buf=ct.create_string_buffer(144 if ct.sizeof(ct.c_void_p)==8 else 112)
    ct.c_uint32.from_buffer(buf,16).value=0x2000
    if h and k.SetInformationJobObject(h,9,ct.byref(buf),ct.sizeof(buf)):job=(k,h,wt)
def stop_workers():
    for proc in list(workers.values()):
        if proc.poll() is None:proc.terminate()
    if job:job[0].CloseHandle(job[1])
    for proc in list(workers.values()):
        try:proc.wait(4)
        except subprocess.TimeoutExpired:proc.kill()
def current(k):
    port=19000+int(k)
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=.2):pass
    except OSError:return 'off'
    try:
        op=urllib.request.build_opener(urllib.request.ProxyHandler({}))
        check='/api/info' if k in ('02','03','04','05','06') else '/'
        with op.open('http://127.0.0.1:'+str(port)+check,timeout=2) as response:
            content=response.read(6000).decode('utf8','ignore')
        good=({'01':'江岸客流预警','07':'拾光','08':'视觉辅助复核','09':'视寻 AI'}[k] in content) if check=='/' else json.loads(content)['id']==k
        return 'ready' if good else 'other'
    except Exception:return 'starting'
mod_lock=threading.Lock()
def launch(k):
    if not FULL or k not in MODULES:raise ValueError('此版本未启用模块')
    folder=BASE/'modules'/k
    with mod_lock:
        proc=workers.get(k)
        if proc is None or proc.poll() is not None:
            s=current(k)
            if s=='ready':return {'state':'ready','owned':False}
            if s!='off':raise ValueError('端口被占用或服务尚未就绪，请先检查本机已开的窗口')
            args={'01':['server.py'],'08':['app/server.py','--no-browser']}.get(k,['start.py','--no-browser'])
            if not (folder/args[0]).is_file():raise ValueError('缺少 '+k+' 模块，请完整解压综合包')
            env=os.environ.copy()
            for key in ('SENTINEL_TEST_PORT','SENTINEL_TEST_DATA','SENTINEL_PORT','JA08_PORT','S07_PORT','SHIXUN_PORT'):env.pop(key,None)
            env.update(PYTHONNOUSERSITE='1',PYTHONDONTWRITEBYTECODE='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1')
            with (DATA/f'module-{k}.log').open('ab') as log:
                proc=subprocess.Popen([str(folder/'runtime/python.exe'),'-s','-B','-X','utf8',*args],cwd=folder,env=env,stdout=log,stderr=log,creationflags=getattr(subprocess,'CREATE_NO_WINDOW',0))
            workers[k]=proc
            if job:job[0].AssignProcessToJobObject(job[1],job[2].HANDLE(int(proc._handle)))
    for _ in range(260):
        if proc.poll() is not None:raise ValueError('服务未启动，请检查 local/module-'+k+'.log')
        if current(k)=='ready':return {'state':'ready','owned':True}
        time.sleep(.25)
    raise ValueError('加载超时，请稍后重试，日志在 local 目录。')
def api(path,d):
    if d is None:
        if path=='/api/info':return dict(**CFG,modules=MODULES,day=stamp()[:10],full=FULL)
        if path.startswith('/api/photo/'):
            with db() as c:
                row=c.execute('select image from events where id=?',(int(path.split('/')[-1]),)).fetchone()
                if not row:raise ValueError('无截图')
                return row[0]
    elif path=='/api/open':return launch(d['module'])
    elif path=='/api/data':return dataset(str(d['day']),int(d['demo']))
    elif path=='/api/new':
        raw=picture(d['image'])
        with write_lock,db() as c:
            c.execute('BEGIN IMMEDIATE')
            return add(c,d,raw)
    elif path=='/api/review':
        with write_lock,db() as c:
            c.execute('BEGIN IMMEDIATE')
            return action(c,d)
    raise ValueError('未知操作')
if __name__=='__main__':
    if '--edition' in sys.argv:
        print('edition='+ID+' modules='+str(len(MODULES) if FULL else 0)+' desk=on')
        sys.exit(0)
    init()
    if FULL:job_start();atexit.register(stop_workers)
    serve(api)
