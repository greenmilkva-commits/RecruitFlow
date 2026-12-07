"""Read-only publication scan. Reports categories/paths, never matched values.

Checks current files, Git index and every available Git blob (including dangling
objects), with fingerprints from local credentials and existing non-demo records.
This is a heuristic gate, not a proof that arbitrary personal prose is absent.
"""
import json
import os
from pathlib import Path
import re
import sqlite3
import subprocess

ROOT=Path(__file__).resolve().parents[1]


def git(*args):
    return subprocess.check_output(['git',*args],cwd=ROOT,stderr=subprocess.DEVNULL)


def sensitive_path(name):
    p=Path(name.replace('\\','/'))
    low=name.lower().replace('\\','/')
    if p.name=='.env.example':
        return False
    return (p.name=='.env' or p.name.startswith('.env.') or '.venv' in p.parts
        or any(part in {'data','logs','backups','__pycache__','.pytest_cache'} for part in p.parts)
        or any(marker in low for marker in ('.session','.sqlite','.log'))
        or p.suffix.lower() in {'.db','.key','.pem','.p12','.pfx','.bak','.backup','.tmp','.temp','.zip','.gz','.tar','.pyc'}
        or p.name in {'access-password.txt','dialog-state.json'})


def local_fingerprints():
    values=[]
    env=ROOT/'.env'
    if env.exists():
        for line in env.read_text(encoding='utf-8-sig').splitlines():
            key,sep,value=line.partition('=')
            if sep and any(tag in key.upper() for tag in ('API_ID','API_HASH','TOKEN','PASSWORD','PHONE','TEST_CHATS')):
                for part in value.strip().strip('\"\'').split(','):
                    if len(part.strip())>=5:
                        values.append(('local_credential_or_identifier',part.strip().encode()))
    data=ROOT/'data'
    if data.exists():
        for path in data.rglob('*'):
            if path.is_file() and (path.name=='access-password.txt' or path.suffix=='.key'):
                value=path.read_bytes().strip()
                if len(value)>=16:
                    values.append(('local_password_or_key',value))
        for path in data.rglob('recruitflow.sqlite3'):
            if 'demo' in path.relative_to(data).parts:
                continue
            conn=sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)
            try:
                exists=conn.execute("SELECT 1 FROM sqlite_master WHERE name='candidates'").fetchone()
                if exists:
                    for name,email,telegram_id,experience in conn.execute(
                            "SELECT name,email,telegram_id,experience FROM candidates WHERE source!='demo'"):
                        for value in (email,str(telegram_id) if telegram_id else None,
                                      name if len(name)>=10 and ' ' in name else None,
                                      experience if len(experience)>=32 else None):
                            if value and len(value)>=8:
                                values.append(('existing_candidate_value',value.encode()))
            finally:
                conn.close()
    return values


PATTERNS={
    'private_key':re.compile(rb'-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----'),
    'telegram_bot_token':re.compile(rb'\b\d{8,12}:[A-Za-z0-9_-]{30,50}\b'),
    'literal_api_hash':re.compile(rb'(?i)(?:TELEGRAM_API_HASH|api_hash)\s*[:=]\s*[\"\']([a-f0-9]{32})[\"\']'),
    'sqlite_binary':re.compile(rb'^SQLite format 3\x00'),
}


def main():
    fingerprints=local_fingerprints()
    findings=[]
    private_count=0
    checked=set()
    def inspect(data,scope,path):
        for category,value in fingerprints:
            if value in data:
                findings.append({'scope':scope,'path':path,'category':category})
        for category,pattern in PATTERNS.items():
            if pattern.search(data):
                findings.append({'scope':scope,'path':path,'category':category})

    for parent,dirs,files in os.walk(ROOT):
        dirs[:]=[d for d in dirs if d not in {'.git','.venv','__pycache__','.pytest_cache'}]
        for filename in files:
            path=Path(parent)/filename
            relative=path.relative_to(ROOT).as_posix()
            ignored=subprocess.run(['git','check-ignore','--quiet','--',relative],cwd=ROOT).returncode==0
            if sensitive_path(relative):
                if ignored:
                    private_count+=1
                    # Logs should not contain credentials or existing candidate data even locally.
                    if '.log' in filename.lower():
                        inspect(path.read_bytes(),'private_log',relative)
                    continue
                findings.append({'scope':'working_tree','path':relative,'category':'unignored_private_file'})
            if path.stat().st_size<=5_000_000:
                inspect(path.read_bytes(),'working_tree',relative)
                checked.add(relative)
            else:
                findings.append({'scope':'working_tree','path':relative,'category':'unscanned_large_file'})
    index=git('ls-files','--stage','-z').split(b'\0')
    indexed=0
    for item in index:
        if not item:
            continue
        meta,path=item.split(b'\t',1)
        oid=meta.split()[1].decode()
        name=path.decode('utf-8')
        indexed+=1
        if sensitive_path(name):
            findings.append({'scope':'index','path':name,'category':'tracked_private_file'})
        inspect(git('cat-file','blob',oid),'index',name)
    commits=git('rev-list','--all','--reflog').decode().splitlines()
    blob_paths={}
    for commit in commits:
        for item in git('ls-tree','-r','-z',commit).split(b'\0'):
            if not item:
                continue
            meta,path=item.split(b'\t',1)
            if meta.split()[1]!=b'blob':
                continue
            oid=meta.split()[2].decode()
            name=path.decode('utf-8')
            blob_paths.setdefault(oid,name)
            if sensitive_path(name):
                findings.append({'scope':'history','path':name,'category':'historical_private_file'})
    blobs=0
    for entry in git('cat-file','--batch-all-objects','--batch-check=%(objectname) %(objecttype)').decode().splitlines():
        oid,kind=entry.split()
        if kind=='blob':
            blobs+=1
            inspect(git('cat-file','blob',oid),'git_object',blob_paths.get(oid,'<unreferenced blob>'))
    # No matched content, identifiers, plaintext secrets, or fingerprint hashes in output.
    unique={json.dumps(item,sort_keys=True):item for item in findings}
    report={'working_files_checked':len(checked),'protected_local_files':private_count,
            'index_entries_checked':indexed,'available_commits_checked':len(set(commits)),
            'git_blobs_checked_including_unreferenced':blobs,'findings':list(unique.values()),
            'publication_gate':'NOT READY' if findings else 'READY'}
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 1 if findings else 0


if __name__=='__main__':
    raise SystemExit(main())
