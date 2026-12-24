"""YouTube title ke niyam: colon ke dono taraf space ('तिजोरी : तोप')."""
import re


def tidy(text):
    """Colon ke aage-peeche ek space; ankon ke beech wala colon (10:30) waisa hi."""
    text = " ".join(str(text or "").replace("<", "").replace(">", "").split())
    text = re.sub(r"(?<!\d) ?: ?| ?: ?(?!\d)", " : ", text)
    return " ".join(text.split())[:100].rstrip(" :")
