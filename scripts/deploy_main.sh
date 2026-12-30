#!/bin/bash
# DEPLOY-MAIN: deploy GitHub main, or one chosen commit of next, to
# production (~/jarvis-voice-ai-clean).
# Run it from any checkout of this repository, production included:
#   RUN_LIVE=1 bash scripts/deploy_main.sh             fresh verification of main
#   RUN_LIVE=1 bash scripts/deploy_main.sh --next COMMIT   the same, for a commit on next
# --next takes the full 40-character commit. It must be on origin/next.
# Either target must contain the installed build. ROLLBACK.sh is the way back.
# Read scripts/deploy_verify.py for live prerequisites. Confirm subscription
# identity and disable overages first. No ambient credentials go to tests.
# Set HEARING_TEST_ASSETS to the absolute directory of pinned hearing assets
# (services/mortimer-hearing/README.md). JarvisKit's hearing case needs them.
# --reuse-verification is retired. Old logs do not prove complete coverage.
#   bash scripts/deploy_main.sh --install-held --approval-receipt FILE
#   bash scripts/deploy_main.sh --restore-local SNAPSHOT costs,vault
#   bash scripts/deploy_main.sh --rollback-held SNAPSHOT
# Held modes require bound review/CI receipts and preserve the direct-call shutdown.
# Rollback never restarts services or restores databases/settings. Admin is excluded.
# Mortimer names it "DEPLOY-MAIN" after every merge. It moved here from the
# git-ignored closure-checks/DEPLOY-MAIN.sh on 2026-09-26 (Larry's decision of
# 2026-09-25) and is human-only (config/self_edit_allowlist.json deny).
# Phases, each gated; nothing in production changes until phase C:
#   A verify  -- build + all three test suites on the exact target, in a throwaway worktree
#   B snapshot-- rollback folder: live DB backups, code tarball, current app bundle, ROLLBACK.sh
#   C install -- production checkout -> target, build the app there (services untouched so far)
#   D switch  -- quit app, restart the 5 services, health checks, open production app, receipt
# Logs, receipts and verification worktrees go under ~/MortimerRollback.
# If it is interrupted after production changes, it puts production back. If it
# is killed outright, $RBROOT/unfinished-install names the ROLLBACK.sh to run, and
# the next install refuses to start until that has been done.
# Runs as you (your git, your gh, your launchd). Prints no secrets.
#
# The whole script is one function, called on the last line. Phase C checks
# production out at the target, which replaces this file when it is run from
# production. Bash reads a script as it goes, so without the function it would
# go on reading the new file at the old offset. A function is parsed in full
# before it runs, and the last line is read before the call starts.
set -uo pipefail

