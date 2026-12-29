"""Supported conversation languages, local voice choices and safe app intents."""
from __future__ import annotations

from dataclasses import dataclass
import re
import unicodedata


@dataclass(frozen=True, slots=True)
class Language:
    name: str
    native: str
    kokoro_locale: str | None
    kokoro_voice: str | None
    piper_path: str
    sample: str


# Nepali first in selectors. English remains the backwards-compatible default.
LANGUAGES: dict[str, Language] = {
    "ne": Language("Nepali", "नेपाली", None, None, "ne/ne_NP/google/medium", "नमस्कार! म फोर्ज हुँ। तपाईंलाई के सहयोग गर्न सक्छु?"),
    "en": Language("English", "English", "en-us", "af_heart", "en/en_US/lessac/medium", "Hello! Forge is ready. How can I help?"),
    "hi": Language("Hindi", "हिन्दी", "hi", "hf_alpha", "hi/hi_IN/pratham/medium", "नमस्ते! मैं फोर्ज हूँ। मैं आपकी कैसे मदद कर सकता हूँ?"),
    "zh": Language("Mandarin Chinese", "普通话", "cmn", "zf_xiaobei", "zh/zh_CN/huayan/medium", "你好！我是 Forge。有什么可以帮你的吗？"),
    "es": Language("Spanish", "Español", "es", "ef_dora", "es/es_ES/davefx/medium", "¡Hola! Forge está listo. ¿En qué puedo ayudarte?"),
    "fr": Language("French", "Français", "fr-fr", "ff_siwis", "fr/fr_FR/siwis/medium", "Bonjour ! Forge est prêt. Comment puis-je vous aider ?"),
    "it": Language("Italian", "Italiano", "it", "if_sara", "it/it_IT/riccardo/x_low", "Ciao! Forge è pronto. Come posso aiutarti?"),
}


def language_code(value: str | None) -> str | None:
    if not value:
        return None
    code = value.strip().lower().replace("_", "-").split("-")[0]
    return {"cmn": "zh", "eng": "en", "nep": "ne", "hin": "hi", "spa": "es", "fra": "fr", "ita": "it"}.get(code, code) if code in LANGUAGES or code in {"cmn", "eng", "nep", "hin", "spa", "fra", "ita"} else None


def language_labels() -> dict[str, str]:
    return {code: f"{entry.native} · {entry.name}" if entry.native != entry.name else entry.name for code, entry in LANGUAGES.items()}


def clean_text(text: str) -> str:
    text = unicodedata.normalize("NFC", text).casefold()
    return " ".join(text.strip(" \t\r\n.,!?;:。！？।॥¿¡").split())


# Exact aliases only. App identities and commands remain unmodified after matching.
_APP_ALIASES = {
    "Browser": ("ब्राउजर", "ब्राउज़र", "वेब ब्राउजर", "वेब ब्राउज़र", "浏览器", "navegador", "navigateur", "browser web", "navigatore"),
    "Firefox": ("फायरफक्स", "फायर फक्स", "फायरफॉक्स", "फायर फॉक्स", "फायरफोक्स", "फायर फोक्स", "फायरफक्स्", "火狐", "火狐浏览器"),
    "Brave": ("ब्रेभ", "ब्रेव", "勇敢浏览器"),
    "TLauncher": ("टीलन्चर", "टी लन्चर", "टीलॉन्चर", "टी लॉन्चर", "टी लांचर", "टि लन्चर", "t launcher"),
    "Calculator": ("क्यालकुलेटर", "कैलकुलेटर", "गणक", "计算器", "calculadora", "calculatrice", "calcolatrice"),
    "File Manager": ("फाइल म्यानेजर", "फाइल मेनेजर", "फाइल प्रबन्धक", "फाइल व्यवस्थापक", "फ़ाइल मैनेजर", "फ़ाइल प्रबंधक", "文件管理器", "gestor de archivos", "explorador de archivos", "gestionnaire de fichiers", "explorateur de fichiers", "gestore file", "gestore dei file"),
    "Terminal": ("टर्मिनल", "टर्मीनल", "终端", "terminal", "terminale"),
    "Text Editor": ("टेक्स्ट एडिटर", "पाठ सम्पादक", "टेक्स्ट एडिटर", "文本编辑器", "editor de texto", "éditeur de texte", "editor di testo"),
    "Microsoft Edge": ("माइक्रोसफ्ट एज", "微软 Edge", "微软浏览器"),
    "Chrome": ("क्रोम", "गुगल क्रोम", "गूगल क्रोम", "谷歌浏览器", "谷歌 Chrome"),
}
def _alias_key(text: str) -> str:
    return clean_text(text).replace("\u093c", "")


