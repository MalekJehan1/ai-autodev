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
print('PASS: serial execution, failure pause, next cycle, duplicate prevention, completion')
