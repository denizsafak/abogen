"""Client-side Japanese G2P for Kokoro phoneme fallback.

This supplies Kokoro-vocabulary phonemes when the native audio.cpp Japanese
frontend cannot use an embedded UniDic dictionary (for example a compact GGUF)
or when no dynamically loadable libmecab is available. It uses fugashi with
unidic-lite at runtime and contains no PyTorch dependency. The kana table
matches the table embedded in audio.cpp's multilingual GGUF (derived from
Misaki/Cutlet, MIT)."""

from __future__ import annotations

from functools import lru_cache
import re
from typing import Any, List, Mapping, Optional, Tuple

KANA_TO_IPA = {'ぁ': 'a',
 'あ': 'a',
 'ぃ': 'i',
 'い': 'i',
 'ぅ': 'ɯ',
 'う': 'ɯ',
 'ぇ': 'e',
 'え': 'e',
 'ぉ': 'o',
 'お': 'o',
 'か': 'ka',
 'が': 'ɡa',
 'き': 'kʲi',
 'ぎ': 'ɡʲi',
 'く': 'kɯ',
 'ぐ': 'ɡɯ',
 'け': 'ke',
 'げ': 'ɡe',
 'こ': 'ko',
 'ご': 'ɡo',
 'さ': 'sa',
 'ざ': 'ʣa',
 'し': 'ɕi',
 'じ': 'ʥi',
 'す': 'sɨ',
 'ず': 'zɨ',
 'せ': 'se',
 'ぜ': 'ʣe',
 'そ': 'so',
 'ぞ': 'ʣo',
 'た': 'ta',
 'だ': 'da',
 'ち': 'ʨi',
 'ぢ': 'ʥi',
 'つ': 'ʦɨ',
 'づ': 'zɨ',
 'て': 'te',
 'で': 'de',
 'と': 'to',
 'ど': 'do',
 'な': 'na',
 'に': 'ɲi',
 'ぬ': 'nɯ',
 'ね': 'ne',
 'の': 'no',
 'は': 'ha',
 'ば': 'ba',
 'ぱ': 'pa',
 'ひ': 'çi',
 'び': 'bʲi',
 'ぴ': 'pʲi',
 'ふ': 'ɸɯ',
 'ぶ': 'bɯ',
 'ぷ': 'pɯ',
 'へ': 'he',
 'べ': 'be',
 'ぺ': 'pe',
 'ほ': 'ho',
 'ぼ': 'bo',
 'ぽ': 'po',
 'ま': 'ma',
 'み': 'mʲi',
 'む': 'mɯ',
 'め': 'me',
 'も': 'mo',
 'ゃ': 'ja',
 'や': 'ja',
 'ゅ': 'jɯ',
 'ゆ': 'jɯ',
 'ょ': 'jo',
 'よ': 'jo',
 'ら': 'ɾa',
 'り': 'ɾʲi',
 'る': 'ɾɯ',
 'れ': 'ɾe',
 'ろ': 'ɾo',
 'ゎ': 'βa',
 'わ': 'βa',
 'ゐ': 'i',
 'ゑ': 'e',
 'を': 'o',
 'ゔ': 'vɯ',
 'ゕ': 'ka',
 'ゖ': 'ke',
 'ヷ': 'va',
 'ヸ': 'vʲi',
 'ヹ': 've',
 'ヺ': 'vo',
 'いぇ': 'je',
 'うぃ': 'βi',
 'うぇ': 'βe',
 'うぉ': 'βo',
 'きぇ': 'kʲe',
 'きゃ': 'kʲa',
 'きゅ': 'kʲɨ',
 'きょ': 'kʲo',
 'ぎゃ': 'ɡʲa',
 'ぎゅ': 'ɡʲɨ',
 'ぎょ': 'ɡʲo',
 'くぁ': 'kᵝa',
 'くぃ': 'kᵝi',
 'くぇ': 'kᵝe',
 'くぉ': 'kᵝo',
 'ぐぁ': 'ɡᵝa',
 'ぐぃ': 'ɡᵝi',
 'ぐぇ': 'ɡᵝe',
 'ぐぉ': 'ɡᵝo',
 'しぇ': 'ɕe',
 'しゃ': 'ɕa',
 'しゅ': 'ɕɨ',
 'しょ': 'ɕo',
 'じぇ': 'ʥe',
 'じゃ': 'ʥa',
 'じゅ': 'ʥɨ',
 'じょ': 'ʥo',
 'ちぇ': 'ʨe',
 'ちゃ': 'ʨa',
 'ちゅ': 'ʨɨ',
 'ちょ': 'ʨo',
 'ぢゃ': 'ʥa',
 'ぢゅ': 'ʥɨ',
 'ぢょ': 'ʥo',
 'つぁ': 'ʦa',
 'つぃ': 'ʦʲi',
 'つぇ': 'ʦe',
 'つぉ': 'ʦo',
 'てぃ': 'tʲi',
 'てゅ': 'tʲɨ',
 'でぃ': 'dʲi',
 'でゅ': 'dʲɨ',
 'とぅ': 'tɯ',
 'どぅ': 'dɯ',
 'にぇ': 'ɲe',
 'にゃ': 'ɲa',
 'にゅ': 'ɲɨ',
 'にょ': 'ɲo',
 'ひぇ': 'çe',
 'ひゃ': 'ça',
 'ひゅ': 'çɨ',
 'ひょ': 'ço',
 'びゃ': 'bʲa',
 'びゅ': 'bʲɨ',
 'びょ': 'bʲo',
 'ぴゃ': 'pʲa',
 'ぴゅ': 'pʲɨ',
 'ぴょ': 'pʲo',
 'ふぁ': 'ɸa',
 'ふぃ': 'ɸʲi',
 'ふぇ': 'ɸe',
 'ふぉ': 'ɸo',
 'ふゅ': 'ɸʲɨ',
 'ふょ': 'ɸʲo',
 'みゃ': 'mʲa',
 'みゅ': 'mʲɨ',
 'みょ': 'mʲo',
 'りゃ': 'ɾʲa',
 'りゅ': 'ɾʲɨ',
 'りょ': 'ɾʲo',
 'ゔぁ': 'va',
 'ゔぃ': 'vʲi',
 'ゔぇ': 've',
 'ゔぉ': 'vo',
 'ゔゅ': 'bʲɨ',
 'ゔょ': 'bʲo',
 '。': '.',
 '、': ',',
 '？': '?',
 '！': '!',
 '「': '“',
 '」': '”',
 '『': '“',
 '』': '”',
 '：': ':',
 '；': ';',
 '（': '(',
 '）': ')',
 '《': '(',
 '》': ')',
 '【': '[',
 '】': ']',
 '・': ' ',
 '，': ',',
 '～': chr(8212),
 '〜': chr(8212),
 chr(8212): chr(8212),
 '«': '“',
 '»': '”',
 '゚': '',
 '゙': ''}

