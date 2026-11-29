"""Offline integrity check for deployed standards; not proof of policy safety."""
import hashlib
import json
import re
import sys
from pathlib import Path

BEGIN = '<!-- standards:begin -->\n'
END = '<!-- standards:end -->\n'
LOCK = '.agents/standards-lock.json'
CHECK = '.agents/check_standards.py'
SKILL_ROOT = '.agents/skills/'
ROOTS = ('.agents/skills', '.claude/skills', '.github/skills', '.gemini/skills')


def digest(data):
    return hashlib.sha256(data).hexdigest()


def safe(repo, rel):
    parts = rel.split('/')
    if any(p in ('', '.', '..') or '\\' in p or ':' in p for p in parts):
        raise ValueError('unsafe path: ' + rel)
    path = repo
    for p in parts:
        path = path / p
        if path.is_symlink():
            raise ValueError('symlink not supported: ' + rel)
    return path


def block(text):
    if text.count(BEGIN) != 1 or text.count(END) != 1:
        raise ValueError('missing/duplicate managed block')
    start = text.index(BEGIN)+len(BEGIN)
    end = text.index(END)
    if end < start:
        raise ValueError('misordered managed block')
    return text[start:end]


def skill_name(data):
    m = re.match(r'---\nname: ([a-z0-9]+(?:-[a-z0-9]+)*)\ndescription: [^\n]+\n---\n', data.decode('utf-8'))
    if not m:
        raise ValueError('invalid skill manifest')
    return m[1]


def inventory(repo):
    found = {}
    # Includes nested discovery roots; no symlink traversal.
    import os
    for directory, dirs, _ in os.walk(repo, followlinks=False):
        dirs[:] = [d for d in dirs if d not in ('.git', 'node_modules', 'Library', 'Temp', 'build', '.gradle')]
        base = Path(directory)
        for rel in ROOTS:
            root = base / rel
            if not root.exists() and not root.is_symlink():
                continue
            safe(repo, root.relative_to(repo).as_posix())
            if not root.is_dir():
                raise ValueError('invalid skill directory')
            for child in root.iterdir():
                if child.is_symlink():
                    raise ValueError('symlink skill directory: ' + str(child.relative_to(repo)))
                manifest = child / 'SKILL.md'
                if manifest.is_symlink():
                    raise ValueError('symlink skill manifest')
                if not manifest.is_file():
                    continue
                name = skill_name(manifest.read_bytes())
                if name in found:
                    raise ValueError('duplicate skill name: ' + name)
                found[name] = manifest.relative_to(repo).as_posix()
    return found


def verify(repo):
    lock = json.loads(safe(repo, LOCK).read_text(encoding='utf-8'))
    if lock.get('schema') != 1 or not re.fullmatch(r'[0-9a-f]{40}', lock.get('revision','')):
        raise ValueError('invalid lock revision/schema')
    if type(lock.get('max_skills')) is not int or not 1 <= lock['max_skills'] <= 8:
        raise ValueError('invalid skill limit')
    if type(lock.get('max_agents_chars')) is not int or not 1 <= lock['max_agents_chars'] <= 16000:
        raise ValueError('invalid instruction budget')
    text = safe(repo,'AGENTS.md').read_text(encoding='utf-8')
    if len(text) > lock['max_agents_chars'] or digest(block(text).encode()) != lock['block_sha256']:
        raise ValueError('managed instruction hash or budget mismatch')
    files = lock['files']
    if not isinstance(files,dict) or CHECK not in files or len(files)-1 > lock['max_skills']:
        raise ValueError('invalid deployment file list')
    found = inventory(repo)
    for rel, expected in files.items():
        if rel != CHECK and not re.fullmatch(r'\.agents/skills/[a-z0-9]+(?:-[a-z0-9]+)*/SKILL\.md',rel):
            raise ValueError('unexpected managed path: '+rel)
        data = safe(repo,rel).read_bytes()
        if digest(data) != expected:
            raise ValueError('hash mismatch: '+rel)
        if rel != CHECK:
            if found.get(skill_name(data)) != rel or skill_name(data) != Path(rel).parent.name:
                raise ValueError('skill discovery mismatch: '+rel)
            if {p.name for p in safe(repo,rel).parent.iterdir()} != {'SKILL.md'}:
                raise ValueError('unexpected files in managed skill directory: '+rel)
    # A local lock cannot authenticate itself; compare against reviewed source separately.
    return lock


if __name__ == '__main__':
    try:
        lock = verify(Path(sys.argv[1] if len(sys.argv)>1 else '.').resolve())
        print(f'PASS: managed block and {len(lock["files"])-1} skills; pinned {lock["revision"][:12]}; offline integrity only')
    except (OSError, ValueError, KeyError, TypeError) as exc:
        print('FAIL:', exc, file=sys.stderr)
        sys.exit(1)
