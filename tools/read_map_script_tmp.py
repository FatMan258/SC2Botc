from stormlib_mpq import MPQArchive
import sys
with MPQArchive(sys.argv[1]) as a:
    for n in ['MapScript.galaxy','BOTC_CustomLogic.galaxy']:
        try:
            b=a.read_bytes(n)
        except Exception as e:
            print(n, 'ERR', e); continue
        print('---',n,len(b))
        t=b.decode('utf-8','replace')
        for line in t.splitlines():
            if 'BOTC_CustomLogic' in line or 'InitCustomScript' in line or 'InitMap' in line or 'include' in line:
                print(line)