main() {
  HELD=0; REUSE=0; HELD_OP=""; APPROVAL=""; PIN=""; SNAPSHOT=""; LOCAL_SERVICES=""
  while [ $# -gt 0 ]; do
    case "$1" in
      --install-held) [ -z "$HELD_OP" ] && [ "$HELD" = 0 ] || return 2; HELD=1; shift;;
      --reuse-verification) [ "$REUSE" = 0 ] || return 2; REUSE=1; shift;;
      --next) [ $# -ge 2 ] && [ -z "$PIN" ] || return 2; PIN=$2
        [[ "$PIN" =~ ^[0-9a-f]{40}$ ]] || { echo "--next needs the full 40-character commit" >&2; return 2; }
        shift 2;;
      --approval-receipt) [ $# -ge 2 ] && [ -z "$APPROVAL" ] || return 2; APPROVAL=$2; shift 2;;
      --rollback-held) [ $# -eq 2 ] && [ "$HELD" = 0 ] && [ "$REUSE" = 0 ] && [ -z "$APPROVAL" ] || return 2; HELD_OP=rollback; SNAPSHOT=$2; shift 2;;
      --restore-local) [ $# -eq 3 ] && [ "$HELD" = 0 ] && [ "$REUSE" = 0 ] && [ -z "$APPROVAL" ] || return 2; HELD_OP=restore; SNAPSHOT=$2; LOCAL_SERVICES=$3; shift 3;;
      *) echo "unknown deployment argument" >&2; return 2;;
    esac
  done
  [ "$HELD" = 1 ] || [ -z "$APPROVAL" ] || return 2
  [ "$HELD" = 0 ] || [ -n "$APPROVAL" ] || return 2
  [ -z "$PIN" ] || { [ "$HELD" = 0 ] && [ -z "$HELD_OP" ]; } || { echo "--next cannot be combined with held options" >&2; return 2; }
  held_python() {
    /usr/bin/python3 -I -S - "$@" <<'PY_HELD'
# BEGIN HELD PYTHON
from __future__ import annotations
import ctypes, fnmatch, hashlib, json, os, pathlib, plistlib, re, shutil, signal, stat, subprocess, sys, tarfile, tempfile, time, urllib.request, uuid

MODE = 'direct_apis_disabled'
LABELS = {x: 'com.mortimer.' + x for x in ('vault','bot','extractor','admin','costs')}
LABELS['status-daily'] = 'com.mortimer.status-daily'
CLEANUP = 'com.mortimer.sandbox-prune'
LOCAL = {'costs':(8487,'/openapi.json'), 'vault':(8484,'/health')}
CHECKS = {'allowlist','policy-tests','controller-tests','knowledge-base','validate'}

class HeldError(RuntimeError): pass

def require(ok, message):
    if not ok: raise HeldError(message)

def digest(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()

PLAIN_HEADERS=frozenset('path linkpath size uid gid uname gname mtime atime ctime charset hdrcharset LIBARCHIVE.creationtime SCHILY.dev SCHILY.ino SCHILY.nlink'.split())

REPORT='./docs/acceptance/adaptive-interface/P2-latency.json'

def attributes(path):
    # Extended attributes of the file itself. macOS Python has no os.listxattr.
    if hasattr(os,'listxattr'):return {n:os.getxattr(path,n,follow_symlinks=False) for n in os.listxattr(path,follow_symlinks=False)}
    libc=ctypes.CDLL(None);p=os.fsencode(path);S,P,I=ctypes.c_size_t,ctypes.c_char_p,ctypes.c_int
    names,value=libc.listxattr,libc.getxattr;names.restype=value.restype=ctypes.c_ssize_t
    names.argtypes=[P,ctypes.c_void_p,S,I];value.argtypes=[P,P,ctypes.c_void_p,S,ctypes.c_uint32,I]
    def read(call):   # 1 is XATTR_NOFOLLOW
        size=call(None,0);require(size>=0,'cannot read file attributes');buf=ctypes.create_string_buffer(size+1)
        got=call(buf,size) if size else 0;require(got==size,'file attributes changed or unreadable');return buf.raw[:size]
    return {os.fsdecode(n):read(lambda b,s,n=n:value(p,n,b,s,0,1)) for n in read(lambda b,s:names(p,b,s,1)).split(b'\0') if n}

def private_json(path, data):
    p=pathlib.Path(path); require(not p.is_symlink(), 'unsafe receipt path')
    fd,name=tempfile.mkstemp(prefix='.held-',dir=p.parent)
    try:
        with os.fdopen(fd,'w') as out:json.dump(data,out,indent=2);out.write('\n');out.flush();os.fsync(out.fileno())
        os.replace(name,p);p.chmod(0o600)
    finally:
        if os.path.exists(name):os.unlink(name)

def read_json(path):
    p=pathlib.Path(path);s=p.lstat()
    require(stat.S_ISREG(s.st_mode) and not p.is_symlink() and s.st_uid==os.getuid()
            and not s.st_mode&0o022 and s.st_nlink==1 and s.st_size<2_000_000,'unsafe receipt')
    return json.loads(p.read_text())

def revision(value):
    require(isinstance(value,str) and re.fullmatch('[0-9a-f]{40}',value),'exact revision required')
    return value

def tree_digest(path):
    p=pathlib.Path(path);require(p.is_dir() and not p.is_symlink(),'app snapshot missing')
    values=[]
    for base,dirs,files in os.walk(p,followlinks=False):
        for name in sorted(dirs+files):
            f=pathlib.Path(base)/name;r=str(f.relative_to(p));mode=stat.S_IMODE(f.lstat().st_mode)
            if f.is_symlink(): values.append([r,mode,'link',os.readlink(f)])
            elif f.is_file():values.append([r,mode,digest(f)])
            else:values.append([r,mode,'directory'])
    return hashlib.sha256(json.dumps(sorted(values),separators=(',',':')).encode()).hexdigest()

class System:
    def run(self,argv,check=True):
        try:r=subprocess.run([str(x) for x in argv],capture_output=True,text=True,timeout=40)
        except Exception:raise HeldError('operator command unavailable') from None
        if check:require(r.returncode==0,'operator command failed')
        return r
    def request(self,port,path):
        class NoRedirect(urllib.request.HTTPRedirectHandler):
            def redirect_request(self,*args,**kwargs):return None
        opener=urllib.request.build_opener(urllib.request.ProxyHandler({}),NoRedirect)
        with opener.open('http://127.0.0.1:'+str(port)+path,timeout=3) as response:
            require(response.getcode()==200,'local health refused')
    def alive(self,pid):
        try:os.kill(pid,0);return True
        except ProcessLookupError:return False
        except PermissionError:return True
    def sleep(self):time.sleep(.2)

class Held:
    def __init__(self,c,source,system=None):
        self.c=pathlib.Path(c).resolve();self.source=pathlib.Path(source).resolve();self.sys=system or System()
        self.home=pathlib.Path.home().resolve();self.root=self.home/'MortimerRollback';self.domain='gui/'+str(os.getuid())
        require(self.c==self.home/'jarvis-voice-ai-clean','unexpected production root')
    def run(self,*args,check=True):return self.sys.run(args,check)
    def disabled(self):
        text=self.run('launchctl','print-disabled',self.domain).stdout
        return dict(re.findall(r'"([^"]+)"\s*=>\s*(disabled|enabled|true|false)',text))
    def job(self,label):
        r=self.run('launchctl','print',self.domain+'/'+label,check=False)
        if r.returncode==0:
            m=re.search(r'^\s*pid = (\d+)\s*$',r.stdout,re.M)
            return {'loaded':True,'pid':int(m.group(1)) if m else None}
        require('Could not find service' in r.stderr and label in r.stderr,'cannot prove service absence')
        return {'loaded':False,'pid':None}
    def hold(self,subset=None):
        flags=self.disabled()
        names=list(LABELS) if subset is None else list(subset)
        for label in [LABELS[n] for n in names]+[CLEANUP]:
            require(flags.get(label) in {'disabled','true'},'disabled override missing')
            require(not self.job(label)['loaded'],'service not held')
    def policy_files(self):
        env=self.c/'.env';st=env.lstat()
        require(stat.S_ISREG(st.st_mode) and not env.is_symlink() and st.st_uid==os.getuid() and not st.st_mode&0o022,'unsafe settings file')
        text=env.read_text()
        lines=[x for x in text.splitlines() if re.match(r'^\s*(?:export\s+)?JARVIS_LLM_ACCESS_MODE\s*=',x)]
        pattern=r'''^\s*(?:export\s+)?JARVIS_LLM_ACCESS_MODE\s*=\s*(?:direct_apis_disabled|'direct_apis_disabled'|"direct_apis_disabled")\s*(?:#.*)?$'''
        require(len(lines)==1 and re.fullmatch(pattern,lines[0]),'disk shutdown policy missing or ambiguous')
        require(os.environ.get('JARVIS_LLM_ACCESS_MODE',MODE)==MODE,'ambient policy conflicts')
        files={'.env':digest(env)}
        for label in LABELS.values():
            p=self.home/'Library/LaunchAgents'/(label+'.plist');s=p.lstat()
            require(not p.is_symlink() and stat.S_ISREG(s.st_mode) and s.st_uid==os.getuid()
                    and not s.st_mode&0o022,'unsafe launch envelope')
            data=plistlib.loads(p.read_bytes())
            require(data.get('Label')==label and data.get('EnvironmentVariables',{}).get('JARVIS_LLM_ACCESS_MODE')==MODE,
                    'launch envelope shutdown policy missing')
            files[label]=digest(p)
        return files
    def legacy_allowed(self):
        mode=os.environ.get('JARVIS_LLM_ACCESS_MODE')
        if (self.c/'.env').exists():
            matches=re.findall(r'^\s*(?:export\s+)?JARVIS_LLM_ACCESS_MODE\s*=\s*([^\n]+)',(self.c/'.env').read_text(),re.M)
            if matches: require(len(matches)==1 and re.fullmatch(r'''(?:legacy|'legacy'|"legacy")\s*(?:#.*)?''',matches[0].strip()),'held policy requires held deployment')
        require(mode in (None,'legacy'),'held policy requires held deployment')
        flags=self.disabled()
        require(not any(flags.get(x) in {'disabled','true'} for x in LABELS.values()),'disabled services require held deployment')
        for label in LABELS.values():
            p=self.home/'Library/LaunchAgents'/(label+'.plist')
            if p.exists():
                require(not p.is_symlink(),'unsafe launch envelope')
                info=plistlib.loads(p.read_bytes());mode=info.get('EnvironmentVariables',{}).get('JARVIS_LLM_ACCESS_MODE')
                require(mode in (None,'legacy'),'launch policy requires held deployment')
                require(info.get('Disabled') is not True or flags.get(label) in {'enabled','false'},'disabled launch envelope requires held deployment')
    def program(self,repo,rev):
        rows=[]
        for line in self.run('git','-C',repo,'ls-tree','-r',revision(rev)).stdout.splitlines():
            info,path=line.split('\t',1)
            require(path!='.env' and not (path.startswith('.env.') and path!='.env.example'),'private settings in code tree')
            if path=='ROADMAP.md' or path.startswith(('docs/plans/','docs/acceptance/','docs/roadmap-log/')):continue
            rows.append([path,info])
        require(rows,'empty program manifest')
        return hashlib.sha256(json.dumps(sorted(rows),separators=(',',':')).encode()).hexdigest()
    def approval(self,repo,target,path):
        a=read_json(path);require(a.get('version')==1 and a.get('target')==target,'approval target mismatch')
        program=self.program(repo,target)
        for kind in ('review','ci'):
            p=a.get(kind+'_receipt');require(isinstance(p,str),'missing gate receipt')
            receipt=read_json(p);require(digest(p)==a.get(kind+'_sha256'),'gate receipt hash mismatch');rev=revision(receipt.get('source'))
            require(self.program(repo,rev)==program and receipt.get('program_sha256')==program,'gate program mismatch')
            if kind=='review':require(receipt.get('verdict')=='no_blocking_findings','required review not passed')
            else:require(receipt.get('checks')==dict.fromkeys(CHECKS,'SUCCESS'),'required exact-program CI not passed')
        expected=self.run('git','-C',repo,'show',target+':scripts/deploy_main.sh').stdout.encode()
        require(hashlib.sha256(expected).hexdigest()==digest(self.source),'run exact target canonical script')
        return {'target':target,'program_sha256':program,'approval_sha256':digest(path)}
    def preflight(self,repo,target,path):
        gate=self.approval(repo,revision(target),path);self.hold();self.policy_files();return gate
    def rb_path(self,path):
        p=pathlib.Path(path);require(p.is_dir() and not p.is_symlink(),'snapshot missing')
        p=p.resolve();require(p.parent==self.root and p.stat().st_uid==os.getuid() and not p.stat().st_mode&0o077,'unsafe snapshot directory')
        return p
    def snapshot(self,rb,repo,target,approval):
        rb=self.rb_path(rb);gate=self.preflight(repo,target,approval);self.archive_safe(rb/'code.tgz')
        require(self.run('git','-C',self.c,'ls-files','--error-unmatch','.env',check=False).returncode==1,'private settings must not be tracked')
        frozen=rb/'deploy-main-held.sh';shutil.copyfile(self.source,frozen);frozen.chmod(0o700)
        meta={**gate,'version':1,'production':str(self.c),'prior':revision(self.run('git','-C',self.c,'rev-parse','HEAD').stdout.strip()),
              'policy_files':self.policy_files(),'runner_sha256':digest(frozen),'archive_sha256':digest(rb/'code.tgz'),
              'app_sha256':tree_digest(rb/'MortimerHost.app')}
        private_json(rb/'held-policy.json',meta)
        mask=os.umask(0o077);os.umask(mask)
        launcher='#!/bin/bash\nset -euo pipefail\n'+f'umask {mask:04o}'+'\nexec /bin/bash '+__import__('shlex').quote(str(frozen))+' --rollback-held '+__import__('shlex').quote(str(rb))+'\n'
        (rb/'ROLLBACK.sh').write_text(launcher);(rb/'ROLLBACK.sh').chmod(0o700)
    def envelope(self,rb):
        rb=self.rb_path(rb);a=read_json(rb/'held-policy.json');require(a.get('version')==1 and a.get('production')==str(self.c),'snapshot binding mismatch')
        require(digest(self.source)==a.get('runner_sha256'),'frozen operator source changed')
        revision(a.get('prior'));revision(a.get('target'));return rb,a
    def floor(self,a):require(self.policy_files()==a.get('policy_files'),'shutdown policy/envelopes drifted')
    def stop_app(self):
        r=self.run('pgrep','-x','MortimerHost',check=False);require(r.returncode in (0,1),'app inventory unavailable')
        pids=[int(x) for x in r.stdout.split()]
        for pid in pids:
            exe=self.run('ps','-p',str(pid),'-o','comm=').stdout.strip()
            require(exe==str(self.c/'macos/MortimerHost/.build/MortimerHost.app/Contents/MacOS/MortimerHost'),'unrelated app instance; stop before install')
        if pids:self.run('osascript','-e','tell application id "com.mortimer.host" to quit')
        for _ in range(100):
            if not any(self.sys.alive(p) for p in pids):return
            self.sys.sleep()
        raise HeldError('production app did not quit; no install/rollback')
    def quarantine(self):
        owned=set();table={}
        for line in self.run('ps','-axo','pid=,ppid=').stdout.splitlines():
            fields=line.split()
            if len(fields)==2 and all(x.isdigit() for x in fields):table[int(fields[0])]=int(fields[1])
        for label in LABELS.values():
            j=self.job(label)
            if j['pid']:owned.add(j['pid'])
        for _ in range(len(table)+1):
            more={pid for pid,parent in table.items() if parent in owned};old=len(owned);owned.update(more)
            if len(owned)==old:break
        for label in LABELS.values():
            self.run('launchctl','disable',self.domain+'/'+label)
            self.run('launchctl','bootout',self.domain+'/'+label,check=False)
        self.hold()
        for _ in range(100):
            if not any(self.sys.alive(p) for p in owned):return
            self.sys.sleep()
        raise HeldError('owned process remains; no code rollback')
    def installed(self,rb):
        rb,a=self.envelope(rb);self.hold();self.floor(a)
        require(self.run('git','-C',self.c,'rev-parse','HEAD').stdout.strip()==a['target'],'installed source mismatch')
        self.run('git','-C',self.c,'diff','--quiet',a['target'],'--','.',':(exclude)docs/acceptance/adaptive-interface/P2-latency.json')
        untracked=self.run('git','-C',self.c,'ls-files','--others','--exclude-standard').stdout.splitlines()
        require(not any(p.startswith(('jarvis/','macos/','scripts/','sandbox/','config/','services/','mcp_servers/')) for p in untracked),'untracked runtime source')
        info=plistlib.loads((self.c/'macos/MortimerHost/.build/MortimerHost.app/Contents/Info.plist').read_bytes())
        require(info.get('MortimerSourceRevision')==a['target'],'bundle source mismatch')
        a['installed_program_sha256']=self.program(self.c,a['target'])
        require(a['installed_program_sha256']==a['program_sha256'],'installed program mismatch')
        installed={'status':'installed-held','target':a['target'],'policy_sha256':digest(rb/'held-policy.json'),'bundle_sha256':tree_digest(self.c/'macos/MortimerHost/.build/MortimerHost.app')}
        if (rb/'installed-held.json').exists():require(read_json(rb/'installed-held.json')==installed,'installed bundle/receipt drifted')
        else:private_json(rb/'installed-held.json',installed)
    def prelaunch_source(self,name):
        # Hash-stable configuration is not proof of the right executable.
        # Validate the actual source command before any enable/bootstrap.
        import shlex
        p=self.home/'Library/LaunchAgents'/(LABELS[name]+'.plist')
        data=plistlib.loads(p.read_bytes())
        command={'costs':'exec ./scripts/run_costs.sh','vault':'exec ./scripts/run_kb.sh'}[name]
        expected=['/bin/bash','-c','cd '+shlex.quote(str(self.c))+' && '+command]
        require(data.get('ProgramArguments')==expected and not data.get('Program')
                and data.get('WorkingDirectory')==str(self.c),'noncanonical local launch source')
        env=data.get('EnvironmentVariables',{})
        hooks={'BASH_ENV','ENV','PYTHONPATH','PYTHONHOME','PYTHONSTARTUP','LD_PRELOAD',
               'DYLD_INSERT_LIBRARIES','DYLD_LIBRARY_PATH','DYLD_FRAMEWORK_PATH'}
        require(not any(env.get(k) for k in hooks),'unsupported local loader override')
        if name=='vault':require(env.get('MORTIMER_VAULT_DIR',str(self.c/'services/mortimer-vault'))==str(self.c/'services/mortimer-vault'),'foreign KB source')
        executable=self.c/('.venv/bin/python' if name=='costs' else 'services/mortimer-vault/.venv/bin/mortimer-vault')
        require(executable.is_file() and os.access(executable,os.X_OK),'recognized local runtime missing; no PATH fallback')
    def restore(self,rb,names):
        rb,a=self.envelope(rb);require(set(names)<=set(LOCAL) and names and len(names)==len(set(names)),'only explicit costs/vault permitted')
        require((rb/'installed-held.json').is_file(),'held installation receipt missing')
        self.installed(rb);self.hold();self.floor(a)
        stage='local restore preflight'
        try:
            for name in names:
                stage=name+' launch policy'
                self.floor(a);self.prelaunch_source(name);label=LABELS[name]
                stage=name+' enable';self.run('launchctl','enable',self.domain+'/'+label)
                stage=name+' bootstrap'
                self.run('launchctl','bootstrap',self.domain,self.home/'Library/LaunchAgents'/(label+'.plist'))
                stage=name+' process identity'
                for _ in range(100):
                    job=self.job(label)
                    if job['pid']:break
                    self.sys.sleep()
                require(job['pid'],'new service PID unavailable')
                stage=name+' effective policy'
                env=self.run('ps','eww','-p',str(job['pid']),'-o','command=').stdout
                require(re.findall(r'(?:^|\s)JARVIS_LLM_ACCESS_MODE=([^\s]+)',env)==[MODE],'effective service policy unavailable')
                stage=name+' source cwd'
                cwd=self.run('lsof','-a','-p',str(job['pid']),'-d','cwd','-Fn').stdout
                paths=[x[1:] for x in cwd.splitlines() if x.startswith('n')]
                require(len(paths)==1 and pathlib.Path(paths[0]).resolve().is_relative_to(self.c),'service source cwd mismatch')
                stage=name+' health';self.sys.request(*LOCAL[name])
                stage=name+' shutdown policy';self.floor(a)
            stage='remaining service holds'
            self.hold(set(LABELS)-set(names))
            stage='restoration receipt'
            private_json(rb/'local-restoration.json',{'status':'local-only-restored','services':names,'target':a['target']})
        except Exception as exc:
            self.quarantine();raise HeldError('local restoration failed at '+stage+' ('+type(exc).__name__+'); services quarantined') from None
    def archive_safe(self,path):
        with tarfile.open(path,'r:gz') as tar:
            names={os.path.normpath(item.name) for item in tar};unsure=[]
            for item in tar:
                bits=pathlib.PurePosixPath(item.name).parts
                require(not item.name.startswith('/') and '..' not in bits,'unsafe code archive path')
                require(not any(x in {'.git','.venv','data','logs'} or x=='.env' or x.startswith('.env.') or x.endswith(('.db','.db-wal','.db-shm','.sqlite','.sqlite3')) for x in bits),'archive contains protected settings/data')
                require(not item.issym() and not item.islnk() and (item.isfile() or item.isdir()),'unsafe code archive mode')
                # Python restores contents, not macOS attributes. Those are stored
                # as "._name" beside "name", or as extra headers. An own file can
                # look the same, so neither skip nor write what is not certain.
                head,base=os.path.split(os.path.normpath(item.name));odd=set(item.pax_headers)-PLAIN_HEADERS
                if item.isfile() and base.startswith('._') and (os.path.normpath(os.path.join(head,base[2:])) in names or tar.extractfile(item).read(4)==bytes.fromhex('00051607')):unsure.append(item.name)
                elif odd:unsure.append(item.name+' ('+', '.join(sorted(odd))+')')
            require(not unsure,f'the code archive holds {len(unsure)} entries that a held rollback cannot restore exactly: '+ascii(unsure[:5])+'; archive kept')
    def put(self,tar,item,where):tar.extract(item,where,filter='data') if hasattr(tarfile,'data_filter') else tar.extract(item,where)
    def look(self,root,held):
        skip=['./.git','./.venv','./data','./logs','./macos/*/.build','*/node_modules','*/__pycache__']
        if held:skip+=['./.env','./.env.*','*/.env','*/.env.*','*/.venv','*/data','*/logs','*.db','*.db-wal','*.db-shm','*.sqlite','*.sqlite3']
        found={}
        for top,dirs,files in os.walk(root,onerror=lambda e:require(False,'cannot read a folder to compare')):
            near=lambda n:'./'+os.path.relpath(os.path.join(top,n),root)
            dirs[:]=[n for n in dirs if not any(fnmatch.fnmatchcase(near(n),s) for s in skip)]
            for n in dirs+files:
                if any(fnmatch.fnmatchcase(near(n),s) for s in skip):continue
                q=pathlib.Path(top,n);info=q.lstat();mode=info.st_mode
                found[near(n)]=(stat.S_IFMT(mode),os.readlink(q) if q.is_symlink() else digest(q) if q.is_file() else None,mode&0o7777,attributes(q),int(info.st_mtime))
        return found
    def unchanged(self,rb,held):
        # The last look before the first change. Git misses attributes and most permissions.
        rb=self.rb_path(rb);require(read_json(rb/'compared.json').get('production')==self.print_of(self.look(self.c,held=='1')),'production changed after it was compared with the backup')
    def print_of(self,found):
        # Not the times, and not the report the app keeps writing.
        return hashlib.sha256(repr(sorted((n,x[:4]) for n,x in found.items() if n!=REPORT)).encode()).hexdigest()
    def compare(self,rb,held,repo,prior,target):
        # Unpack as a rollback would, and compare that with production as it is.
        # Archive and copy can agree while both lack something, such as an own
        # "._name" file that tar takes for the attributes of "name".
        rb=self.rb_path(rb);held=held=='1';copy=rb/'check'
        if held:
            self.archive_safe(rb/'code.tgz');copy=rb/'planned';copy.mkdir(mode=0o700)
            with tarfile.open(rb/'code.tgz','r:gz') as tar:
                for item in tar:self.put(tar,item,copy)
        now,then=self.look(self.c,held),self.look(copy,held);mask=os.umask(0o077);os.umask(mask)
        # Git writes the files that differ between the two commits, without attributes.
        written={'./'+n for n in self.run('git','-C',repo,'diff','--no-renames','--name-only','-z',revision(prior),revision(target)).stdout.split('\0') if n}
        bad=[n+' (would be missing)' for n in now.keys()-then.keys()]+[n+' (would be added)' for n in then.keys()-now.keys()];minor=[]
        for n in now.keys()&then.keys():
            a,b=now[n],then[n];kept={} if n in written else b[3]
            if a[0]!=b[0] or a[1]!=b[1]:(minor if n==REPORT and a[0]==b[0] else bad).append(n+' (content)')
            for k in sorted(k for k in a[3].keys()|kept.keys() if a[3].get(k)!=kept.get(k)):
                # macOS sets this one itself, on nearly every file.
                (minor if k=='com.apple.provenance' else bad).append(n+' (attribute '+k+')')
            mode=(0o777 if b[2]&0o100 else 0o666)&~mask if n in written else b[2]
            if a[2]!=mode and not stat.S_ISLNK(a[0]):bad.append(f'{n} (permissions {a[2]:o}, would be {mode:o})')
            if n not in written and stat.S_ISREG(a[0]) and a[4]!=b[4]:minor.append(n+' (modification time)')
        if held:shutil.rmtree(copy)
        never=['creation times of files that are written again','modification times of files that git writes again']
        private_json(rb/'restore-differences.json',{'stops_the_install':sorted(bad),'only_noted':sorted(minor),'never_restored':never,'not_compared':['owners','access lists','Finder flags']})
        require(not bad,f'a rollback would not put back {len(bad)} things as they are now: '+ascii(sorted(bad)[:5])+'; all are in '+str(rb/'restore-differences.json'))
        private_json(rb/'compared.json',{'production':self.print_of(now)})
        if minor:print(f'note: a rollback would leave {len(minor)} small differences, listed in {rb}/restore-differences.json')
        print('compared what a rollback restores with production. Never restored: '+' and '.join(never)+'. Not compared: owners, access lists, Finder flags')
    def rollback(self,rb):
        rb,a=self.envelope(rb)
        def whole():require(digest(rb/'code.tgz')==a['archive_sha256'] and tree_digest(rb/'MortimerHost.app')==a['app_sha256'],'rollback archive/app changed')
        whole();self.archive_safe(rb/'code.tgz')   # refuse before services or the app are touched
        self.quarantine();self.stop_app();self.floor(a);whole()
        app=self.c/'macos/MortimerHost/.build/MortimerHost.app';require(not app.is_symlink() and app.parent.resolve().is_relative_to(self.c),'unsafe app target')
        # Everything that can refuse comes before the first change.
        new=app.with_name('restoring-held.app');probe=[app.with_name('swap-held-'+x) for x in 'ab']
        for old in (new,*probe):
            if old.exists():shutil.rmtree(old)
        self.run('ditto',rb/'MortimerHost.app',new);require(tree_digest(new)==a['app_sha256'],'app copy incomplete; installed app untouched')
        for x in probe:x.mkdir()
        try:self.swap_names(*probe)
        finally:
            for x in probe:x.rmdir()
        require(self.run('git','-C',self.c,'diff','--quiet','HEAD','--','.',':(exclude)docs/acceptance/adaptive-interface/P2-latency.json',check=False).returncode==0,'production holds edits; save them first; nothing restored')
        self.run('git','-C',self.c,'checkout','-q','--no-overwrite-ignore','--detach',a['prior'])
        # The checkout restored tracked files. Add only what is missing, so that
        # an untracked file written since the backup is never replaced.
        with tarfile.open(rb/'code.tgz','r:gz') as tar:
            for item in tar:
                if not os.path.lexists(self.c/item.name):self.put(tar,item,self.c)
        if app.exists():self.swap_names(new,app);shutil.rmtree(new)
        else:os.rename(new,app)
        self.hold();self.floor(a)
        require(self.run('git','-C',self.c,'rev-parse','HEAD').stdout.strip()==a['prior'] and tree_digest(app)==a['app_sha256'],'rollback identity mismatch')
        private_json(rb/'rollback-held.json',{'status':'rollback-held','prior':a['prior'],'services_restarted':False,'databases_restored':False,'settings_restored':False,'creation_times_restored':False})
        marker=self.root/'unfinished-install'
        if marker.exists() and marker.read_text().startswith(str(rb)+' '):marker.unlink()   # only this install's own
    def swap_names(self,one,two):
        # One step, so there is always an app. Without it, stop: the app stays.
        libc=ctypes.CDLL(None);a,b=os.fsencode(one),os.fsencode(two)
        rc=libc.renamex_np(a,b,2) if sys.platform=='darwin' else libc.renameat2(-100,a,-100,b,2)
        require(rc==0,'one-step app replacement unavailable; installed app untouched')
    def lock(self,main_pid='',started=''):
        self.root.mkdir(mode=0o700,parents=True,exist_ok=True);p=self.root/'.held-deploy.lock'
        p.mkdir(mode=0o700);token=uuid.uuid4().hex;private_json(p/'owner.json',{'token':token,'pid':os.getppid(),'main_pid':main_pid,'started':started});return token
    def unlock(self,token):
        p=self.root/'.held-deploy.lock';require(read_json(p/'owner.json').get('token')==token,'foreign deployment lease')
        (p/'owner.json').unlink();p.rmdir()

def held_main(args):
    op,c,source,*rest=args;h=Held(c,source)
    if op=='legacy':h.legacy_allowed()
    elif op=='preflight':h.preflight(*rest)
    elif op=='compare':h.compare(*rest)
    elif op=='unchanged':h.unchanged(*rest)
    elif op=='snapshot':h.snapshot(*rest)
    elif op=='hold':h.hold()
    elif op=='floor':_,a=h.envelope(rest[0]);h.floor(a)
    elif op=='quarantine':h.quarantine()
    elif op=='stop-app':h.stop_app()
    elif op=='installed':h.installed(*rest)
    elif op=='restore':h.restore(rest[0],rest[1].split(','))
    elif op=='rollback':h.rollback(*rest)
    elif op=='lock':print(h.lock(*rest))
    elif op=='unlock':h.unlock(rest[0])
    else:raise HeldError('unsupported held operation')

if __name__=='__main__':
    try:held_main(sys.argv[1:])
    except Exception as exc:
        print('HELD operation refused: '+(str(exc) if isinstance(exc,HeldError) else type(exc).__name__),file=sys.stderr)
        sys.exit(1)
# END HELD PYTHON
PY_HELD
  }
  SOURCE_PATH="$(cd "$(dirname "$0")" && pwd -P)/$(basename "$0")"
  # A compiler or XCTest error, not a source excerpt that happens to contain
  # "error: " (LAUNCHER-RULES rule 9): ": error: " or "error: " at line start,
  # with or without colour codes.
  ERR_RE='(^|: )(.\[[0-9;]*m)*error: '
  HERE="$(cd "$(dirname "$0")/.." && pwd)"   # the checkout this script is in: production or any clone
  C="$HOME/jarvis-voice-ai-clean"
  PY="$C/.venv/bin/python"
  if [ "$REUSE" = 1 ]; then
    echo "Recorded logs cannot prove complete coverage. Run fresh verification." >&2
    return 2
  fi
  # Serialize every path, including ordinary installs, before opening logs
  # or touching checkouts. Only the owner token can release the lease.
  HELD_LOCK_TOKEN=$(held_python lock "$C" "$SOURCE_PATH" $$ "$(LC_ALL=C ps -o lstart= -p $$)") || {
    echo "Cannot acquire the deployment lease. Check for an active deployment." >&2
    [ ! -e "$HOME/MortimerRollback/unfinished-install" ] || echo "An install did not finish. To go back: $(cat "$HOME/MortimerRollback/unfinished-install"). If no install is running, remove $HOME/MortimerRollback/.held-deploy.lock after that." >&2
    return 1
  }
  TEE_PID=""
  finish() {
    held_python unlock "$C" "$SOURCE_PATH" "$HELD_LOCK_TOKEN" >/dev/null 2>&1
    [ -n "$TEE_PID" ] || return 0
    exec >/dev/null 2>&1   # the log writer ends when nothing holds its pipe
    local i; for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25; do kill -0 "$TEE_PID" || break; /bin/sleep 0.2; done
  }
  trap finish EXIT
  if [ -n "$HELD_OP" ]; then
    if [ "$HELD_OP" = restore ]; then
      held_python restore "$C" "$SOURCE_PATH" "$SNAPSHOT" "$LOCAL_SERVICES"
    else
      held_python rollback "$C" "$SOURCE_PATH" "$SNAPSHOT"
    fi
    return $?
  fi
  TS=$(date +%Y%m%d-%H%M%S)
  # Logs and verification worktrees live beside the rollback snapshots, outside
  # every checkout, so the script behaves the same wherever it is run from.
  RBROOT="$HOME/MortimerRollback"; LOGD="$RBROOT/logs"
  LOG="$LOGD/deploy-main-$TS.log"; mkdir -p "$LOGD" || { echo "cannot create $LOGD"; exit 1; }
  (umask 077; set -C; : > "$LOG") || { echo "deployment log already exists or is inaccessible"; exit 1; }
  # The log writer must outlive Ctrl-C and a closed window, or the first message
  # after one would kill the script halfway through an install.
  # A named pipe, because a sandbox can refuse /dev/fd. Bash then carried on
  # with an empty log.
  PIPE="$LOGD/.deploy-main-$TS-$$.pipe"
  mkfifo -m 600 "$PIPE" || { echo "cannot start the log -- nothing changed"; exit 1; }
  (trap '' INT TERM HUP; exec tee -a "$LOG" < "$PIPE") & TEE_PID=$!
  exec > "$PIPE" 2>&1 || { rm -f "$PIPE"; echo "cannot start the log -- nothing changed"; exit 1; }
  rm -f "$PIPE"
  # The Mac's bash 3.2 keeps text that it could not write, and puts it in front
  # of what it writes next, even inside $( ). After a closed window that changed
  # a checksum, and a good backup was refused. The second line takes such text
  # away. Used here and, as the same text, in ROLLBACK.sh.
  echo() {
    builtin echo "$@"; local rc=$?
    builtin echo > /dev/null
    return $rc
  }
  die() { echo; echo "STOPPED: $*"; echo "full log: $LOG"; exit 1; }
  say() { echo; echo "=== $* ==="; }
  REPORT=docs/acceptance/adaptive-interface/P2-latency.json   # the app rewrites it on every run
  # Status 0 only when production is on commit $1 and holds no work that an
  # install would lose or build. 24 Sep: Codex had 9 tracked edits and a
  # half-applied orb-crystal change in production. `checkout -f` discarded the
  # edits, and the build compiled the untracked CrystalGlassRig.swift.
  # Untracked docs/, data/, logs/, tests/ and _to_delete/ are left alone.
  # If git cannot answer, that is a refusal too.
  production_is() {
    local head status work
    head=$(git -C "$C" rev-parse --verify 'HEAD^{commit}') || { echo "production's commit cannot be read"; return 1; }
    [ "$head" = "$1" ] || { echo "production is on ${head:0:7}, not ${1:0:7}"; return 1; }
    status=$(git -C "$C" status --porcelain --untracked-files=all) || { echo "production's status cannot be read"; return 1; }
    work=$(grep -v -x " M $REPORT" <<< "$status" \
      | grep -E '^([^?]|\?\? "?(macos/|shared/|ios/|jarvis/|mcp_servers/|services/|skills/|sandbox/|scripts/|config/|requirements))')
    [ -z "$work" ] || { echo "production holds work that is not in ${1:0:7}:"; head -40 <<< "$work" | sed 's/^/  /'; return 1; }
  }
  # One line per tracked file and per Swift source folder. A file that was
  # changed and changed back, or came and went, leaves a different line.
  source_times() {
    git -C "$C" ls-files -z | "$PY" -I -c '
import os, sys
root, skip = sys.argv[1:]
# The build may rewrite Package.resolved. production_is still compares its content.
paths = {p for p in os.fsdecode(sys.stdin.buffer.read()).split("\0")
         if p and p != skip and os.path.basename(p) != "Package.resolved"}
for top in ("macos", "shared", "ios"):
    for at, dirs, _ in os.walk(os.path.join(root, top)):
        dirs[:] = [d for d in dirs if d != ".build"]
        rel = os.path.relpath(at, root)
        if "Sources" in rel.split(os.sep): paths.add(rel)
if not paths: sys.exit(1)
for p in sorted(paths):
    s = os.lstat(os.path.join(root, p))
    print(p, s.st_mtime_ns, s.st_ino, s.st_size if os.path.isfile(os.path.join(root, p)) else "folder")
' "$C" "$REPORT"
  }
  # Is production's code still exactly what this install put there?
  still_code() {
    local now
    production_is "$TARGET" || return 1
    now=$(source_times) || { echo "production's files cannot be read"; return 1; }
    [ "$now" = "$TIMES" ] || { echo "files in production changed, even if they were changed back:"
      printf '%s\n%s\n' "$TIMES" "$now" | sort | uniq -u | sed -n 's/^\([^ ]*\) .*/  \1/p' | sort -u | head -20; return 1; }
  }
  still_target() {   # and the app too?
    still_code || return 1
    [ "$(inventory "$APPP")" = "$BUILT" ] && [ "$(app_revision)" = "$TARGET" ] || { echo "the app is not the one this install built"; return 1; }
  }
  # Swap two names in one step, so that there is never a moment without an app.
  swap_names() {
    /usr/bin/python3 -I -S -c '
import ctypes, os, sys
a, b = map(os.fsencode, sys.argv[1:3])
c = ctypes.CDLL(None)
r = c.renamex_np(a, b, 2) if sys.platform == "darwin" else c.renameat2(-100, a, -100, b, 2)
sys.exit(0 if r == 0 else 1)
' "$1" "$2" 2>/dev/null
  }
  # One checksum for a whole folder: every path, its type, its permissions,
  # where a link points, and what a file holds. Fails if anything is unreadable.
  inventory() {
    local all
    all=$(cd "$1" && find . -type d && find . -type l -exec sh -c 'printf "%s -> %s\n" "$1" "$(readlink "$1")"' _ {} \; \
      && find . ! -type d ! -type l ! -type f \
      && for m in 4000 2000 1000 400 200 100 40 20 10 4 2 1; do find . ! -type l -perm -$m -exec printf "$m %s\n" {} + || exit 1; done \
      && find . -type f -exec shasum -a 256 {} +) || return 1
    [ -n "$all" ] && printf '%s\n' "$all" | LC_ALL=C sort | shasum -a 256 | cut -c1-64
  }
  # Restart every service and wait until each one runs as a new process. A
  # service that did not restart still answers its health check with old code.
  # Status 0 only when all did; otherwise NOTUP names the others.
  restart_services() {
    local s p i old=""; NOTUP=""
    pid_of() { launchctl print "gui/$UIDN/com.mortimer.$1" 2>/dev/null | sed -n 's/^[[:space:]]*pid = \([0-9][0-9]*\).*/\1/p' | head -1; }
    for s in $SERVICES; do
      p=$(pid_of $s); old="$old $s=$p "
      if launchctl kickstart -k gui/$UIDN/com.mortimer.$s; then echo "restarted $s"; else NOTUP="$NOTUP $s"; fi
    done
    [ -z "$NOTUP" ] || return 1
    for i in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15; do
      NOTUP=""
      for s in $SERVICES; do
        p=$(pid_of $s); [ -n "$p" ] || { NOTUP="$NOTUP $s"; continue; }
        case "$old" in *" $s=$p "*) NOTUP="$NOTUP $s";; esac
      done
      [ -n "$NOTUP" ] || return 0
      sleep 2
    done
    return 1
  }
  # Only one install or rollback at a time. $1 lease, $2 marker, $3 what this
  # rollback's marker says. A lease left by a dead process is taken over only
  # when the marker names this same backup.
  take_lease() {
    local pid started seen
    if ! mkdir -m 700 "$1" 2>/dev/null; then
      seen=$(cat "$1/owner.json" 2>/dev/null)
      pid=$(sed -n 's/.*"main_pid": *"\([0-9][0-9]*\)".*/\1/p' "$1/owner.json" 2>/dev/null)
      started=$(sed -n 's/.*"started": *"\([^"]*\)".*/\1/p' "$1/owner.json" 2>/dev/null)
      [ -n "$pid" ] || { echo "another install or rollback holds $1"; return 1; }
      if kill -0 "$pid" 2>/dev/null && [ "$(LC_ALL=C ps -o lstart= -p "$pid")" = "$started" ]; then
        echo "another install or rollback is running (process $pid)"; return 1
      fi
      [ "$(cat "$2" 2>/dev/null)" = "$3" ] || { echo "a stopped install or rollback of another backup left $1. Its way back: $(cat "$2" 2>/dev/null || echo "none recorded")"; return 1; }
      mkdir "$1/takeover" 2>/dev/null || { echo "another rollback is taking over $1"; return 1; }
      [ "$(cat "$1/owner.json")" = "$seen" ] || { rmdir "$1/takeover"; echo "another rollback took over $1"; return 1; }
    fi
    (umask 077; printf '{"token": "rollback", "main_pid": "%s", "started": "%s"}\n' $$ "$(LC_ALL=C ps -o lstart= -p $$)" > "$1/owner.json") || return 1
    [ ! -d "$1/takeover" ] || rmdir "$1/takeover"
  }
  # Put commit $3 and its app back from backup $2, in checkout $1. $4 is the
  # checksum of code.tgz and $5 the inventory of the app, both kept outside the
  # backup's own files. Used here and, as the same text, in ROLLBACK.sh.
  # Status 0 only when code and app are proven.
  # Nothing is overwritten: files are moved into the backup first, and git and
  # mv are told not to replace what is there. Untracked files that still exist
  # stay as they are, because an install never changes them.
  restore_files() {
    local c="$1" rb="$2" prior="$3" arc="$4" id="$5" bad=0 keep=0 stamp app new st saved list p try report
    report="docs/acceptance/adaptive-interface/P2-latency.json"
    stamp="$(date +%Y%m%d-%H%M%S)-$$"; saved="$rb/replaced-$stamp.files/0"; list="$rb/replaced-$stamp.list"
    app="$c/macos/MortimerHost/.build/MortimerHost.app"; new="$c/macos/MortimerHost/.build/restoring-$stamp.app"
    st="$c/macos/MortimerHost/.build/unpack-$stamp"
    aside() { [ ! -e "$c/$1" ] && [ ! -L "$c/$1" ] || { mkdir -p "$(dirname "$saved/$1")" && [ ! -e "$saved/$1" ] && mv "$c/$1" "$saved/$1"; }; }
    # 1. Everything that can refuse, before the first change.
    [[ "$prior" =~ ^[0-9a-f]{40}$ ]] || { echo "RESTORE: no valid earlier commit -- nothing was touched"; return 1; }
    [ "$(shasum -a 256 "$rb/code.tgz" | cut -c1-64)" = "$arc" ] && [ "$(inventory "$rb/MortimerHost.app")" = "$id" ] \
      || { echo "RESTORE: the backup in $rb is not the one that was made -- nothing was touched"; return 1; }
    mkdir -p "$st" && tar -C "$st" -xpzf "$rb/code.tgz" && ditto "$rb/MortimerHost.app" "$new" && [ "$(inventory "$new")" = "$id" ] \
      || { rm -rf "$st" "$new"; echo "RESTORE: the backup could not be unpacked -- nothing was touched"; return 1; }
    git -C "$c" rev-parse HEAD > "$rb/replaced-$stamp.commit" \
      && git -C "$c" diff --binary HEAD > "$rb/replaced-$stamp.patch" \
      && git -C "$c" diff --binary --cached HEAD > "$rb/replaced-$stamp.patch-staged" \
      && git -C "$c" diff --name-only -z HEAD > "$list" \
      && { [ ! -e "$c/.env" ] || { cp -p "$c/.env" "$rb/replaced-$stamp.env" && cmp -s "$c/.env" "$rb/replaced-$stamp.env"; }; } \
      || { rm -rf "$st" "$new"; echo "RESTORE: what is in production now could not be saved -- nothing was touched"; return 1; }
    # 2. Code. Move edited files into the backup, then let git write only where
    # nothing is in the way. An edit that arrives meanwhile makes git refuse.
    for try in 1 2 3; do
      saved="$rb/replaced-$stamp.files/$try"
      git -C "$c" diff --name-only -z HEAD > "$list" && git -C "$c" diff --name-only -z --diff-filter=A HEAD "$prior" >> "$list" || break
      while IFS= read -r -d '' p; do aside "$p" || { bad=1; echo "RESTORE: could not move $p into the backup"; }; done < "$list"
      [ $bad = 0 ] && git -C "$c" reset -q HEAD && git -C "$c" checkout -q --no-overwrite-ignore --detach "$prior" && break
    done
    git -C "$c" checkout-index -q -a   # writes only files that are missing
    # 3. The settings and the app's report as they were, and untracked files
    # that are gone. An untracked file that is there stays.
    for p in .env "$report"; do
      [ -e "$st/$p" ] && ! cmp -s "$st/$p" "$c/$p" || continue
      aside "$p" && mkdir -p "$(dirname "$c/$p")" && mv -n "$st/$p" "$c/$p" && [ ! -e "$st/$p" ] || { bad=1; echo "RESTORE: could not put back $p"; }
    done
    (cd "$st" && find . ! -type d -print0) > "$list" || bad=1
    while IFS= read -r -d '' p; do
      p="${p#./}"
      if [ ! -e "$c/$p" ] && [ ! -L "$c/$p" ]; then
        mkdir -p "$(dirname "$c/$p")" && mv -n "$st/$p" "$c/$p" || { bad=1; echo "RESTORE: could not put back $p"; }
      elif [ "$p" != .env ] && [ "$p" != "$report" ] && ! cmp -s "$st/$p" "$c/$p" && ! git -C "$c" ls-files --error-unmatch -- "$p" >/dev/null 2>&1; then
        echo "kept the current $p (the older copy is in $rb/code.tgz)"
      fi
    done < "$list"
    rm -rf "$st"; rm -f "$list"
    [ "$(git -C "$c" rev-parse --verify 'HEAD^{commit}')" = "$prior" ] && git -C "$c" diff --quiet "$prior" -- . ":(exclude)$report" \
      || { bad=1; echo "RESTORE: the code is not ${prior:0:7}"; }
    # 4. App. If this is stopped between two moves, the backup is still whole
    # and running ROLLBACK.sh again finishes it.
    if [ "$(inventory "$app" 2>/dev/null)" = "$id" ]; then
      :   # it is the old app already, as after a failed build: leave it alone
    elif [ ! -e "$app" ]; then
      mv "$new" "$app" || { bad=1; echo "RESTORE: could not put the old app in place"; }
    elif swap_names "$new" "$app"; then   # $new now holds the replaced app
      mv "$new" "$rb/replaced-$stamp.app" || { keep=1; echo "note: the replaced app stays in $new"; }
    elif ! mv "$app" "$rb/replaced-$stamp.app"; then
      bad=1; echo "RESTORE: could not move the current app aside; it is still in place"
    elif ! mv "$new" "$app"; then
      bad=1; echo "RESTORE: could not put the old app in place"
      mv "$rb/replaced-$stamp.app" "$app"
    fi
    [ "$(inventory "$app")" = "$id" ] || { bad=1; echo "RESTORE: the installed app is not the old one"; }
    [ $keep = 1 ] || rm -rf "$new"
    [ $bad = 0 ] && echo "code and app are back on ${prior:0:7}. What they replaced is in $rb/replaced-$stamp.*"
    return $bad
  }
  UIDN=$(id -u)
  SERVICES="vault bot extractor admin costs"
  UNFINISHED="$RBROOT/unfinished-install"; STAGE=before
  interrupted() {   # $1 signal
    trap '' INT TERM HUP PIPE
    # Nothing reads our output any more. Say so before anything is read into a
    # variable: this can run before the second line of echo.
    [ "$1" != PIPE ] || { exec >> "$LOG" 2>&1; echo "the output was closed; the rest is only in this log"; }
    builtin echo > /dev/null   # another signal can be handled first, before PIPE
    case "$STAGE" in
      before)  die "interrupted ($1) -- nothing installed";;
      changed) undo "interrupted ($1)";;
      *)       die "interrupted ($1) while the services were restarting. The new code is installed. To go back: $RB/ROLLBACK.sh";;
    esac
  }
  for sig in INT TERM HUP PIPE; do trap "interrupted $sig" $sig; done
  [ ! -e "$UNFINISHED" ] || die "an earlier install did not finish -- nothing changed. To go back: $(cat "$UNFINISHED")"

  say "0. target"
  git -C "$HERE" fetch -q origin || die "fetch failed"
  if [ -n "$PIN" ]; then
    # rev-parse accepts any 40 hex digits, so ask for the commit itself.
    BRANCH=next; TARGET=$PIN
    git -C "$HERE" cat-file -e "$TARGET^{commit}" 2>/dev/null || die "no such commit: $TARGET"
    git -C "$HERE" merge-base --is-ancestor "$TARGET" origin/next || die "$TARGET is not on origin/next"
  else
    BRANCH=main; TARGET=$(git -C "$HERE" rev-parse origin/main)
  fi
  SHORT=${TARGET:0:7}
  git -C "$HERE" log -1 --format="origin/$BRANCH"': %h %ad %s' --date=format:'%m-%d %H:%M' "$TARGET"
  git -C "$HERE" merge-base --is-ancestor 88b206f "$TARGET" || die "origin/$BRANCH does not contain #80 (88b206f)"
  # A target without the installed build would remove work: main did not
  # contain the next build installed on 23 Dec.
  INSTALLED=$(git -C "$C" rev-parse --verify 'HEAD^{commit}') || die "cannot read the installed commit in $C"
  git -C "$HERE" merge-base --is-ancestor "$INSTALLED" "$TARGET" 2>/dev/null \
    || die "origin/$BRANCH at $SHORT does not contain the installed build ${INSTALLED:0:7} -- nothing changed. To go back a build, use its ROLLBACK.sh"
  [ -x "$PY" ] || die "production venv python missing: $PY"
  if [ "$HELD" = 1 ]; then
    held_python preflight "$C" "$SOURCE_PATH" "$HERE" "$TARGET" "$APPROVAL" || die "held preflight refused"
  else
    held_python legacy "$C" "$SOURCE_PATH" || die "shutdown or disabled services require --install-held"
  fi
  # A zero-byte index.lock left by a crashed/sandboxed git blocks every checkout
  # (23 Sep: production had one dated 11 Sep). Remove it only when it is empty,
  # older than 10 minutes, and no git process is running; otherwise stop.
  LOCK="$C/.git/index.lock"
  if [ -e "$LOCK" ]; then
    if [ ! -s "$LOCK" ] && [ -n "$(find "$LOCK" -mmin +10 2>/dev/null)" ] && ! pgrep -x git >/dev/null; then
      echo "removing stale production lock: $(ls -l "$LOCK" | awk '{print $6,$7,$8}') (0 bytes, no git running)"
      rm -f "$LOCK" || die "could not remove $LOCK"
    else
      die "$LOCK exists and is not clearly stale (non-empty, recent, or git is running) -- check it by hand"
    fi
  fi
  production_is "$INSTALLED" || die "move that work out of ~/jarvis-voice-ai-clean (commit it on a branch in its own worktree) before deploying -- nothing changed"
  APPP="$C/macos/MortimerHost/.build/MortimerHost.app"
  app_revision() { /usr/libexec/PlistBuddy -c 'Print :MortimerSourceRevision' "${1:-$APPP}/Contents/Info.plist" 2>/dev/null; }
  # The backup pairs this app with this commit. A mixed pair is no way back.
  [ "$(app_revision)" = "$INSTALLED" ] || die "the installed app was built from '$(app_revision)', not from the installed code ${INSTALLED:0:7} -- nothing changed"
  APPID=$(inventory "$APPP") && [ -n "$APPID" ] || die "the installed app cannot be read -- nothing changed"
  same_app() { [ "$(inventory "$APPP")" = "$APPID" ] && [ "$(app_revision)" = "$INSTALLED" ]; }
  # Without the one-step swap there would be a moment with no app.
  can_swap() {
    local d="$C/macos/MortimerHost/.build/swap-check-$$" ok=1
    mkdir "$d" && mkdir "$d/a" "$d/b" && : > "$d/a/x" && swap_names "$d/a" "$d/b" && [ -e "$d/b/x" ] && ok=0
    rm -rf "$d"; return $ok
  }
  can_swap || die "this disk or /usr/bin/python3 cannot replace the app in one step -- nothing changed"
  echo "production before: $(git -C "$C" log -1 --format='%h' ) (+ $(git -C "$C" status --porcelain | wc -l | tr -d ' ') uncommitted entries)"
  # ---------------------------------------------------------------- A. verify
  say "A. verify $SHORT in a throwaway worktree (no production change)"
  # Test-only assets. Check them before the long build. The bot and app never
  # read this variable, and the worker verifies every pinned file itself.
  HEARING_ASSETS="${HEARING_TEST_ASSETS:-}"
  case "$HEARING_ASSETS" in /*) ;; *) die "set HEARING_TEST_ASSETS to the absolute path of the pinned hearing assets";; esac
  [ -d "$HEARING_ASSETS/nano" ] && [ -x "$HEARING_ASSETS/nano-env/bin/python" ] || die "hearing assets incomplete: $HEARING_ASSETS"
  # A unique directory also isolates retries from older, unlocked runners.
  # Never remove an existing worktree as part of acquiring a new one.
  ROOT=$(cd "$RBROOT" && pwd -P) || die "rollback root unavailable"
  RUN=$(mktemp -d "$ROOT/verify-$SHORT.XXXXXXXX") || die "cannot create private run directory"
  V="$RUN/source"
  echo "Verification diagnostics: $RUN"
  git -C "$HERE" worktree add -q --detach "$V" "$TARGET" || die "worktree add failed"
  cd "$V" || die "verification checkout unavailable"
  [ "$(git rev-parse HEAD)" = "$TARGET" ] || die "wrong verification revision"
  [ ! -e .env ] && [ ! -e data/secrets.vault ] || die "verification checkout contains credentials"
  CLEAN_ENV=(env -i HOME="$HOME" PATH="/usr/bin:/bin:/usr/sbin:/sbin:/opt/homebrew/bin"
             USER="$(id -un)" LOGNAME="$(id -un)" SHELL=/bin/zsh LANG=en_US.UTF-8
             TMPDIR="${TMPDIR:-/tmp}" PYTHON_DOTENV_DISABLED=1 PYTHONDONTWRITEBYTECODE=1)
  OWNER="$V/macos/MortimerHost/.build/debug/PhoneRemoteAuthorityOwner"
  # Build the real process fixture before either package tries to use it.
  (cd macos/MortimerHost && "${CLEAN_ENV[@]}" swift build --product PhoneRemoteAuthorityOwner) \
    >"$RUN/owner.log" 2>&1 || die "phone helper build failed"
  [ -x "$OWNER" ] || die "missing phone helper"
  swift() {
    "${CLEAN_ENV[@]}" PHONE_REMOTE_AUTHORITY_PYTHON="$PY" PHONE_REMOTE_AUTHORITY_TEST_ROOT="$V" \
      PHONE_REMOTE_AUTHORITY_OWNER_BIN="$OWNER" swift "$@"
  }
  IMP=$(cd "$V" && "${CLEAN_ENV[@]}" "$PY" -c 'import jarvis,os;print(os.path.realpath(os.path.dirname(jarvis.__file__)))')
  case "$IMP" in "$V"/*) echo "python imports jarvis from the worktree: ok ($IMP)";; *) die "python imported jarvis from $IMP, not $V";; esac

  hearing_suite() {  # the complete JarvisKit suite, with the real loopback server behind it
    (cd "$V" && "${CLEAN_ENV[@]}" PHONE_REMOTE_AUTHORITY_PYTHON="$PY" PHONE_REMOTE_AUTHORITY_TEST_ROOT="$V" \
      PHONE_REMOTE_AUTHORITY_OWNER_BIN="$OWNER" JARVIS_VAULT_PATH="$RUN/unavailable.vault" \
      JARVIS_DB_PATH="$RUN/hearing.db" JARVIS_COSTS_DB="$RUN/hearing-costs.db" \
      "$PY" -B -m tests.evals.local_hearing_loopback "$HEARING_ASSETS" --suite)
  }

  swift_gate() {  # $1 package dir, $2 label -- capture once, judge the suite's own final tally
    local out final status=0
    # Write diagnostics as they arrive: a stalled/killed XCTest must not keep
    # its only evidence in a command-substitution buffer. A prior passing
    # subsuite tally never authorizes a failed or interrupted Swift process.
    if [ "$2" = jarviskit ]; then hearing_suite; else (cd "$V/$1" && swift test); fi \
      > "$LOGD/deploy-$2-$TS.txt" 2>&1 || status=$?
    out=$(cat "$LOGD/deploy-$2-$TS.txt") || die "$2 log unavailable"
    [ "$status" -eq 0 ] || die "$2 suite failed (exit $status; see deploy-$2-$TS.txt)"
    # No `echo | grep -q` under pipefail: grep -q exits at its first match and the
    # writer can die of SIGPIPE, turning a match into a non-zero pipeline (23 Sep:
    # a 250-test pass was stopped twice). Here-strings and [[ =~ ]] have no writer.
    final=$(grep -E 'Executed [0-9]+ tests?,' <<< "$out" | tail -1); echo "$final"
    # MortimerHost also runs PhoneRemoteAuthorityTests. The last tally
    # alone cannot prove that the first suite ran without skips.
    if grep -qE "$ERR_RE|Test (Case|Suite) .* (skipped|failed)|[1-9][0-9]* tests? skipped|(with|and) [1-9][0-9]* failures?|[✘↷] .*([Ff]ailed|skipped)" <<< "$out"; then
      die "$2 suite failed or skipped tests"
    fi
    [[ "$final" =~ Executed\ [1-9][0-9]*\ tests?,\ with\ 0\ failures ]] || die "$2 suite produced no complete passing tally: $final"
    local suites suite
    case "$2" in
      jarviskit)    suites=JarvisKit;;
      mortimerhost) suites="PhoneRemoteAuthority MortimerHost";;
      phonecore)    suites=MortimerPhoneCore;;
      orb)          suites=MortimerOrbRendering;;
      *)            suites="";;
    esac
    for suite in $suites; do
      grep -A1 -E "^Test Suite '$suite(Package)?Tests[.]xctest' passed" <<< "$out" \
        | grep -E 'Executed [1-9][0-9]* tests?, with 0 failures' >/dev/null || die "$suite tally missing"
    done
    if [ "$2" = jarviskit ]; then
      # A tally cannot show that the hearing case ran. Require its own result
      # and the server's record of all five events, each exactly once.
      local hearing_case hearing_events
      hearing_case=$(grep -cE "^Test Case '-\[JarvisKitTests[.]NativeAudioTransportTests testSyntheticHearingLoopback\]' passed " <<< "$out")
      hearing_events=$(grep -cxF 'PASS ready public private revoked typed' <<< "$out")
      [ "$hearing_case" = 1 ] && [ "$hearing_events" = 1 ] || die "jarviskit hearing loopback did not complete"
    fi
  }
  echo "JarvisKit:";    swift_gate macos/JarvisKit jarviskit
  echo "MortimerHost:"; swift_gate macos/MortimerHost mortimerhost
  echo "MortimerPhoneCore:"; swift_gate ios/MortimerPhoneCore phonecore
  echo "MortimerOrbRendering:"; swift_gate shared/MortimerOrbRendering orb
  # Only pass operator-selected paths to the verifier. It starts each
  # test group with an independent allowlist, never the whole environment.
  "${CLEAN_ENV[@]}" RUN_LIVE="${RUN_LIVE:-}" \
    JARVIS_CLAUDE_SUBSCRIPTION_COMMAND="${JARVIS_CLAUDE_SUBSCRIPTION_COMMAND:-}" \
    JARVIS_TOOL_MENU_DIR="${JARVIS_TOOL_MENU_DIR:-}" \
    JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT="${JARVIS_SUBSCRIPTION_TOOL_CAPABILITY_RECEIPT:-}" \
    "$PY" -I -B "$V/scripts/deploy_verify.py" "$RUN" || die "incomplete Python verification (see $RUN)"
  [ "$(git rev-parse HEAD)" = "$TARGET" ] && git diff --quiet HEAD -- || die "verification checkout changed"
  cd "$HERE" || die "deployment checkout unavailable"
  git -C "$HERE" worktree remove --force "$V" || die "cannot release verification worktree"
  echo "verification worktree removed"

  # -------------------------------------------------------------- B. snapshot
  # The tests took a long time. Check again before making the backup.
  production_is "$INSTALLED" || die "production changed during the tests -- nothing installed"
  same_app || die "the installed app changed during the tests -- nothing installed"
  RB="$HOME/MortimerRollback/release-$SHORT-$TS"
  say "B. rollback snapshot -> $RB"
  mkdir -p "$RB" && chmod 700 "$RB" || die "cannot create $RB"
  PRIOR=$INSTALLED
  git -C "$C" status --porcelain > "$RB/prior-status.txt" || die "could not record production's status -- nothing installed"
  git -C "$C" diff > "$RB/prior-tracked-changes.patch" || die "could not record production's changes -- nothing installed"
  "$PY" - "$C/data" "$RB" "$HELD" <<'PYB' || die "database backup failed"
import sqlite3, sys, hashlib, json, pathlib
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2]); held = sys.argv[3] == "1"
meta = {}
for name in ("jarvis.db", "costs.db"):
    s = src / name
    if not s.exists(): continue
    d = dst / name
    with sqlite3.connect(s) as a, sqlite3.connect(d) as b: a.backup(b)   # consistent online snapshot
    meta[name] = {"sha256": hashlib.sha256(d.read_bytes()).hexdigest(), "bytes": d.stat().st_size}
with sqlite3.connect(dst / "jarvis.db") as c:
    meta["conversations"] = c.execute("select count(*), max(id) from conversations").fetchone()
    meta["memories"] = c.execute("select count(*) from memories").fetchone()[0]
    meta["memories_columns"] = len(c.execute("pragma table_info(memories)").fetchall())
    meta["extraction_cursor"] = c.execute("select * from memory_extraction_cursor").fetchall()
(dst / "db-backup.json").write_text(json.dumps(meta, indent=1)); (dst / "db-backup.json").chmod(0o600)
print("consistent database snapshots saved" if held else json.dumps(meta))
PYB
  if [ "$HELD" = 1 ]; then
    tar -C "$C" --exclude './.env' --exclude './.env.*' --exclude '*/.env' --exclude '*/.env.*' \
      --exclude '*/.venv' --exclude '*/data' --exclude '*/logs' --exclude '*.db' --exclude '*.db-wal' \
      --exclude '*.db-shm' --exclude '*.sqlite' --exclude '*.sqlite3' --exclude ./.git --exclude ./.venv --exclude ./data --exclude ./logs \
      --exclude './macos/*/.build' --exclude '*/node_modules' --exclude '*/__pycache__' \
      -czf "$RB/code.tgz" .
  else
    tar -C "$C" --exclude ./.git --exclude ./.venv --exclude ./data --exclude ./logs \
      --exclude './macos/*/.build' --exclude '*/node_modules' --exclude '*/__pycache__' \
      -czf "$RB/code.tgz" .
  fi || die "code tarball failed"
  ditto "$APPP" "$RB/MortimerHost.app" \
    && [ "$(inventory "$RB/MortimerHost.app")" = "$APPID" ] \
    || die "the app was not copied completely -- nothing installed"
  # Kept in ROLLBACK.sh, not beside the files they describe.
  ARCSUM=$(shasum -a 256 "$RB/code.tgz" | cut -c1-64) && [[ "$ARCSUM" =~ ^[0-9a-f]{64}$ ]] \
    || die "could not record the archive's checksum -- nothing installed"
  # Unpack the archive once and compare it with the commit, so that a backup
  # that cannot restore the code stops the install.
  mkdir "$RB/check" && tar -C "$RB/check" -xpzf "$RB/code.tgz" && cp "$C/.git/index" "$RB/check.index" \
    && (cd "$RB/check" && GIT_INDEX_FILE="$RB/check.index" git --git-dir="$C/.git" --work-tree="$RB/check" \
          diff --quiet "$PRIOR" -- . ":(exclude)$REPORT" ':(exclude)data') \
    || die "the code archive does not match ${PRIOR:0:7} -- nothing installed"
  if [ "$HELD" = 0 ] && [ -e "$C/.env" ]; then
    cmp -s "$C/.env" "$RB/check/.env" || die "the archive does not hold the current .env -- nothing installed"
  fi
  production_is "$PRIOR" || die "production changed while it was being backed up -- nothing installed"
  held_python compare "$C" "$SOURCE_PATH" "$RB" "$HELD" "$HERE" "$PRIOR" "$TARGET" \
    || die "a rollback would not restore production as it is now -- nothing installed"
  rm -rf "$RB/check" "$RB/check.index"
  [ "$(shasum -a 256 "$RB/code.tgz" | cut -c1-64)" = "$ARCSUM" ] || die "the code archive changed while it was checked -- nothing installed"
  echo "code.tgz $(du -h "$RB/code.tgz" | cut -f1), prior HEAD ${PRIOR:0:7}, code archive and app copy checked"
  if [ "$HELD" = 0 ]; then
  cat > "$RB/ROLLBACK.sh" <<RBEOF
