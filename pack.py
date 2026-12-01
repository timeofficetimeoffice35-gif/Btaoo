"""Packs the app code into site/data.txt (compressed + base64).
If the code file is missing (deleted), data.txt is published with a DISABLED marker, so every exe stops working.
A syntax error in the code file stops the deploy (the previous version stays live)."""
import base64, json, os, zlib
FILES = ['lan_messenger.py']
code, missing = {}, []
for f in FILES:
    if not os.path.isfile(f):
        missing.append(f)
        continue
    src = open(f, encoding='utf-8').read()
    compile(src, f, 'exec')
    code[f] = src
if missing:
    print('MISSING FILES:', missing, '-> publishing DISABLED marker')
    code = {'__disabled__': 'missing ' + ', '.join(missing)}
blob = zlib.compress(json.dumps(code).encode('utf-8'), 9)
os.makedirs('site', exist_ok=True)
open('site/data.txt', 'w').write(base64.b64encode(blob).decode('ascii'))
open('site/index.html', 'w').write('<!DOCTYPE html><meta charset="utf-8"><title>OK</title>OK')
open('site/.nojekyll', 'w').close()
print('packed', os.path.getsize('site/data.txt'), 'bytes')
