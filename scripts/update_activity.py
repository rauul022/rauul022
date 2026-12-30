"""Generate a 365-day SVG from all current branches of accessible owned repos."""
import json
import os
import re
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from xml.sax.saxutils import escape
from zoneinfo import ZoneInfo

API = 'https://api.github.com'
TZ = ZoneInfo('Europe/Madrid')
MONTHS = ('Ene', 'Feb', 'Mar', 'Abr', 'May', 'Jun', 'Jul', 'Ago', 'Sep', 'Oct', 'Nov', 'Dic')


def pages(path, **params):
    url = API + path + '?' + urlencode({'per_page': 100, **params})
    headers = {'Accept': 'application/vnd.github+json',
               'User-Agent': 'profile-activity-calendar',
               'X-GitHub-Api-Version': '2022-11-28'}
    if token := os.environ.get('ACTIVITY_TOKEN'):
        headers['Authorization'] = f'Bearer {token}'
    while url:
        try:
            with urlopen(Request(url, headers=headers), timeout=60) as response:
                rows = json.load(response)
                links = response.headers.get('Link', '')
        except HTTPError as exc:
            if exc.code == 409 and path.endswith('/commits'):
                return  # Empty repository
            raise RuntimeError(f'GitHub API HTTP {exc.code}. '
                               'Check access or rate limits.') from None
        if not isinstance(rows, list):
            raise RuntimeError('Unexpected API response')
        yield from rows
        nxt = re.search(r'<([^>]+)>;\s*rel="next"', links)
        url = nxt.group(1) if nxt else None
        if url and not url.startswith(API + '/'):
            raise RuntimeError('Unexpected pagination host')


def collect(user, start, end):
    seen = set()
    counts = Counter()
    # Broad lower bound; GitHub filters by commit date server-side.
    since = (datetime.combine(start, time.min, TZ) - timedelta(days=2)).astimezone(timezone.utc)
    if not os.environ.get('ACTIVITY_TOKEN'):
        raise RuntimeError('Missing ACTIVITY_TOKEN')
    private_access = False
    for repo in pages('/user/repos', affiliation='owner', visibility='all'):
        if repo['owner']['login'].lower() != user.lower():
            continue
        private_access |= repo['private']
        full = quote(repo['full_name'], safe='/')
        heads = {branch['commit']['sha'] for branch in pages(f'/repos/{full}/branches')}
        for head in sorted(heads):
            for commit in pages(f'/repos/{full}/commits', sha=head, author=user,
                                since=since.isoformat()):
                sha = commit['sha']
                if sha in seen:
                    continue
                if (commit.get('author') or {}).get('login', '').lower() != user.lower():
                    continue
                authored = datetime.fromisoformat(commit['commit']['author']['date'].replace('Z', '+00:00'))
                day = authored.astimezone(TZ).date()
                seen.add(sha)
                if start <= day <= end:
                    counts[day] += 1
    if not private_access:
        print('::warning::No private repositories visible. Check ACTIVITY_TOKEN selection.')
    return counts


def render(counts, start, end):
    # Monday-aligned grid. Leading/trailing cells outside the window are omitted.
    monday = start - timedelta(days=start.weekday())
    cols = (end - monday).days // 7 + 1
    left, top, cell, gap = 37, 61, 11, 3
    stride = cell + gap
    width, height = left + cols * stride + 15, 195
    colors = ['#eaeef2', '#9be9a8', '#40c463', '#30a14e', '#216e39']
    dark = ['#21262d', '#0e4429', '#006d32', '#26a641', '#39d353']
    def level(n):
        return 0 if n == 0 else 1 if n <= 2 else 2 if n <= 5 else 3 if n <= 9 else 4
    css = ''.join(f'.l{i}{{fill:{c}}}' for i,c in enumerate(colors))
    css += '@media(prefers-color-scheme:dark){.panel{fill:#0d1117;stroke:#30363d}.label{fill:#c9d1d9}.heading{fill:#f0f6fc}'
    css += ''.join(f'.l{i}{{fill:{c}}}' for i,c in enumerate(dark)) + '}'
    total = sum(counts.values())
    active = sum(n > 0 for n in counts.values())
    streak = best = 0
    for i in range((end-start).days+1):
        streak = streak + 1 if counts[start+timedelta(days=i)] else 0
        best = max(best, streak)
    parts = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" role="img" aria-labelledby="title desc">',
             f'<title id="title">Actividad de commits: {total}</title>',
             f'<desc id="desc">{total} commits en {active} días, entre {start} y {end}, todas las ramas actuales de los repositorios accesibles.</desc>',
             '<style>.panel{fill:#ffffff;stroke:#d0d7de}.label{fill:#57606a;font:11px system-ui,sans-serif}.heading{fill:#24292f;font:600 16px system-ui,sans-serif}' + css + '</style>',
             f'<rect class="panel" x=".5" y=".5" width="{width-1}" height="{height-1}" rx="9"/>',
             '<text class="heading" x="16" y="24">Actividad de commits · todas las ramas</text>',
             f'<text class="label" x="16" y="41">{total} commits · {active} días activos · mejor racha: {best} días</text>']
    for idx, label in ((0,'Lun'),(2,'Mié'),(4,'Vie')):
        parts.append(f'<text class="label" x="10" y="{top+idx*stride+9}">{label}</text>')
    last_month_x = -100
    for i in range((end-start).days+1):
        day = start + timedelta(days=i)
        off = (day-monday).days
        x, y = left+(off//7)*stride, top+(off%7)*stride
        n = counts[day]
        if day.day == 1 and x-last_month_x >= 25 and x+25 < width:
            parts.append(f'<text class="label" x="{x}" y="54">{MONTHS[day.month-1]}</text>')
            last_month_x = x
        parts.append(f'<rect class="l{level(n)}" x="{x}" y="{y}" width="{cell}" height="{cell}" rx="2"><title>{day.isoformat()}: {n} commits</title></rect>')
    parts.append(f'<text class="label" x="16" y="180">{start:%d/%m/%Y} – {end:%d/%m/%Y}</text>')
    x = width-161
    parts.append(f'<text class="label" x="{x}" y="180">Menos</text>')
    for i in range(5):
        parts.append(f'<rect class="l{i}" x="{x+38+i*stride}" y="170" width="{cell}" height="{cell}" rx="2"/>')
    parts.append(f'<text class="label" x="{x+110}" y="180">Más</text>')
    return '\n'.join(parts+['</svg>'])+'\n'


def main():
    user = os.environ.get('GH_USER', 'rauul022')
    end = datetime.now(TZ).date()
    start = end - timedelta(days=364)
    counts = collect(user, start, end)
    output = Path(__file__).resolve().parents[1] / 'assets' / 'activity.svg'
    output.parent.mkdir(exist_ok=True)
    output.write_text(render(counts, start, end), encoding='utf-8')
    print(f'{sum(counts.values())} unique commits; {len(counts)} active days.')


if __name__ == '__main__':
    try:
        main()
    except RuntimeError as exc:
        raise SystemExit(str(exc)) from None
    except Exception:
        # Never expose private API URLs or response data in public Actions logs.
        raise SystemExit('Calendar generation failed. Check API access and response format.') from None
