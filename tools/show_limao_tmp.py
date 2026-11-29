from pathlib import Path
lines=Path('scripts/BOTC.galaxy').read_text(encoding='utf-8').splitlines()
for i,l in enumerate(lines,1):
    if 'RoleTeam' in l or 'g_roleTeam' in l:
        print(f'{i}:{l}')