_MAX_KOKORO_PHONEME_CHUNK = 510

_DIGIT_KANJI = "零一二三四五六七八九"
_DIGIT_UNITS = (
    (100000000, "億"),
    (10000, "万"),
    (1000, "千"),
    (100, "百"),
    (10, "十"),
)


def _cjk_number(number: int) -> str:
    if number < 10:
        return _DIGIT_KANJI[number]
    for unit, name in _DIGIT_UNITS:
        if number >= unit:
            head, rest = divmod(number, unit)
            prefix = "" if (head == 1 and unit < 10000) else _cjk_number(head)
            output = prefix + name
            if rest:
                output += _cjk_number(rest)
            return output
    return ""


def normalize_japanese_numbers(text: str) -> str:
    """Replace ASCII/fullwidth digit runs with Japanese number readings."""
    result: List[str] = []
    index = 0
    source = str(text or "")
    while index < len(source):
        char = source[index]
        codepoint = ord(char)
        if 0xFF10 <= codepoint <= 0xFF19 or 0xFF21 <= codepoint <= 0xFF5A:
            char = chr(codepoint - 0xFEE0)
        if not ("0" <= char <= "9"):
            result.append(char)
            index += 1
            continue
        digits: List[str] = []
        while index < len(source):
            current = source[index]
            cp = ord(current)
            if 0xFF10 <= cp <= 0xFF19:
                current = chr(cp - 0xFEE0)
            if not ("0" <= current <= "9"):
                break
            digits.append(current)
            index += 1
        value_text = "".join(digits)
        if len(value_text) > 12:
            result.append(value_text)
            continue
        result.append(_cjk_number(int(value_text)))
    return "".join(result)


def _katakana_to_hiragana(text: str) -> str:
    return "".join(
        chr(codepoint - 0x60) if 0x30A1 <= codepoint <= 0x30F6 else char
        for char in str(text or "")
        for codepoint in (ord(char),)
    )


