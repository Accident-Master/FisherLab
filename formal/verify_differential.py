"""Clean build, axiom audit and executable comparison. Run with the project's Python."""
from pathlib import Path
import hashlib,json,subprocess,re,random,os,sys,time
ROOT=Path(__file__).resolve().parent
OUT=ROOT/'audit'
sys.path.insert(0,str(ROOT.parent/'engine'))
from wfl_engine.fisherlab.policy import SERVICE_DESK_HELP_AST,BUILTIN_MECHANISMS,base_channel_probs
from wfl_engine.fisherlab.events import _aggregate_mechanisms
exe=ROOT/'.lake/build/bin/fisherlab_eval.exe'
import shutil
T=Path(shutil.which("lake") or ROOT/".toolchain/bin/lake.exe").parent
OUT.mkdir(exist_ok=True,parents=True)
env={k:os.environ[k] for k in ['SYSTEMROOT','WINDIR','TEMP','TMP','USERPROFILE','ELAN_HOME','HOME','LOCALAPPDATA'] if k in os.environ}
env['PATH']=str(T)+os.pathsep+os.environ['PATH']
def run(args,stdin=None):
 p=subprocess.run(args,input=stdin,capture_output=True,cwd=ROOT,env=env,timeout=180)
 text=(p.stdout+p.stderr).decode('utf8')
 if p.returncode:raise RuntimeError(text[-1500:])
 return text
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def check(x,msg):
 if not x:raise RuntimeError(str(msg))
def audit():
 if '--clean' in sys.argv:run([T/'lake.exe','clean'])
 log=run([T/'lake.exe','build'])
 (OUT/'build.log').write_text(log,encoding='utf8')
 proof=run([T/'lake.exe','env','lean','FisherLab/Tests.lean'])
 (OUT/'axioms.log').write_text(proof,encoding='utf8')
 names=re.findall(r'#print axioms (\S+)',(ROOT/'FisherLab/Tests.lean').read_text(encoding='utf8'))
 thms=[]
 for name in names:
    m=re.search("'"+re.escape(name)+r"' (?:does not depend on any axioms|depends on axioms:\s*\[(.*?)\])",proof,re.S)
    check(m,name)
    ax=[x.strip() for x in (m.group(1) or '').split(',') if x.strip()]
    check(set(ax)<={'propext','Classical.choice','Quot.sound'},ax)
    thms.append(dict(name=name,axioms=ax))
 check(len(set(names))>=35,len(names))
 files=list(ROOT.glob('*.lean'))+list((ROOT/'FisherLab').glob('*.lean'))+[ROOT/'lakefile.toml',ROOT/'lean-toolchain',Path(__file__)]
 for p in files:
    if p.suffix=='.lean':
        src=re.sub(r'/-.*?-/|--[^\n]*','',p.read_text(encoding='utf8'),flags=re.S)
        check(not re.search(r'\b(sorry|admit|axiom|unsafe|native_decide)\b',src),p)
 version=run([T/'lean.exe','--version']).strip()
 check('4.37.1' in version,'wrong compiler')
 return dict(theorems=thms,compiler=version,build_exit_code=0,axioms_ok=True,executable_sha256=digest(exe),source_hashes={p.relative_to(ROOT).as_posix():digest(p) for p in files})
def equal(a,b):
 return json.dumps(a,sort_keys=True)==json.dumps(b,sort_keys=True)
