"""Sphinx extension: write RSS and Atom feeds at the end of an HTML build.

Feeds (each as ``<name>.xml`` for RSS and Atom in the build root):

* ``updates``: commits touching a page under source/ (from git history).
* ``releases``: software releases, merged from GitHub release feeds and PyPI.
  Network failures are skipped with a warning; the build never fails.
"""
import os
import subprocess
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone
from email.utils import format_datetime, parsedate_to_datetime
from xml.sax.saxutils import escape

MAX_ENTRIES = 30
SEP = '\x1e'
AUTHOR = 'Joseph C. Slater'

# (display name, GitHub "owner/repo" or None, PyPI project or None)
SOFTWARE = [
    ('Engineering Vibration Toolbox (Matlab)', 'vibrationtoolbox/vtoolbox', None),
    ('Engineering Vibration Toolbox (Octave)', 'vibrationtoolbox/ovtoolbox', None),
    ('WFEM', 'josephcslater/WFEM', None),
    ('Matlab2TeXs', 'josephcslater/Matlab2TeXs', None),
    ('octave2TeXs', 'josephcslater/octave2TeXs', None),
    ('array_to_latex', None, 'array-to-latex'),
    ('Mousai', None, 'mousai'),
    ('vibrationtesting', None, 'vibrationtesting'),
    ('vibration_toolbox', None, 'vibration-toolbox'),
    ('vitae', None, 'vitae'),
]

FEEDS = {
    'updates': ('Joseph C. Slater: site updates',
                'Changes to publications, software, and other pages.'),
    'releases': ('Joseph C. Slater: software releases',
                 'New releases of software by Joseph C. Slater.'),
}


def _utc(dt):
    return dt.astimezone(timezone.utc)


def _update_entries(srcdir, base):
    fmt = f'{SEP}%H%x1f%aI%x1f%s'
    try:
        out = subprocess.run(
            ['git', 'log', f'-n{MAX_ENTRIES * 4}', '--name-only',
             f'--pretty=format:{fmt}', '--', '.'],
            cwd=srcdir, capture_output=True, text=True, check=True).stdout
    except (OSError, subprocess.CalledProcessError):
        return []
    entries = []
    for block in out.split(SEP)[1:]:
        head, *files = block.strip().split('\n')
        sha, date, subject = head.split('\x1f')
        pages = [f for f in files if f.endswith('.rst')]
        if not pages:
            continue
        # git prints paths relative to the repo root; pages live under source/
        rel = os.path.splitext(pages[0].split('source/', 1)[-1])[0]
        entries.append({'id': sha, 'title': subject,
                        'date': _utc(datetime.fromisoformat(date)),
                        'url': f'{base}/{rel}.html'})
        if len(entries) == MAX_ENTRIES:
            break
    return entries


def _fetch(url):
    req = urllib.request.Request(url, headers={'User-Agent': 'sphinx-feeds'})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return ET.fromstring(resp.read())


def _release_entries(logger):
    atom = '{http://www.w3.org/2005/Atom}'
    entries = []
    for name, repo, pypi in SOFTWARE:
        try:
            if repo:
                root = _fetch(f'https://github.com/{repo}/releases.atom')
                for e in root.iter(atom + 'entry'):
                    entries.append({
                        'id': e.find(atom + 'id').text,
                        'title': f'{name} {e.find(atom + "title").text}',
                        'date': datetime.fromisoformat(
                            e.find(atom + 'updated').text.replace('Z', '+00:00')),
                        'url': e.find(atom + 'link').get('href')})
            else:
                root = _fetch(f'https://pypi.org/rss/project/{pypi}/releases.xml')
                for e in root.iter('item'):
                    link = e.find('link').text
                    entries.append({
                        'id': link, 'title': f'{name} {e.find("title").text}',
                        'date': _utc(parsedate_to_datetime(e.find('pubDate').text)),
                        'url': link})
        except Exception as exc:  # network or parse problems must not break the build
            logger.warning('releases feed: skipping %s (%s)', name, exc)
    entries.sort(key=lambda e: e['date'], reverse=True)
    return entries[:MAX_ENTRIES]


def _atom(base, slug, entries):
    title, subtitle = FEEDS[slug]
    updated = entries[0]['date'] if entries else datetime.now(timezone.utc)
    items = ''.join(
        '<entry><title>{t}</title><id>{i}</id><link href="{u}"/>'
        '<updated>{d}</updated></entry>'.format(
            t=escape(e['title']), i=escape(e['id']), u=escape(e['url']),
            d=e['date'].strftime('%Y-%m-%dT%H:%M:%SZ')) for e in entries)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<feed xmlns="http://www.w3.org/2005/Atom">'
        f'<title>{escape(title)}</title><subtitle>{escape(subtitle)}</subtitle>'
        f'<id>{base}/{slug}-atom</id><link href="{base}/"/>'
        f'<link rel="self" href="{base}/{_name(slug, "atom")}"/>'
        f'<updated>{updated.strftime("%Y-%m-%dT%H:%M:%SZ")}</updated>'
        f'<author><name>{AUTHOR}</name></author>{items}</feed>\n')


def _rss(base, slug, entries):
    title, subtitle = FEEDS[slug]
    items = ''.join(
        '<item><title>{t}</title><link>{u}</link>'
        '<guid isPermaLink="false">{i}</guid><pubDate>{d}</pubDate></item>'
        .format(t=escape(e['title']), u=escape(e['url']), i=escape(e['id']),
                d=format_datetime(e['date'])) for e in entries)
    return (
        '<?xml version="1.0" encoding="utf-8"?>\n'
        '<rss version="2.0" xmlns:atom="http://www.w3.org/2005/Atom"><channel>'
        f'<title>{escape(title)}</title><link>{base}/</link>'
        f'<description>{escape(subtitle)}</description>'
        f'<atom:link rel="self" href="{base}/{_name(slug, "rss")}" '
        'type="application/rss+xml"/>'
        f'{items}</channel></rss>\n')


def _name(slug, kind):
    """File name: updates keep the short names atom.xml/rss.xml."""
    return f'{kind}.xml' if slug == 'updates' else f'{slug}-{kind}.xml'


def _write_feeds(app, exception):
    if exception or app.builder.name != 'html':
        return
    from sphinx.util import logging
    base = app.config.html_baseurl.rstrip('/')
    entries = {'updates': _update_entries(app.srcdir, base),
               'releases': _release_entries(logging.getLogger(__name__))}
    for slug, items in entries.items():
        for kind, render in (('atom', _atom), ('rss', _rss)):
            path = os.path.join(app.outdir, _name(slug, kind))
            with open(path, 'w', encoding='utf-8') as f:
                f.write(render(base, slug, items))


def setup(app):
    app.connect('build-finished', _write_feeds)
    return {'parallel_read_safe': True, 'parallel_write_safe': True}