def _field(feature: Any, index: int) -> str:
    if feature is None:
        return ""
    if isinstance(feature, Mapping):
        values = list(feature.values())
        return str(values[index] or "").strip() if 0 <= index < len(values) else ""
    try:
        return str(feature[index] or "").strip()
    except Exception:
        pass
    try:
        values = list(feature)
        return str(values[index] or "").strip() if 0 <= index < len(values) else ""
    except Exception:
        pass
    text = str(feature)
    parts = text.split(",")
    return parts[index].strip() if 0 <= index < len(parts) else ""


def _feature_value(feature: Any, name: str) -> Optional[str]:
    if feature is None:
        return None
    if isinstance(feature, Mapping):
        if name in feature:
            value = feature.get(name)
            return str(value or "").strip()
        return None
    try:
        if hasattr(feature, name):
            value = getattr(feature, name)
            return str(value or "").strip()
    except Exception:
        pass
    return None


def _token_reading(token: Any) -> str:
    feature = getattr(token, "feature", None)
    for name in ("pron", "kana"):
        value = _feature_value(feature, name)
        if value is None:
            continue
        if value and value != "*":
            return value
        if value == "":
            # UniDic explicitly marks no-pronunciation tokens (punctuation,
            # symbols) with empty pron/kana; fall back to the surface below.
            break
    for index in (9, 17):
        value = _field(feature, index)
        if value and value != "*":
            return value
    return str(getattr(token, "surface", "") or "")


def _token_char_type(token: Any) -> int:
    feature = getattr(token, "feature", None)
    for name in ("char_type",):
        try:
            if hasattr(feature, name):
                value = getattr(feature, name)
                return int(value)
        except Exception:
            pass
    raw = _field(feature, 4)
    mapping = {
        "KANJI": 0,
        "HIRAGANA": 1,
        "KATAKANA": 2,
        "Others": 3,
        "OTHERS": 3,
        "ALPHA": 4,
        "ASCII": 5,
        "SPACE": 7,
    }
    return mapping.get(raw, 6)


@lru_cache(maxsize=2)
def _get_tagger(dicdir: str):
    try:
        from fugashi import Tagger
    except Exception as exc:  # pragma: no cover - environment dependent
        raise RuntimeError(
            "Japanese fallback G2P needs the fugashi package. "
            "Install Abogen without --no-deps or run: pip install fugashi unidic-lite"
        ) from exc
    if dicdir:
        escaped = str(dicdir).replace("\\", "\\\\").replace('"', '\\"')
        try:
            return Tagger(f'-d "{escaped}"')
        except Exception:
            pass
    try:
        return Tagger()
    except Exception as exc:  # pragma: no cover - environment dependent
        raise RuntimeError(
            "Japanese fallback G2P could not start MeCab. "
            "Install the unidic-lite package so fugashi has a dictionary."
        ) from exc


def _dict_dir() -> str:
    try:
        import unidic_lite

        return str(getattr(unidic_lite, "DICDIR", "") or "")
    except Exception:
        try:
            import unidic

            return str(getattr(unidic, "DICDIR", "") or "")
        except Exception:
            return ""


def _phonemes_for_reading(reading: str) -> str:
    output: List[str] = []
    text = str(reading or "")
    for index, char in enumerate(text):
        key = char
        prev = text[index - 1:index + 1] if index else ""
        next_pair = text[index:index + 2]
        if len(prev) == 2 and prev in KANA_TO_IPA:
            output.append(KANA_TO_IPA[prev])
            continue
        if len(next_pair) == 2 and next_pair in KANA_TO_IPA:
            continue
        if char == "ー":
            output.append("ː")
            continue
        if char == "っ":
            output.append("ʔ")
            continue
        if char == "ん":
            after = KANA_TO_IPA.get(text[index + 1:index + 2], "") if index + 1 < len(text) else ""
            if not after:
                output.append("ɴ")
            elif after[0] in "mpb":
                output.append("m")
            elif after[0] in "kɡ":
                output.append("ŋ")
            elif after[0] in "ɲʨʥ":
                output.append("ɲ")
            elif after[0] in "ntdɾz":
                output.append("n")
            else:
                output.append("ɴ")
            continue
        if char in "ゃゅょぁぃぅぇぉ":
            continue
        mapped = KANA_TO_IPA.get(key)
        if mapped:
            output.append(mapped)
        elif char == " ":
            output.append(" ")
        # Combining marks and unknown control symbols are ignored.
    return "".join(output)


def _is_ascii(text: str) -> bool:
    return all(ord(char) < 128 for char in text)


