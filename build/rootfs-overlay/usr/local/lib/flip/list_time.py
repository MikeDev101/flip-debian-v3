"""Times in lists, as stock shows them (Messages, Call log): today the time, this year "Nov 16", older 11/16/25;
compact rows (notifications) the time today and the full form otherwise; anything else the full form."""
from datetime import datetime
from pathlib import Path


def timestamp(created, *, compact=False, date_for_older=False):
    try:
        use24 = Path("/etc/flip/time_format").read_text().strip() == "24"
    except OSError:
        use24 = False
    local = datetime.fromtimestamp(created).astimezone()
    if compact or date_for_older:
        today = datetime.now().astimezone().date()
        if local.date() == today:
            return local.strftime("%H:%M") if use24 else local.strftime("%I:%M %p").lstrip("0")
        if date_for_older:
            return (f"{local:%b} {local.day}" if local.year == today.year
                    else local.strftime("%m/%d/%y"))
    return local.strftime("%b %d, %H:%M" if use24 else "%b %d, %I:%M %p")
