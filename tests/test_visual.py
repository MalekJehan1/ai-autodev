"""Visual stage with fake pictures and fake models."""
import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import agents, routing, visual
from app.cli_backend import json_with
from app.issues import GitHub
from app.orchestrator import git

assert json_with('eu {"x":1} fim {"views": []} ok {"y":2}', 'views') == {'views': []}
assert routing.difficulty({'difficulty': 'visual'}) == 'visual'
assert routing.routes({'routing': {'profiles': {'hard': [1]}}}, 'coder', 'visual') == [1]

ok = {'nome': 'Fachada Dia', 'vista': '-28.26, -52.40, 2', 'alvo': '-28.261,-52.401,10'}
assert [v['nome'] for v in visual.valid_views([ok, ok], 4)] == ['fachada-dia', 'fachada-dia-b']
for bad in ({**ok, 'vista': '1,2"; rm -rf /'}, {**ok, 'hora': '99:00'}, 'x', {}): assert not visual.valid_views([bad], 4)
assert visual.valid_views('nada', 4) == [] and visual.valid_views([{**ok, 'clima': '&x'}], 4)[0]['clima'] == ''

A = 'https://github.com/user-attachments/assets/ab-12'
assert visual.image_urls(f'![a]({A}) <img src="{A}"> https://mal.com/x.png https://github.com.mal.com/user-attachments/assets/1') == [A]

PNG = b'\x89PNG123'
with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
    tmp = Path(tmp); repo = tmp / 'ws'; repo.mkdir()
    run = lambda *a: git(list(a), str(repo))
    run('init', '-q'); run('config', 'user.name', 't'); run('config', 'user.email', 't@t')
    (repo / 'src').mkdir(); (repo / 'src/a.ts').write_text('1'); run('add', '-A'); run('commit', '-qm', 'i')
    (repo / 'src/a.ts').write_text('2')
    refs = visual.fetch_references(A + ' https://github.com/user-attachments/assets/2', str(tmp / 'r'), lambda l: None,
                                   lambda url, t: PNG if url == A else b'<html>')
    assert [os.path.basename(r) for r in refs] == ['referencia-1.png']

    cfg = {'visual': {'command': 'x {requests} {out}', 'paths': ['src/'], 'max_rounds': 3}}
    calls = []
    def job(**k):
        return SimpleNamespace(cfg=k.get('cfg', cfg), dir=str(repo), id='j', issue=5, instruction='pedido', context='pedido',
                               log=lambda l: None, _check_cancel=lambda: None, remember_backends=lambda: None,
                               sandbox=SimpleNamespace(run=shoot, used={'claude'}))
    def shoot(command, timeout):
        folder = Path(command.split('"')[3]); views = json.loads(Path(command.split('"')[1]).read_text(encoding='utf-8'))
        calls.append(views)
        for v in views: (folder / f"{v['nome']}.png").write_bytes(PNG)
        (folder / 'vistas.json').write_text(json.dumps([{**v, 'png': str(folder / f"{v['nome']}.png"), 'erro': None, 'avisos': []} for v in views]))
        return 'exit_code=0'
    # Photos kept on this PC reach the coder and the judge, inside .git only.
    (tmp / 'ref/issue-5').mkdir(parents=True); (tmp / 'ref/issue-5/a.png').write_bytes(PNG); (tmp / 'ref/issue-5/x.txt').write_text('x')
    with patch.object(visual, 'LOCAL_REFERENCES', str(tmp / 'ref')):
        assert 'local-a.png' in visual.brief(job()) and 'x.txt' not in visual.brief(job())
        assert visual.brief(job(cfg={})) == '' and len(visual.references(job())) == 1
        assert (repo / '.git/autodev-visual/referencias/local-a.png').exists()
    assert visual.brief(job()) == ''

    fixes = []
    def go(verdicts, views=(ok,), **k):
        calls.clear(); fixes.clear()
        with patch.object(agents, 'visual_plan', return_value={'views': list(views), 'reason': 'so som'}), \
             patch.object(agents, 'visual_review', side_effect=verdicts), patch.object(visual, 'GALLERY', str(tmp / 'g')), \
             patch.object(agents, 'code_task', lambda t, s, c: fixes.append(t)):
            return visual.run(job(**k), 'diff', 'HEAD', git)
    good = {'approved': True, 'looks': 'bonito', 'problems': []}
    bad = lambda serious=False: {'approved': False, 'problems': [{'view': 'fachada-dia', 'what': 'porta <torta>', 'serious': serious}]}

    assert go([], cfg={}) is None  # project without the stage
    assert go([], cfg={'visual': {**cfg['visual'], 'paths': ['docs/']}}) is None  # nothing on screen changed
    assert go([], cfg={'visual': {**cfg['visual'], 'requires': 'nao-existe'}}) is None
    assert go([], views=())['status'] == 'sem prints' and not calls
    r = go([bad(True), good]); assert r['status'] == 'aprovado' and r['rounds'] == 2 and fixes[0]['difficulty'] == 'visual'
    page = (tmp / 'g/issue-5/index.html').read_text(encoding='utf-8')
    assert 'porta &lt;torta&gt;' in page and (tmp / 'g/issue-5/r2-fachada-dia.png').exists()
    # Small leftovers are reported, serious ones stop the job.
    r = go([bad()] * 3); assert r['status'] == 'com ressalvas' and r['problems'] and len(fixes) == 2
    try: go([bad(True)] * 3); raise SystemExit('deveria falhar')
    except RuntimeError as e: assert 'visual nao aprovado' in str(e)
    # Blocked angle: moves the camera, does not touch the code.
    r = go([{'approved': False, 'problems': [], 'better_views': [{**ok, 'nome': 'fachada-dia', 'vista': '-28.27,-52.41,3'}]}, good])
    assert not fixes and calls[1][0]['vista'] == '-28.27,-52.41,3' and r['status'] == 'aprovado'
    text = GitHub._visual(r); assert '?vista=-28.27' in text and 'Não havia foto' in text and GitHub._visual(None) == ''
    assert not subprocess.run(['git', 'status', '--porcelain', '-uall'], cwd=repo, capture_output=True, text=True).stdout.count('png')
print('PASS: views, references, fixing rounds, serious defects, blocked angles, gallery, comment')
