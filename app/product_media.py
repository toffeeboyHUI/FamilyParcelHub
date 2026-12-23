"""Optional product artwork, never physical identity or pickup evidence."""
import re
from urllib.parse import urlsplit

_HOSTS = frozenset({"img.pddpic.com", "commimg.pddpic.com", "funimg.pddpic.com", "images.pinduoduo.com"})

def product_thumbnail(value):
    if not isinstance(value, str) or not 1 <= len(value) <= 2048 or re.search(r"[\x00-\x20\x7f\\]", value):
        return ""
    try:
        url = urlsplit(value)
        if (url.scheme != "https" or url.hostname not in _HOSTS or url.netloc != url.hostname
                or url.fragment or not url.path.startswith("/")
                or re.search(r"(?:token|cookie|authorization|session)=", url.query, re.I)):
            return ""
    except ValueError:
        return ""
    return value
