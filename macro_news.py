"""Public central-bank news and scheduled BLS releases."""

import re
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
from zoneinfo import ZoneInfo

FED_RSS = 'https://www.federalreserve.gov/feeds/press_monetary.xml'
ECB_RSS = 'https://www.ecb.europa.eu/rss/press.html'
BLS_CALENDAR = 'https://www.bls.gov/schedule/news_release/bls.ics'
EASTERN = ZoneInfo('America/New_York')
BERLIN = ZoneInfo('Europe/Berlin')
BLS_TOPICS = (
    'productivity and costs', 'consumer price index', 'producer price index',
    'employment situation', 'job openings and labor turnover', 'real earnings',
)
_cache = {}


def rss_items(payload):
    root = ET.fromstring(payload)
    if root.tag != 'rss':
        raise ValueError('Unexpected RSS response')
    items = []
    for item in root.findall('./channel/item'):
        title = ' '.join((item.findtext('title') or '').split())
        try:
            stamp = parsedate_to_datetime(item.findtext('pubDate') or '')
        except ValueError:
            continue
        if title and stamp.tzinfo is not None:
            items.append((stamp, title[:300]))
    return sorted(items, reverse=True)


def bls_events(payload):
    text = re.sub(r'\r?\n[ \t]', '', payload.decode('utf-8-sig'))
    if not text.startswith('BEGIN:VCALENDAR'):
        raise ValueError('Unexpected BLS calendar response')
    events = set()
    for event in re.findall(r'BEGIN:VEVENT\s+(.*?)\s+END:VEVENT', text, flags=re.S):
        start = re.search(r'^DTSTART(?:;TZID=(?:US-Eastern|America/New_York|US/Eastern))?:(\d{8}T\d{6}Z?)\s*$',
                          event, flags=re.M)
        summary = re.search(r'^SUMMARY:(.+)$', event, flags=re.M)
        if not start or not summary:
            continue
        title = summary[1].strip()
        if not any(topic in title.casefold() for topic in BLS_TOPICS):
            continue
        value = start[1]
        try:
            stamp = datetime.strptime(value.rstrip('Z'), '%Y%m%dT%H%M%S')
        except ValueError:
            continue
        events.add((stamp.replace(tzinfo=timezone.utc if value.endswith('Z') else EASTERN), title))
    return sorted(events)


def cached_feed(url, parser, interval):
    now = time.monotonic()
    fetched, previous = _cache.get(url, (float('-inf'), None))
    if now - fetched < interval:
        return previous
    try:
        request = urllib.request.Request(url, headers={
            'User-Agent': 'OPTION AI/1.0 (public news reader)', 'Accept': '*/*',
        })
        with urllib.request.urlopen(request, timeout=4) as response:
            items = parser(response.read(500_000))
        _cache[url] = (now, items)
        return items
    except (OSError, ValueError, ET.ParseError):
        _cache[url] = (now - interval + 60, None)
        return None


def official_context():
    now = datetime.now(timezone.utc)
    headlines, releases, availability = [], [], {}
    feeds = [('Fed', FED_RSS), ('EZB', ECB_RSS)]
    for source, url in feeds:
        items = cached_feed(url, rss_items, 300)
        availability[source] = 'OK' if items is not None else 'UNAVAILABLE'
        if items is not None:
            recent = [(stamp, title) for stamp, title in items if 0 <= (now - stamp).total_seconds() <= 86400]
            headlines.extend(f'[{source} {stamp.astimezone(BERLIN):%d.%m. %H:%M Berlin}] {title}'
                             for stamp, title in recent[:3])
    events = cached_feed(BLS_CALENDAR, bls_events, 1800)
    availability['BLS'] = 'OK' if events is not None else 'UNAVAILABLE'
    if events is not None:
        releases = [
            {'source': 'BLS', 'title': title, 'scheduled_at': stamp.astimezone(BERLIN).isoformat()}
            for stamp, title in events if now <= stamp <= now + timedelta(hours=24)
        ][:6]
    return headlines, releases, availability
