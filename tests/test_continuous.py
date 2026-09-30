import importlib.util
from contextlib import closing
import sqlite3
import tempfile
from pathlib import Path

spec=importlib.util.spec_from_file_location('native_controller',Path(__file__).resolve().parents[1] / 'app' / 'continuous.py')
module=importlib.util.module_from_spec(spec); spec.loader.exec_module(module)
with tempfile.TemporaryDirectory() as tmp:
    module.BASE=Path(tmp); (module.BASE/'data').mkdir()
    with closing(sqlite3.connect(module.BASE/'data/jobs.db')) as db:
        db.execute('CREATE TABLE jobs (id TEXT,result TEXT)')
        db.execute('INSERT INTO jobs VALUES (?,?)',('anchor','{"tasks":0}'))
        db.execute('INSERT INTO jobs VALUES (?,?)',('next','{"tasks":0,"summaries":[],"no_tasks_planned":true}'))
        db.commit()
    cfg={'anchor_job_id':'anchor','repo':'repo','instruction':'next tasks'}
    jobs=[{'id':'anchor','repo':'repo','created':1,'status':'running'}]
    calls=[]
    def api(path,payload=None):
        if payload:
            calls.append(payload); return {'job_id':'next'}
        return jobs
    state={}; module.tick(cfg,state,api); assert not calls
    jobs[0]['status']='failed'; module.tick(cfg,state,api); assert state['status']=='blocked'; assert not calls
    state={}; jobs[0]['status']='done'; module.tick(cfg,state,api); assert len(calls)==1 and state['job_id']=='next'
    jobs.append({'id':'next','repo':'repo','created':2,'status':'running'})
    module.tick(cfg,state,api); assert len(calls)==1
    recovered={}; module.tick(cfg,recovered,api); assert len(calls)==1
    jobs[1]['status']='done'; module.tick(cfg,state,api); assert state['status']=='complete' and len(calls)==1
    # A persisted blocked status must not prevent observing successful recovery.
    state={'status':'blocked','job_id':'anchor','error':'old parser error'}
    jobs.pop()
    module.tick(cfg,state,api); assert state['status']=='working' and state['error'] is None
    # Transient failures wait, then resume only a job that reached review.
    jobs[0]['status']='failed'; jobs[0]['error']='timeout'
    state={'job_id':'anchor'}
    module.tick(cfg,state,api); assert state['status']=='retry_wait'
    state['retries']['anchor']['after']=1
    def retry_api(path,payload=None):
        if path.endswith('/logs'): return [{'line':'--- FASE 4: REVISAO ---'}]
        if path.endswith('/resume'): return {'status':'queued'}
        return jobs
    module.tick(cfg,state,retry_api); assert state['status']=='working' and state['retries']['anchor']['count']==1
    # Exhausted fix attempts are retried (next providers) instead of blocking at once.
    jobs[0]['status']='failed'; jobs[0]['error']='testes nao passaram apos 5 tentativas'
    state={'job_id':'anchor'}
    module.tick(cfg,state,api); assert state['status']=='retry_wait'
    # Notifications only on transitions and finished cycles.
    sent=[]
    send=lambda title,msg,prio,tags: sent.append((title,prio))
    module.announce({'status':'working','job_id':'a'},{'status':'blocked','job_id':'a','error':'x'},send)
    assert sent[-1]==('AutoDev parado','high')
    module.announce({'status':'blocked','job_id':'a'},{'status':'blocked','job_id':'a'},send); assert len(sent)==1
    module.announce({'status':'working','job_id':'a'},{'status':'working','job_id':'b'},send)
    assert sent[-1][0]=='AutoDev: ciclo concluido'
    module.announce({'status':'working','job_id':'b'},{'status':'complete','job_id':'b'},send)
    assert sent[-1][0]=='AutoDev sem trabalho'
    # Workspace cleanup keeps the current, running and recent jobs.
    day=86400; now=100*day
    for j in ('old_done','new_done','old_failed','cur','run'):
        (module.BASE/'workspace'/j/'.git').mkdir(parents=True)
        ro=module.BASE/'workspace'/j/'.git'/'obj'; ro.write_text('x'); ro.chmod(0o444)
    wjobs=[{'id':'old_done','status':'done','created':0,'updated':now-3*day},
           {'id':'new_done','status':'done','created':0,'updated':now-1*day},
           {'id':'old_failed','status':'failed','created':0,'updated':now-3*day},
           {'id':'cur','status':'done','created':0,'updated':0},
           {'id':'run','status':'running','created':0,'updated':0},
           {'id':'gone','status':'done','created':0,'updated':0}]
    assert module.cleanup_workspaces({},wjobs,'cur',now)==['old_done']
    assert sorted(x.name for x in (module.BASE/'workspace').iterdir())==['cur','new_done','old_failed','run']
    # Fresh install: no history for the repo starts the first cycle instead of blocking.
    fresh=[]
    def fresh_api(path,payload=None):
        if payload: fresh.append(payload); return {'job_id':'first'}
        return []
    state={}; module.tick(cfg,state,fresh_api); assert state['job_id']=='first' and len(fresh)==1
    # Reboot: an interrupted job is resumed automatically, not left blocked.
    jobs[:]=[{'id':'anchor','repo':'repo','created':1,'status':'interrupted','error':'Servidor reiniciado; workspace preservado.'}]
    state={'job_id':'anchor'}
    module.tick(cfg,state,api); assert state['status']=='retry_wait'
    state['retries']['anchor']['after']=1
    module.tick(cfg,state,retry_api); assert state['status']=='working'
    # Manual cancel skips to a new cycle instead of blocking.
    calls.clear()
    jobs[:]=[{'id':'anchor','repo':'repo','created':1,'status':'cancelled'}]
    state={'job_id':'anchor'}; module.tick(cfg,state,api)
    assert state['status']=='working' and state['job_id']=='next' and len(calls)==1
print('PASS: serial execution, failure pause, next cycle, duplicate prevention, completion, notify, cleanup')
