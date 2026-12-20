"""Read Compose service identities only. Never emit environment, secrets or config bodies."""
import json, os, pathlib, subprocess, sys
from concurrent.futures import ThreadPoolExecutor
root = pathlib.Path(sys.argv[1]).expanduser().resolve()
found = []
for folder, dirs, files in os.walk(root):
    dirs[:] = sorted(d for d in dirs if d not in {'_archive', '_backups', 'startup', '.git', 'node_modules'} and not d.startswith('.'))
    relative = pathlib.Path(folder).relative_to(root)
    if len(relative.parts) > 2:
        dirs[:] = []; continue
    filename = next((n for n in ('compose.yaml', 'compose.yml', 'docker-compose.yaml', 'docker-compose.yml', 'compose.json', 'docker-compose.json') if n in files), None)
    if not filename: continue
    # Do not walk configuration/data trees beneath an identified project.
    dirs[:] = []
    found.append((folder, pathlib.Path(folder) / filename))

def resolve(item):
    folder, path = item
    entries = []
    try:
        # --profile '*' keeps services behind profiles (optional by design) in the
        # result; Compose before 2.20 rejects the wildcard, so retry without it.
        base = ['docker','compose','-f',str(path)]
        result = subprocess.run(base+['--profile','*','config','--format','json'], cwd=folder, capture_output=True, text=True, timeout=20)
        if result.returncode:
            result = subprocess.run(base+['config','--format','json'], cwd=folder, capture_output=True, text=True, timeout=20)
        if result.returncode:
            return [], str(path) + ': Compose configuration could not be resolved'
        config = json.loads(result.stdout)
        project = config.get('name', pathlib.Path(folder).name)
        for service, value in config.get('services', {}).items():
            entries.append({'project':project,'service':service,'name':value.get('container_name') or service,'image':value.get('image',''),'composeFiles':str(path),'composeWorkDir':folder,'profiles':value.get('profiles',[]),'missingBindPaths':[mount.get('source','') for mount in value.get('volumes',[]) if isinstance(mount,dict) and mount.get('type')=='bind' and (not os.path.exists(mount.get('source','')) or not os.access(mount.get('source',''),os.R_OK) or (os.path.isdir(mount.get('source','')) and not os.access(mount.get('source',''),os.X_OK)))],'links':[{'key':key,'label':label,'url':str((value.get('labels') or {}).get(key,''))} for key,label in [('org.opencontainers.image.source','Source repository'),('org.opencontainers.image.documentation','Documentation'),('org.opencontainers.image.url','Project'),('org.opencontainers.image.releases','Release notes'),('org.opencontainers.image.issues','Issue tracker')] if isinstance(value.get('labels'),dict) and (value.get('labels') or {}).get(key)]})
        return entries, None
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return [], str(path) + ': Compose discovery failed'

# Each project is an independent engine call; run a few at once, keep folder order.
with ThreadPoolExecutor(max_workers=4) as pool:
    results = list(pool.map(resolve, found))
print(json.dumps({'services':[e for entries, _ in results for e in entries],'errors':[err for _, err in results if err]}))