def tokenize_japanese(
    text: str,
    *,
    tagger: Any = None,
    dicdir: Optional[str] = None,
) -> List[Tuple[str, str, int]]:
    """Tokenize text with UniDic for Japanese G2P and alignment hints.

    Returns ``(surface, reading, token_type)`` tuples using the same rules as
    :func:`japanese_text_to_kokoro_phonemes`.
    """
    normalized = normalize_japanese_numbers(str(text or ""))
    if not normalized.strip():
        return []
    active_tagger = (
        tagger
        if tagger is not None
        else _get_tagger(dicdir if dicdir is not None else _dict_dir())
    )
    words: List[Tuple[str, str, int]] = []
    for token in active_tagger(normalized):
        surface = str(getattr(token, "surface", "") or "")
        reading_raw = _token_reading(token)
        if reading_raw == "*":
            reading_raw = ""
        reading = _katakana_to_hiragana(reading_raw or surface)
        if not reading:
            continue
        char_type = _token_char_type(token)
        unknown = bool(getattr(token, "is_unk", False))
        token_type = 6 if (not unknown or char_type == 7) else char_type
        words.append((surface, reading, token_type))
    return words


def japanese_text_to_kokoro_phonemes(
    text: str,
    *,
    tagger: Any = None,
    dicdir: Optional[str] = None,
) -> str:
    """Convert Japanese text into Kokoro-vocabulary phonemes.

    The algorithm mirrors audio.cpp's multilingual Japanese frontend but reads
    UniDic pronunciations through fugashi/unidic-lite in Python.
    """
    normalized = normalize_japanese_numbers(str(text or ""))
    if not normalized.strip():
        return ""
    words = tokenize_japanese(
        normalized,
        tagger=tagger,
        dicdir=dicdir,
    )

    output_parts: List[str] = []
    for surface, reading, token_type in words:
        if _is_ascii(surface):
            phonemes = surface
        else:
            candidate_reading = reading or _katakana_to_hiragana(surface)
            if not candidate_reading:
                continue
            phonemes = _phonemes_for_reading(candidate_reading)
            if not phonemes and token_type not in {3, 6}:
                # Preserve unknown kanji/symbol surfaces instead of silently dropping words.
                phonemes = surface.strip()
        if not phonemes:
            continue
        s = "".join(output_parts)
        if len(phonemes) == 1 and phonemes in "]).,?!:":
            output_parts = [s.rstrip(" ")]
        output_parts.append(phonemes)
        if not (len(phonemes) == 1 and phonemes in "([“"):
            output_parts.append(" ")
    phonemes = re.sub(r"\s+", " ", "".join(output_parts)).strip()
    return phonemes.replace("(", "«").replace(")", "»")


def split_kokoro_phoneme_chunks(
    phonemes: str,
    *,
    max_symbols: int = _MAX_KOKORO_PHONEME_CHUNK,
) -> List[str]:
    """Split a phoneme string into non-empty chunks audio.cpp accepts."""
    text = str(phonemes or "").strip()
    if not text:
        return []
    chunks: List[str] = []
    remaining = text
    limit = max(1, int(max_symbols or _MAX_KOKORO_PHONEME_CHUNK))
    while remaining:
        if len(remaining) <= limit:
            chunks.append(remaining.strip())
            break
        window = remaining[:limit]
        split_at = window.rfind(" ")
        if split_at <= 0:
            split_at = len(window)
        piece = remaining[:split_at].strip()
        if piece:
            chunks.append(piece)
        remaining = remaining[split_at:].lstrip()
    return [chunk for chunk in chunks if chunk]


class KokoroJapaneseG2P:
    """Small reusable wrapper around the fugashi client-side G2P."""

    def __init__(self, dicdir: Optional[str] = None) -> None:
        self.dicdir = dicdir

    def phonemize(self, text: str) -> str:
        return japanese_text_to_kokoro_phonemes(text, dicdir=self.dicdir)

    def phoneme_chunks(self, text: str, *, max_symbols: int = _MAX_KOKORO_PHONEME_CHUNK) -> List[str]:
        return split_kokoro_phoneme_chunks(self.phonemize(text), max_symbols=max_symbols)

    def __call__(self, text: str) -> Tuple[str, None]:
        return self.phonemize(text), None


__all__ = [
    "KANA_TO_IPA",
    "KokoroJapaneseG2P",
    "japanese_text_to_kokoro_phonemes",
    "normalize_japanese_numbers",
    "split_kokoro_phoneme_chunks",
    "tokenize_japanese",
]
