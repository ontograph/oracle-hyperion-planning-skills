"""Question text normalization.

Contract: docs/contracts.md section 5. Quoted spans keep their inner whitespace and are one token each.
"""
import re

STOPWORDS = frozenset([
    # English filler words
    "a", "an", "the", "of", "in", "at", "on", "for", "to", "from", "by", "with", "and", "or",
    "is", "are", "was", "were", "be", "been", "what", "which", "who", "whom", "whose", "how",
    "much", "many", "show", "me", "tell", "give", "get", "please", "can", "could", "would",
    "i", "my", "our", "us", "we", "you", "it", "its", "this", "that", "these", "those",
    "there", "here", "do", "does", "did", "about", "as", "vs", "versus", "compared", "than",
    "between", "during", "within", "across", "end", "beginning", "start",
    # Russian filler words
    "что", "какой", "какая", "какое", "какие", "сколько", "где", "когда", "покажи", "покажите",
    "мне", "нам", "в", "на", "за", "по", "из", "от", "до", "для", "про", "и", "или", "ли",
    "был", "была", "было", "были", "есть", "это", "этот", "эта", "эти", "пожалуйста",
])

_CURLY_DOUBLE = str.maketrans({'“': '"', '”': '"', '«': '"', '»': '"', '„': '"'})
_SINGLE_QUOTES = str.maketrans({'’': "'", '‘': "'"})
_DASHES = str.maketrans({'–': '-', '—': '-', '−': '-'})
_WHITESPACE = re.compile(r"\s+")
_EDGE_PUNCTUATION = ",;:?!()%."


def _fold_yo(text):
    """Replace the letter ё with е."""
    return text.replace("ё", "е")


def _fold_quoted(text):
    """Casefold and fold ё inside a quoted span; nothing else changes there."""
    return _fold_yo(text.casefold())


def _fold_plain(text):
    """Full normalization of text outside quotes, without trimming the ends."""
    text = _fold_yo(text.translate(_SINGLE_QUOTES).translate(_DASHES))
    return _WHITESPACE.sub(" ", text)


def normalize(s):
    """Return the question text in one comparable form (casefolded, unified quotes and dashes)."""
    if not s:
        return ""
    text = str(s).casefold().translate(_CURLY_DOUBLE)
    parts = text.split('"')
    pieces = [_fold_quoted(p) if i % 2 else _fold_plain(p) for i, p in enumerate(parts)]
    return '"'.join(pieces).strip()


def _clean_word(word):
    """Strip edge punctuation from one unquoted word; return "" when nothing word-like is left."""
    cleaned = word.strip(_EDGE_PUNCTUATION)
    if not cleaned.strip("-"):
        return ""
    return cleaned


def _scan(s):
    """Return (token, was_quoted) pairs in question order."""
    pairs = []
    for index, part in enumerate(normalize(s).split('"')):
        if index % 2:
            if part.strip():
                pairs.append((part, True))
            continue
        for word in part.split():
            cleaned = _clean_word(word)
            if cleaned:
                pairs.append((cleaned, False))
    return pairs


def tokens(s):
    """Split the question into tokens; a quoted span is one token, nothing is dropped as filler."""
    return [token for token, _ in _scan(s)]


def content_tokens(s):
    """Tokens without filler words; quoted tokens are always kept."""
    return [token for token, quoted in _scan(s) if quoted or token not in STOPWORDS]