_ALIAS_LOOKUP = {_alias_key(alias): name for name, aliases in _APP_ALIASES.items() for alias in (name, *aliases)}
_COMPACT_ALIASES = {key.replace(" ", ""): value for key, value in _ALIAS_LOOKUP.items()}


def canonical_app_name(name: str) -> str:
    label = name.strip(" \t\r\n.,!?;:。！？।॥¿¡")
    normalized = _alias_key(label)
    return _ALIAS_LOOKUP.get(normalized, _COMPACT_ALIASES.get(normalized.replace(" ", ""), label))


def aliases_for_app(name: str) -> tuple[str, ...]:
    canonical = canonical_app_name(name)
    return (canonical, *_APP_ALIASES.get(canonical, ()))


_COMMANDS = (
    r"(?:कृपया\s+)?(.+?)\s*(?:लाई|लाइ)?\s+(?:खोल्नुहोस्?|खोलिदिनुहोस्?|खोल्दिनुहोस्?|खोल्दिनुस्|खोलिदेऊ|खोलिदेउ|खोल्देऊ|खोल्देउ|खोलिदिनुस्|खोलिदिनु|खोल्नु|खोल्नुस्|खोल्नुस|खोलौँ|खोलौँला|खोल|खोल्न|खोलिदे|खोल्दे|खोला|(?:ओपन|open)\s+(?:गर|गर्नुहोस्|गर्नुस्))(?:\s+(?:न|त|है|होस्|प्लीज))?",
    r"(?:कृपया\s+)?(.+?)\s+(?:खोलिए|खोलो|खोलें|खोल दो|खोल दीजिए|खोलना|चालू करो|शुरू करो)(?:\s+प्लीज)?",
    r"(?:please\s+)?(.+?)\s+(?:kholnus|kholnuhos|kholideu|kholna|khola|khol|kholo)(?:\s+(?:na|hai|please))?",
    r"(.+?)\s+(?:open|launch|start)\s+(?:gara|gar|garnu|garnuhos)(?:\s+(?:na|hai|please))?",
    r"(?:请\s*)?(?:打开|开启|启动|运行)\s*(.+?)(?:\s*(?:吧|谢谢))?",
    r"(?:por favor\s+)?(?:abre|abrir|inicia|iniciar|ejecuta)\s+(?:el\s+|la\s+)?(.+?)(?:\s+por favor)?",
    r"(?:s'il vous plaît\s+)?(?:ouvre|ouvrir|lance|lancer|démarre)\s+(?:le\s+|la\s+|l['’])?(.+?)(?:\s+s'il vous plaît)?",
    r"(?:per favore\s+)?(?:apri|aprire|avvia|avviare|lancia)\s+(?:il\s+|la\s+|l['’])?(.+?)(?:\s+per favore)?",
)
# Reject multi-action instructions in every selected language; they remain project goals.
_COMPOUND = re.compile(r"\b(?:and|then|योजना|परियोजना|प्रोजेक्ट|बनाऊ|बनाउनु|बनाइ|डाउनलोड|स्थापित|इंस्टॉल|और|फिर|बनाओ|proyecto|archivo|descarga|et puis|projet|fichier|télécharge|progetto|scarica|puis|luego|poi|y después)\b|然后|并且|下载|项目|安装|बनाएर|गरेर|अनि|त्यसपछि", re.I)


def compound_request(text: str) -> bool:
    return bool(_COMPOUND.search(text))


def local_app_query(text: str) -> str | None:
    cleaned = unicodedata.normalize("NFC", text).strip(" \t\r\n.,!?;:。！？।॥¿¡")
    if _COMPOUND.search(cleaned) or len(cleaned) > 110:
        return None
    for pattern in _COMMANDS:
        match = re.fullmatch(pattern, cleaned, re.I)
        if not match:
            continue
        name = match.group(1).strip()
        name = re.sub(r"(?:लाई|लाइ)$", "", name).strip()
        if name and not re.search(r"[/\\:;\n\r]", name) and len(name) <= 64:
            return canonical_app_name(name)
    return None


