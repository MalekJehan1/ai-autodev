import json
import sys
import types
from pathlib import Path

pkg=types.ModuleType('checks'); pkg.__path__=[]; sys.modules['checks']=pkg
llm=types.ModuleType('checks.llm'); llm.CONFIG={'limits':{'max_agent_iterations':3}}; sys.modules['checks.llm']=llm
tools=types.ModuleType('checks.tools'); tools.__path__=[]; sys.modules['checks.tools']=tools
sb=types.ModuleType('checks.tools.sandbox'); sb.Sandbox=lambda *a,**k: object(); sb.TOOLS_SCHEMA=[]
executed=[]
sb.execute_tool=lambda sandbox,name,args: executed.append(name) or 'DONE:finished'
sys.modules['checks.tools.sandbox']=sb
rules=types.ModuleType('checks.rules'); rules.SHARED_INFRA_RULE='REGRA'; sys.modules['checks.rules']=rules
history=[]
def chat(model,messages,**kwargs):
    if not history:
        args='{"path":"broken"'; name='write_file'
    else:
        assert any('argumentos invalidos' in m.get('content','') for m in messages)
        args='{"summary":"finished"}'; name='done'
    history.append(name)
    return types.SimpleNamespace(tool_calls=[types.SimpleNamespace(id=str(len(history)),function=types.SimpleNamespace(name=name,arguments=args))])
llm.chat=chat; llm.msg_to_dict=lambda msg:{'role':'assistant','content':''}
module=types.ModuleType('checks.openrouter_backend')
exec(compile((Path(__file__).resolve().parents[1] / 'app' / 'openrouter_backend.py').read_text(encoding='utf-8'),'backend.py','exec'),module.__dict__)
assert module.tool_agent_run('free','coder','.','task',print)=='finished'
assert executed==['done']
print('PASS: malformed tool rejected without execution, model feedback, corrected call succeeds')

# Reviewer: content=None do router gratuito e repetido e depois vira erro tratavel.
calls=[]
def empty_chat(model,messages,**kwargs):
    calls.append(1)
    return types.SimpleNamespace(content=None if len(calls)<3 else '{"approved": true}')
module.chat=empty_chat
assert module.tool_agent_run('free','reviewer','.','review',print)=='{"approved": true}'
calls.clear(); module.chat=lambda *a,**k: calls.append(1) or types.SimpleNamespace(content=None)
try:
    module.tool_agent_run('free','reviewer','.','review',print); raise AssertionError('deveria falhar')
except RuntimeError:
    assert len(calls)==3
print('PASS: empty reviewer content retried then raised as RuntimeError')
