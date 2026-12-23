"""Refresh the public profile. Run with gh authenticated from the repo root."""
import base64
import html
import json
import os
import re
import subprocess
import xml.etree.ElementTree as ET
from pathlib import Path
from urllib.parse import urlsplit
from urllib.request import Request, build_opener, HTTPRedirectHandler

USER = 'cang-liang'
HOME = f'https://github.com/{USER}'
MARKER = '<!-- dynamic -->'
QUERY = """
query($cursor:String) {
  user(login:"cang-liang") {
    login
    followers(first:18) { nodes { login databaseId name } }
    contributionsCollection { totalCommitContributions totalPullRequestContributions }
    repositories(first:100, after:$cursor, privacy:PUBLIC, ownerAffiliations:OWNER,
                 orderBy:{field:CREATED_AT,direction:DESC}) {
      nodes { name isFork stargazerCount parent { nameWithOwner } }
      pageInfo { hasNextPage endCursor }
    }
    starredRepositories(first:5,orderBy:{field:STARRED_AT,direction:DESC}) {
      edges { starredAt node { nameWithOwner isPrivate primaryLanguage { name } } }
    }
  }
}
"""


def github():
    args = ['gh', 'api', 'graphql', '-f', 'query=' + QUERY]
    repos, cursor = [], []
    while True:
        raw = subprocess.check_output(args + cursor, timeout=45)
        result = json.loads(raw)
        if result.get('errors'):
            raise RuntimeError('Incomplete GitHub response')
        data = result['data']['user']
        if data['login'] != USER:
            raise ValueError('Unexpected account')
        page = data['repositories']
        repos.extend(page['nodes'])
        if not page['pageInfo']['hasNextPage']:
            return data, repos
        cursor = ['-f', 'cursor=' + page['pageInfo']['endCursor']]


def clean(value):
    return html.escape(' '.join(value.split())[:120])


def link(title, url):
    return f'<a href="{html.escape(url, quote=True)}">{clean(title)}</a>'


def section(title, lines):
    return ['---', '### ' + title, '\n'.join(lines)] if lines else []


def fork_lines(repos):
    notes = {
        'NousResearch/hermes-agent': ('Hermes Agent', '智能体如何把解决问题的步骤保存为下次能用的技能？'),
        'affaan-m/ECC': ('ECC', '同一套开发习惯，如何在 Claude Code 和 Codex 之间复用？'),
    }
    lines = []
    for repo in repos:
        if not repo['isFork'] or not repo['parent']:
            continue
        parent = repo['parent']['nameWithOwner']
        name, note = notes.get(parent, (parent, ''))
        text = f' · {note}' if note else ''
        lines.append(f"- **[{name}](https://github.com/{parent})**{text} [我的 Fork]({HOME}/{repo['name']})")
    return lines[:5]


def star_lines(edges):
    notes = {
        'henrypp/memreduct': '轻量的 Windows 内存监测与清理工具',
        'open-ani/animeko': '集找番、追番和离线缓存于一体的跨平台应用',
    }
    lines = []
    for edge in edges:
        repo = edge['node']
        if repo['isPrivate']:
            continue
        name = repo['nameWithOwner']
        desc = notes.get(name) or (repo['primaryLanguage'] or {}).get('name')
        suffix = ' · ' + clean(desc) if desc else ''
        lines.append(f"- `{edge['starredAt'][:10]}` [{name}](https://github.com/{name}){suffix}")
    return lines


def followers(nodes):
    cells = []
    for person in nodes:
        login = person['login']
        title = clean(person['name'] or login)
        avatar = f"https://avatars.githubusercontent.com/u/{int(person['databaseId'])}?s=100"
        cells.append(f'<td align="center"><a href="https://github.com/{login}" title="{title}">'
                     f'<img src="{avatar}" width="54" alt="{login}"><br><sub>{login}</sub></a></td>')
    if not cells:
        return []
    rows = ['<tr>' + ''.join(cells[i:i+6]) + '</tr>' for i in range(0, len(cells), 6)]
    return ['<table>', *rows, '</table>']


class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def download(url, headers=None):
    if urlsplit(url).scheme != 'https':
        raise ValueError('Use HTTPS')
    with build_opener(NoRedirect).open(Request(url, headers=headers or {}), timeout=15) as response:
        content = response.read(2_000_001)
    if len(content) > 2_000_000:
        raise ValueError('Response too large')
    return content