def differential():
 R=random.Random(43127)
 H=hashlib.sha256()
 cards=[dict(id=k,params=dict(v["default_params"])) for k,v in BUILTIN_MECHANISMS.items()]
 quiet=dict(id='quiet',channel='speak',params={},expr={'op':'if','cond':{'op':'ge','left':{'op':'field','name':'cost_sensitivity'},'right':{'op':'const','value':7000}},'then':{'op':'neg','arg':{'op':'mulBP','left':{'op':'field','name':'expression_threshold'},'right':{'op':'const','value':3000}}},'else':{'op':'const','value':0}})
 n=0
 for batch in range(20):
    stage='deliver' if batch%2==0 else 'decide'
    plan=([cards[2],dict(quiet,channel='reach')] if stage=='deliver' else [card for j,card in enumerate(cards) if j!=2]+[quiet if batch%4==1 else SERVICE_DESK_HELP_AST])
    cards[4]['params']['value']=R.randrange(10001)
    rows=[];spec=[]
    for i in range(500):
        bp=lambda: [0,1,3999,4000,5000,6999,7000,9999,10000][i] if i<9 else R.randrange(10001)
        obs={k:bp() for k in 'need time_access cost_sensitivity trust_bp digital_access verify_tendency expression_threshold peer_sensitivity channel_fit source_credibility isolation_sensitivity threshold_tau'.split()}
        obs.update({k:R.choice([True,False]) for k in 'has_assistance has_docs is_direct_inst sender_is_broker has_upstream_receipt'.split()})
        obs.update(own_stance_dir=R.choice([-1,0,1]),obs_completed_share=R.choice([None,bp()]),obs_oppose_share=R.choice([None,bp()]))
        service=R.choice(['none','blocked','completed','applied'])
        draws={k:R.randrange(10000) for k in ('reach','speak','relay','apply')}
        rows.append(dict(row_id=str(i),obs=obs,draws=draws,service=service))
        final,con,_=_aggregate_mechanisms(plan,obs,stage=stage)
        allowed={k:draws[k]<v and (k=='reach' or obs['has_upstream_receipt'] and (k!='apply' or service in ('none','blocked'))) for k,v in final.items()}
        spec.append(dict(row_id=str(i),base_bp=base_channel_probs(obs),final_bp=final,contributions=con,allowed=allowed,checked=True))
    req=dict(schema="fisherlab-formal-1",plan_hash=str(batch),stage=stage,round=batch+1,locked_plan=plan,rows=rows)
    raw=json.dumps(req).encode()
    H.update(raw)
    out=json.loads(run([exe,'--batch-json'],raw))
    check(all(out[k]==req[k] for k in ('stage','round','schema','plan_hash')) and len(out["rows"])==len(rows),"batch mismatch")
    for expect,got in zip(spec,out["rows"]):
        if not equal(expect,got):raise RuntimeError((expect,got))
        n+=1
    spec[0]['final_bp']['apply']+=1
    check(not equal(spec[0],out['rows'][0]),"negative control")
    print(batch+1,n,flush=True)
 return dict(rows=n,mismatches=0,vector_sha256=H.hexdigest(),negative_controls=20)
if __name__=='__main__':
 m=audit()
 m['differential']=differential()
 m['proof_sha256']=digest(OUT/'axioms.log')
 from wfl_engine.fisherlab.dynamics import evolve
 R=random.Random(332)
 rows=[dict(prior=R.choice([0,3999,4000,6000,6001,10000,R.randrange(10001)]),trust=R.randrange(10001),weight=R.randrange(10001),same=R.randrange(12),cross=R.randrange(12),base=R.randrange(-300,301),fixed=bool(R.randrange(2))) for i in range(5000)]
 body=json.dumps(dict(schema="fisherlab-formal-1",stage="private",rows=rows)).encode()
 out=json.loads(run([exe,'--batch-json'],body))
 check(out['rows']==[evolve(**r) for r in rows],"private state mismatch")
 m["private_diff"]=dict(rows=len(rows),mismatches=0,vector_sha256=hashlib.sha256(body).hexdigest())
 m['version']='3.3.2' 
 text=json.dumps(m,indent=2,sort_keys=True)
 (ROOT/'manifest.json').write_text(text,encoding='utf8')
 (OUT/'formal.lock').write_text(digest(ROOT/'manifest.json'),encoding='utf8')
 print(m['differential'])
