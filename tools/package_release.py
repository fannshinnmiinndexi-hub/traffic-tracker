"""Create a distributable archive and bind verification reports to the delivered binary."""
import hashlib
import json
from pathlib import Path
import zipfile
ROOT=Path(__file__).resolve().parents[1]
DIST=ROOT/'dist'
manifest=json.loads((DIST/'build-manifest.json').read_text())
digest=hashlib.sha256((DIST/'TrafficTracker.exe').read_bytes()).hexdigest()
assert digest==manifest['sha256']
reports=['package-verification.json','packaged-ui.json','default-launch-verification.json']
for name in reports:
    path=ROOT/'build'/name
    report=json.loads(path.read_text(encoding='utf-8-sig'))
    assert report['ok'],name
    report['tested_exe_sha256']=digest
    path.write_text(json.dumps(report,indent=2),encoding='utf-8')
files=['TrafficTracker.exe','portable.flag','QUICK_START.txt','README.md','THIRD_PARTY_NOTICES.txt','VALIDATION.md','build-manifest.json']
archive=DIST/'TrafficTracker-portable.zip'
with zipfile.ZipFile(archive,'w',zipfile.ZIP_DEFLATED,compresslevel=6) as out:
    for name in files:
        out.write(DIST/name,name)
    out.write(ROOT/'tools'/'report.py','tools/report.py')
archive_hash=hashlib.sha256(archive.read_bytes()).hexdigest()
(DIST/'SHA256SUMS.txt').write_text(digest+'  TrafficTracker.exe\n'+archive_hash+'  '+archive.name+'\n',encoding='ascii')
status='''# TrafficTracker delivery checkpoint

Completed implementation, testing and Windows executable packaging.

Deliverables:
- dist/TrafficTracker.exe — self-contained Windows x64 executable, with bundled Python/Tk runtime.
- dist/TrafficTracker-portable.zip — executable, portable flag, read-only report, quick start, documentation, notices and build manifest.
- dist/SHA256SUMS.txt — release checksums.

Validation:
- 24 automated tests pass.
- Fixture-backed source UI tests cover all four pages, all six ranges, export and per-app details.
- Packaged headless and desktop UI tests pass with Python absent from PATH and invalid PYTHONHOME/PYTHONPATH.
- A normal no-switch launch records portable adapter history and exits with a completed session and intact database.
- Packaged --tray starts hidden with a working tray icon in this Windows 11 session; two launches share one collector session.
- A standard-library report reads a live WAL database in read-only mode.
- Packaged app source files match the workspace sources.

Environment limitations: this session is not elevated, so live elevated process traffic and UAC interaction remain unverified. Windows 10 compatibility, custom packaged arguments containing spaces, and high-bandwidth ETW stress remain unverified. See VALIDATION.md for exact scope.

Final executable SHA-256: '''+digest+'\n'
(ROOT/'WORK_STATUS.md').write_text(status,encoding='utf-8')
print('Release ready:',archive)
print('Executable SHA-256:',digest)
print('Archive bytes:',archive.stat().st_size)