#!/bin/bash
# Restore production to its state before the $SHORT deploy of $TS.
# Code/app rollback. The explicit --restore-db argument is unavailable in new scripts.
set -uo pipefail
if [ "\$#" -ne 0 ]; then
  echo "rollback accepts no arguments" >&2
  exit 2
fi
C="$C"; RB="$RB"; bad=""; UIDN=$UIDN; SERVICES="$SERVICES"
umask $(umask)   # as when the backup was compared; git uses it for the files it writes
LEASE="$RBROOT/.held-deploy.lock"; MARKER="$UNFINISHED"; OWN="\$RB/ROLLBACK.sh"
$(declare -f echo inventory swap_names restart_services take_lease restore_files)
trap '' INT TERM HUP PIPE   # finish what is started
take_lease "\$LEASE" "\$MARKER" "\$OWN" || { echo "ROLLBACK NOT STARTED -- nothing was touched"; exit 1; }
trap 'rm -f "\$LEASE/owner.json"; rmdir "\$LEASE" 2>/dev/null' EXIT
if [ -e "\$MARKER" ] && [ "\$(cat "\$MARKER")" != "\$OWN" ]; then
  echo "ROLLBACK NOT STARTED -- nothing was touched. Another install or rollback did not finish. Run this first: \$(cat "\$MARKER")"; exit 1