def blog_items(xml):
    root = ET.fromstring(xml)
    lines = []
    for item in root.iter():
        if item.tag.split('}')[-1] not in ('entry', 'item'):
            continue
        title = item.findtext('{*}title')
        for tag in item.findall('{*}link'):
            target = (tag.get('href') or tag.text or '').strip()
            parsed = urlsplit(target)
            if (title and tag.get('rel', 'alternate') == 'alternate' and parsed.scheme == 'https'
                    and parsed.hostname and not parsed.username and not parsed.password):
                lines.append('- ' + link(title, target))
                break
        if len(lines) == 5:
            break
    return lines


def coding_lines(languages):
    times = [(clean(x['name']), int(x['total_seconds'])) for x in languages if x['total_seconds'] >= 1]
    total = sum(t for _, t in times)
    rows = []
    for name, seconds in sorted(times, key=lambda x: -x[1])[:5]:
        hours, minutes = divmod(seconds // 60, 60)
        duration = f'{hours}h {minutes:02}m' if hours else (f'{minutes}m' if minutes else f'{seconds}s')
        bars = round(seconds * 12 / total)
        rows.append(f"{name[:14]:14} {duration:>8}  " + '█' * bars + '░' * (12 - bars) + f' {seconds / total:5.1%}')
    return ['<pre>', *rows, '</pre>'] if rows else []


def optional():
    posts, coding = [], []
    feed = os.getenv('BLOG_FEED_URL')
    key = os.getenv('WAKATIME_API_KEY')
    if feed:
        try:
            posts = blog_items(download(feed))
        except Exception:
            print('::warning::Blog feed unavailable')
    if key:
        try:
            auth = 'Basic ' + base64.b64encode(key.encode()).decode()
            raw = download('https://wakatime.com/api/v1/users/current/stats/last_30_days',
                           {'Authorization': auth})
            coding = coding_lines(json.loads(raw)['data']['languages'])
        except Exception:
            print('::warning::WakaTime stats unavailable')
    return posts, coding


def render(original, data, repos, posts, coding):
    intro, marker, _ = original.partition(MARKER)
    if not marker:
        raise ValueError('Missing profile marker')
    parts = [intro.rstrip() + '\n\n' + MARKER]
    links = []
    if repos:
        links.append(f'[公开仓库]({HOME}?tab=repositories)')
    stars = star_lines(data['starredRepositories']['edges'])
    if stars:
        links.append(f'[我的收藏]({HOME}?tab=stars)')
    if links:
        parts.append('📦 ' + ' · '.join(links) + '<br clear="both">')
    parts += section('🔍 我关注的开源项目 · Forks', fork_lines(repos))
    parts += section('📝 最新文章', posts)
    parts += section(f'⭐ [最近收藏]({HOME}?tab=stars)', stars)
    parts += section(f'✨ [关注我的人]({HOME}?tab=followers)', followers(data['followers']['nodes']))
    parts += section('📊 近 30 天编程时长', coding)
    return '\n\n'.join(parts) + '\n'


def card(svg, data, repos):
    activity = data['contributionsCollection']
    stats = [(len(repos), 'Repos'), (sum(r['stargazerCount'] for r in repos), 'Stars'),
             (activity['totalCommitContributions'], 'Commits / yr'),
             (activity['totalPullRequestContributions'], 'PRs / yr')]
    items = [(n, label) for n, label in stats if n > 0]
    footer = []
    if items:
        footer.append('<rect y="164" width="360" height="46" fill="#183554"/>')
        for i, (count, label) in enumerate(items):
            x = round(360 * (i + .5) / len(items))
            footer.append(f'<text x="{x}" y="184" font-size="17" font-weight="600">{count:,}</text>'
                          f'<text x="{x}" y="201" font-size="12" fill="#b5d5ed">{label}</text>')
    height = '210' if items else '164'
    svg = re.sub(r'viewBox="0 0 360 \d+"', f'viewBox="0 0 360 {height}"', svg)
    svg = re.sub(r'height="\d+" rx="10"', f'height="{height}" rx="10"', svg)
    group = '<g id="stats" fill="white" text-anchor="middle" font-family="Segoe UI,Arial,sans-serif">'
    base, marker, _ = svg.partition('    <g id="stats"')
    if not marker:
        base = svg.rsplit('  </g>', 1)[0]
    return base + '    ' + group + ''.join(footer) + '</g>\n  </g>\n</svg>\n'


if __name__ == '__main__':
    user, projects = github()
    readme = Path('README.md')
    output = render(readme.read_text('utf-8'), user, projects, *optional())
    for file in (Path('day.svg'), Path('night.svg')):
        image = card(file.read_text('utf-8'), user, projects)
        ET.fromstring(image)
        file.write_text(image, 'utf-8')
    readme.write_text(output, 'utf-8')
