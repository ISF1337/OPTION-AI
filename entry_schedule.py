from datetime import datetime
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo('Europe/Berlin')
ENTRY_START_HOUR = 8
ENTRY_LABELS = {
    'PAUSED': 'Manuell pausiert',
    'STOPPED': 'Gestoppt',
    'BEFORE_ENTRY_WINDOW': f'Automatisch ab {ENTRY_START_HOUR:02d}:00',
}


def entry_block(root, now=None):
    if (root / 'PAUSE_ENTRIES').exists():
        return 'PAUSED'
    if (root / 'STOP').exists():
        return 'STOPPED'
    local_time = now.astimezone(BERLIN) if now is not None else datetime.now(BERLIN)
    try:
        first_open = datetime.fromisoformat((root / 'ENTRY_SCHEDULE_START').read_text(encoding='ascii').strip())
    except FileNotFoundError:
        first_open = local_time
    if local_time < first_open or local_time.hour < ENTRY_START_HOUR:
        return 'BEFORE_ENTRY_WINDOW'
    return None