fi
echo "\$OWN" > "\$MARKER" || { echo "ROLLBACK NOT STARTED -- cannot write \$MARKER"; exit 1; }
osascript -e 'tell application id "com.mortimer.host" to quit' 2>/dev/null; sleep 3; pkill -x MortimerHost 2>/dev/null
restore_files "\$C" "\$RB" "$PRIOR" "$ARCSUM" "$APPID" || { echo "ROLLBACK INCOMPLETE -- see above. Services were not restarted. Backup: \$RB"; exit 1; }
if [ "\${1:-}" = "--restore-db" ]; then
  for s in $SERVICES; do launchctl bootout gui/$UIDN/com.mortimer.\$s 2>/dev/null; done
  cp "\$RB/jarvis.db" "\$C/data/jarvis.db"; rm -f "\$C/data/jarvis.db-wal" "\$C/data/jarvis.db-shm"
  for s in $SERVICES; do launchctl bootstrap gui/$UIDN ~/Library/LaunchAgents/com.mortimer.\$s.plist; done
else
  restart_services || bad="\$NOTUP"
fi
sleep 8; open "\$C/macos/MortimerHost/.build/MortimerHost.app" || bad="\$bad app"
[ -z "\$bad" ] || { echo "code and app files are back on ${PRIOR:0:7}, but these did not restart:\$bad. Run this again."; exit 1; }
rm -f "\$MARKER"
echo "rolled back to ${PRIOR:0:7} + prior local changes. Not checked: service health. Not restored: databases, com.mortimer.speech, creation times of files written again."
RBEOF
  [ $? -eq 0 ] && bash -n "$RB/ROLLBACK.sh" && grep -q '^echo "rolled back to' "$RB/ROLLBACK.sh" && chmod +x "$RB/ROLLBACK.sh" \
    || die "could not write $RB/ROLLBACK.sh -- nothing installed"
  echo "rollback script: $RB/ROLLBACK.sh"
  fi

  if [ "$HELD" = 1 ]; then
    held_python snapshot "$C" "$SOURCE_PATH" "$RB" "$HERE" "$TARGET" "$APPROVAL" || die "held rollback snapshot refused"
    held_python hold "$C" "$SOURCE_PATH" || die "hold changed before installation"
    held_python floor "$C" "$SOURCE_PATH" "$RB" || die "held policy changed before installation"
    held_python stop-app "$C" "$SOURCE_PATH" || die "app still active; no installation"
  fi

  # --------------------------------------------------------------- C. install
  say "C. install $SHORT into production (services still on the old code in memory)"
  restore_code() {
    if [ "$HELD" = 1 ]; then
      held_python rollback "$C" "$SOURCE_PATH" "$RB" || die "held rollback failed; do not use legacy restart"
      return 0
    fi
    restore_files "$C" "$RB" "$PRIOR" "$ARCSUM" "$APPID"; }
  git -C "$C" fetch -q origin || die "production fetch failed"
  undo() {   # $1 what went wrong. Restores, and says so only when that is proven.
    trap '' INT TERM HUP PIPE; STAGE=undoing   # finish what is started
    rm -rf "$MAKE"
    restore_code && rm -f "$UNFINISHED" && die "$1 -- production code and app restored; services were never restarted"
    die "$1 -- and RESTORING PRODUCTION WAS INCOMPLETE, see above. Services were never restarted. Backup: $RB"
  }
  production_is "$PRIOR" || die "production changed while it was being backed up -- nothing installed"
  # The target's own script makes the app, unchanged. Older ones delete the app
  # beside them before they make the new one, so it runs in a folder of its
  # own. `swift` still compiles in production: the app keeps that path in it.
  PKG="$C/macos/MortimerHost"; MAKE="$PKG/.build/making-$TS-$$"; MADE="$MAKE/MortimerHost/.build/MortimerHost.app"
  prepare_build() {
    local real; real=$(type -P swift) || { echo "swift not found"; return 1; }
    rm -rf "$PKG/.build"/making-*   # left by a killed install; the lease rules out a running one
    mkdir -p "$MAKE/bin" "$MAKE/MortimerHost/.build" && cp -R "$PKG/scripts" "$MAKE/MortimerHost/scripts" \
      && git -C "$C" show "$TARGET:macos/MortimerHost/scripts/bundle.sh" | cmp -s - "$MAKE/MortimerHost/scripts/bundle.sh" \
      && ln -s "$PKG/.build/debug" "$MAKE/MortimerHost/.build/debug" \
      && printf '#!/bin/bash\nexport PATH=%q\ncd %q && exec %q "$@"\n' "$PATH" "$PKG" "$real" > "$MAKE/bin/swift" && chmod +x "$MAKE/bin/swift"
  }
  same_app || die "the installed app changed while it was being backed up -- nothing installed"
  held_python unchanged "$C" "$SOURCE_PATH" "$RB" "$HELD" || die "production changed after the comparison -- nothing installed"
  if [ "$HELD" = 1 ]; then echo "$RB (held: use its ROLLBACK.sh)"; else echo "$RB/ROLLBACK.sh"; fi > "$UNFINISHED" \
    || die "could not record that an install is starting -- nothing installed"
  STAGE=changed
  unchanged() { STAGE=before; rm -f "$UNFINISHED"; die "$1"; }   # nothing of the new build is left
  # The backup holds the app's report. Then no -f: git itself refuses to
  # overwrite an edit or an untracked file that appeared after the check.
  git -C "$C" checkout -q HEAD -- "$REPORT" 2>/dev/null
  CO=$(LC_ALL=C git -C "$C" checkout -q --no-overwrite-ignore --detach "$TARGET" 2>&1) || {
    echo "$CO"
    case "$CO" in *"would be overwritten by checkout"*) unchanged "production changed at the last moment -- nothing installed";; esac
    undo "production checkout failed"; }
  # A commit made in that moment would now be reachable only from the reflog.
  LAST=$(git -C "$C" rev-parse --verify 'HEAD@{1}^{commit}') || undo "cannot tell which commit the checkout replaced"
  [ "$LAST" = "$PRIOR" ] || {
    git -C "$C" checkout -q --detach "$LAST" && unchanged "production moved to ${LAST:0:7} at the last moment -- it is back on that commit, nothing installed"
    die "production had moved to $LAST at the last moment and could not be put back. The app is unchanged. Backup: $RB"; }
  TIMES=$(source_times) || undo "production's files cannot be read"
  # An edit git could carry over is still there. Take the code back, keep the edit.
  production_is "$TARGET" || {
    git -C "$C" checkout -q --detach "$PRIOR" && unchanged "production changed during the checkout -- the edits were kept and the code is back on ${PRIOR:0:7}"
    die "production changed during the checkout and could not be moved back. The edits are untouched. Backup: $RB"; }
  echo "production now: $(git -C "$C" log -1 --format='%h %s')"
  echo "left untracked (not on main, kept):"; git -C "$C" status --porcelain | sed 's/^/  /'
  echo "building app..."
  prepare_build || undo "the build could not be prepared"
  BUILD=$(cd "$C" && PATH="$MAKE/bin:$PATH" MORTIMER_BUNDLE_LAUNCH=0 MORTIMER_SOURCE_REVISION="$TARGET" bash "$MAKE/MortimerHost/scripts/bundle.sh" debug 2>&1); BRC=$?
  echo "$BUILD" > "$LOGD/deploy-bundle-$TS.txt"; echo "$BUILD" | tail -3
  REV=$(app_revision "$MADE")
  [ $BRC -eq 0 ] && [ "$REV" = "$TARGET" ] || {
    undo "app build failed or bundle revision '$REV' != $TARGET"; }
  BUILT=$(inventory "$MADE") && [ -n "$BUILT" ] || undo "the new app cannot be read"
  # The build may have read a file that arrived, or an edit made, while it ran.
  still_code || undo "production changed during the app build"
  same_app || undo "the installed app changed during the app build"
  swap_names "$MADE" "$APPP" || undo "the new app could not replace the old one in one step"
  rm -rf "$MAKE"   # now holds the old app, which is also in the backup
  still_target || undo "production changed while the app was replaced"
  echo "bundle revision: $REV"
  # 0 is unchanged and 1 is changed. Anything else means git could not compare.
  git -C "$C" diff --quiet "$PRIOR" "$TARGET" -- services/mortimer-speech
  case $? in
    0) SPEECH=unchanged;;
    1) SPEECH=changed; echo "NOTE: services/mortimer-speech changed. This script does not restart com.mortimer.speech; restart it to load the change.";;
    *) SPEECH=unknown; echo "WARNING: could not tell whether services/mortimer-speech changed. This script does not restart com.mortimer.speech; check it by hand.";;
  esac

  if [ "$HELD" = 1 ]; then
    held_python installed "$C" "$SOURCE_PATH" "$RB" || { held_python quarantine "$C" "$SOURCE_PATH" || die "held quarantine failed; no automatic rollback"; die "installed-held proof failed; services quarantined"; }
    rm -f "$UNFINISHED"; trap - INT TERM HUP PIPE
    say "DONE -- installed-held; no service or app activation. Use only the frozen held rollback."
    return 0
  fi

  # ---------------------------------------------------------------- D. switch
  say "D. switch over"
  osascript -e 'tell application id "com.mortimer.host" to quit' 2>/dev/null; sleep 4
  pkill -x MortimerHost 2>/dev/null && sleep 2
  pgrep -x MortimerHost >/dev/null && die "an app instance is still running -- quit it and re-run from phase D by hand (see log)"
  still_target || undo "production changed before the services restarted"
  STAGE=switching
  restart_services || die "the new code is installed, but these services did not restart and may still run the old code:$NOTUP. To go back: $RB/ROLLBACK.sh"
  hcode() { curl -s -o /dev/null -m 3 -w '%{http_code}' "$1"; }
  ok=0
  for i in $(seq 1 30); do
    a=$(cd "$C" && "$PY" scripts/service_health.py admin)
    v=$(hcode http://127.0.0.1:8484/health)
    b=$(cd "$C" && "$PY" scripts/service_health.py bot)
    if [ "$a" = 200 ] && [ "$v" = 200 ] && { [ "$b" = 307 ] || [ "$b" = 200 ]; }; then ok=1; break; fi; sleep 2
  done
  echo "health: admin=$a vault=$v bot=$b"
  [ $ok = 1 ] || { for s in bot admin vault; do echo "--- $s log tail"; tail -5 "$C/logs/$s.launchd.log"; done;
    die "services did not come healthy in 60 s. Code is deployed. To roll back code+app: $RB/ROLLBACK.sh"; }
  open "$APPP"; sleep 6

  trap '' INT TERM HUP PIPE   # from here the receipt and the last line must agree
  LATE=""; still_target || LATE="production changed while the services restarted, so they may run code that is not $SHORT"
  "$PY" - "$C" "$RB" "$TARGET" "$LOGD" "$BRANCH" "$SPEECH" "$LATE" <<'PYD' || die "${LATE:-the final checks failed, see above}. To go back: $RB/ROLLBACK.sh"
import json, os, subprocess, sys, sqlite3, datetime, pathlib
C, RB, T, LOGS, BRANCH, SPEECH, LATE = sys.argv[1:8]; uid = subprocess.check_output(["id", "-u"], text=True).strip()
def pid(label):
    out = subprocess.run(["launchctl", "print", f"gui/{uid}/com.mortimer.{label}"], capture_output=True, text=True).stdout
    return next((int(l.split("=")[1]) for l in out.splitlines() if l.strip().startswith("pid =")), None)
def cwd(p):
    if not p: return None
    out = subprocess.run(["lsof", "-a", "-d", "cwd", "-p", str(p), "-Fn"], capture_output=True, text=True).stdout
    return next((l[1:] for l in out.splitlines() if l.startswith("n")), None)
procs = {}
for s in ("vault", "bot", "extractor", "admin", "costs"):
    p = pid(s); procs[s] = {"pid": p, "working_directory": cwd(p)}
app = subprocess.run(["pgrep", "-x", "MortimerHost"], capture_output=True, text=True).stdout.split()
exe = subprocess.run(["ps", "-o", "command=", "-p", app[0]], capture_output=True, text=True).stdout.strip() if app else None
procs["app"] = {"pid": int(app[0]) if app else None, "executable": exe}
with sqlite3.connect(f"file:{C}/data/jarvis.db?mode=ro", uri=True) as c:
    db = {"path": f"{C}/data/jarvis.db", "conversations": c.execute("select count(*),max(id) from conversations").fetchone(),
          "memories": c.execute("select count(*) from memories").fetchone()[0],
          "memories_columns": len(c.execute("pragma table_info(memories)").fetchall()),
          "extraction_cursor": c.execute("select * from memory_extraction_cursor").fetchall()}
# scripts/run_kb.sh cds into services/mortimer-vault by design (line 18), so a
# service is "in production" when its cwd is the checkout or a folder inside it.
inside = lambda d: bool(d) and (d == C or d.startswith(C + "/"))
problems = [f"{s} cwd is {v['working_directory']}" for s, v in procs.items() if s != "app" and not inside(v["working_directory"])]
if LATE: problems.insert(0, LATE)
if not exe or not exe.startswith(f"{C}/macos/MortimerHost/.build/MortimerHost.app/"): problems.append(f"app executable is {exe}")
r = {"status": "deployed" if not problems else "deployed-with-problems", "problems": problems,
     "deployed_at": datetime.datetime.now().astimezone().isoformat(timespec="seconds"),
     "source_branch": BRANCH, "speech_code_since_prior": SPEECH, "main_revision": T, "production_head": subprocess.check_output(["git", "-C", C, "rev-parse", "HEAD"], text=True).strip(),
     "bundle_source_revision": subprocess.check_output(["/usr/libexec/PlistBuddy", "-c", "Print :MortimerSourceRevision",
                                f"{C}/macos/MortimerHost/.build/MortimerHost.app/Contents/Info.plist"], text=True).strip(),
     "processes": procs, "database": db, "rollback": {"directory": RB, "script": f"{RB}/ROLLBACK.sh",
     "db_backup": json.loads(pathlib.Path(RB, "db-backup.json").read_text())}}
if r["production_head"] != T or r["bundle_source_revision"] != T:
    problems.append("the code or the app is not the target"); r["status"] = "deployed-with-problems"
out = json.dumps(r, indent=1); print(out, flush=True)
# Both receipts or none, so that a failure here leaves no claim behind.
paths = [pathlib.Path(LOGS, f"deployment-receipt-{T[:7]}.json"), pathlib.Path(RB, "deployment-receipt.json")]
try:
    for p in paths: p.with_suffix(".tmp").write_text(out)
    for p in paths: os.replace(p.with_suffix(".tmp"), p)
except OSError:
    for p in paths: p.unlink(missing_ok=True)
    raise
sys.exit(1 if problems else 0)
PYD
  rm -f "$UNFINISHED"; trap - INT TERM HUP PIPE
  say "DONE -- $SHORT deployed. Receipt in $RB and $LOGD. Rollback: $RB/ROLLBACK.sh. Speech code since ${PRIOR:0:7}: $SPEECH (the running speech service was not checked)."
}

main "$@"; exit $?