_NEPALI_MARKERS = ("तपाईं", "तिमी", "गर्नु", "गर्न", "गरेर", "खोल्नु", "खोलिदे", "छु", "छैन", "होइन", "भनेको", "कसरी", "के हो", "कति", "किन", "होस्", "नमस्कार", "मलाई", "अहिले", "नेपाली", "दिनुहोस्", "खोज्नुहोस्")
_HINDI_MARKERS = ("आप", "आपका", "मुझे", "करो", "कीजिए", "खोलो", "खोलिए", "है", "हैं", "क्या", "क्यों", "कैसे", "नमस्ते", "करना", "बताओ", "बताइए", "हिन्दी")
_LATIN_MARKERS = {
    "es": ("abre", "abrir", "hola", "cómo", "qué", "cuándo", "dónde", "por favor", "investiga", "busca", "gracias", "quiero"),
    "fr": ("ouvre", "ouvrir", "bonjour", "comment", "pourquoi", "quand", "où", "recherche", "merci", "s'il vous plaît", "explique"),
    "it": ("apri", "aprire", "ciao", "come", "perché", "quando", "dove", "cerca", "grazie", "per favore", "spiega"),
    "en": ("open", "launch", "hello", "what", "how", "when", "where", "why", "please", "research", "explain", "tell me"),
    "ne": ("khola", "kholnus", "kholideu", "khol", "kasto", "kasari", "malai", "nepali", "namaskar", "garna", "gara"),
}


def detect_text_language(text: str, fallback: str = "ne") -> str | None:
    label = clean_text(text)
    if re.search(r"[\u4e00-\u9fff]", label):
        return "zh"
    if re.search(r"[\u0900-\u097f]", label):
        ne = sum(marker in label for marker in _NEPALI_MARKERS)
        hi = sum(marker in label for marker in _HINDI_MARKERS)
        return "ne" if ne > hi else "hi" if hi > ne else (fallback if fallback in {"ne", "hi"} else "ne")
    scores = {code: sum(bool(re.search(r"(?<!\w)" + re.escape(marker) + r"(?!\w)", label)) for marker in markers)
              for code, markers in _LATIN_MARKERS.items()}
    winner = max(scores, key=scores.get)
    return winner if scores[winner] and list(scores.values()).count(scores[winner]) == 1 else None


def conversation_code(preference: str, text: str = "", *, detected: str | None = None, fallback: str = "en") -> str:
    if preference != "auto":
        return language_code(preference) or "en"
    return language_code(detected) or detect_text_language(text, fallback) or language_code(fallback) or "en"


def recognition_code(config) -> str | None:
    setting = config.voice_stt_language
    if setting == "preferred":
        setting = config.conversation_language
    return None if setting == "auto" else language_code(setting)


def piper_filename(language: str) -> str:
    _, locale, speaker, quality = LANGUAGES[language].piper_path.split("/")
    return f"{locale}-{speaker}-{quality}.onnx"


_LOCAL_NAMES = {
    "ne": {"Firefox": "फायरफक्स", "Brave": "ब्रेभ", "TLauncher": "टी लन्चर", "Browser": "ब्राउजर", "Calculator": "क्यालकुलेटर", "File Manager": "फाइल म्यानेजर", "Terminal": "टर्मिनल", "Text Editor": "टेक्स्ट एडिटर"},
    "hi": {"Firefox": "फ़ायरफ़ॉक्स", "Brave": "ब्रेव", "Browser": "ब्राउज़र", "Calculator": "कैलकुलेटर", "File Manager": "फ़ाइल मैनेजर", "Terminal": "टर्मिनल"},
    "zh": {"Firefox": "火狐", "Browser": "浏览器", "Calculator": "计算器", "File Manager": "文件管理器", "Terminal": "终端"},
    "es": {"Browser": "navegador", "Calculator": "calculadora", "File Manager": "gestor de archivos", "Text Editor": "editor de texto"},
    "fr": {"Browser": "navigateur", "Calculator": "calculatrice", "File Manager": "gestionnaire de fichiers", "Text Editor": "éditeur de texte"},
    "it": {"Browser": "navigatore", "Calculator": "calcolatrice", "File Manager": "gestore file", "Terminal": "terminale", "Text Editor": "editor di testo"},
}


def spoken_command(language: str, app: str, *, local_name: bool = True) -> str:
    canonical = canonical_app_name(app)
    name = _LOCAL_NAMES.get(language, {}).get(canonical, app) if local_name else app
    pattern = {"ne": "{app} खोल्नुहोस्", "hi": "{app} खोलिए", "zh": "打开{app}", "es": "Abre {app}",
               "fr": "Ouvre {app}", "it": "Apri {app}", "en": "Open {app}"}.get(language, "Open {app}")
    return pattern.format(app=name)
