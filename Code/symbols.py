"""Broker symbol catalog: categories, display labels, badges and search."""

import re

import MetaTrader5 as mt5

CATEGORIES = ["Metals", "Energies", "Forex", "Crypto", "Indices", "Stocks", "Other"]

METALS = {"XAU": "Au", "XAG": "Ag", "XPT": "Pt", "XPD": "Pd"}
ENERGY_NAMES = ("OIL", "BRENT", "WTI", "XTI", "XBR", "XNG", "NGAS", "NATGAS", "GASOIL")

# Badge colours per category: (fill, text). Metals use the gold coin.
BADGE_COLORS = {
    "Energies": ((217, 119, 6), (255, 255, 255)),
    "Forex": ((37, 99, 235), (255, 255, 255)),
    "Crypto": ((247, 147, 26), (255, 255, 255)),
    "Indices": ((124, 58, 237), (255, 255, 255)),
    "Stocks": ((13, 148, 136), (255, 255, 255)),
    "Other": ((82, 82, 91), (255, 255, 255)),
}

# Words people type that brokers spell differently.
ALIASES = {
    "gold": ["xau"], "silver": ["xag"], "platinum": ["xpt"], "palladium": ["xpd"],
    "oil": ["oil", "brent", "wti", "xti", "xbr"], "crude": ["oil", "brent", "wti"],
    "gas": ["xng", "ngas", "natural gas"], "bitcoin": ["btc"], "ethereum": ["eth"],
    "dow": ["us30"], "nasdaq": ["ustec", "nas100", "us100", "tech 100"],
    "sp500": ["us500", "spx"], "s&p": ["us500", "spx"],
    "dax": ["de30", "de40", "ger"], "euro": ["eur"], "pound": ["gbp"], "yen": ["jpy"],
}


def core_name(name):
    """Broker name without account-type suffixes: XAUUSDm -> XAUUSD, EURUSD.r -> EURUSD."""
    core = re.split(r"[.#_]", name, 1)[0]
    return re.sub(r"[a-z]+$", "", core) or name


def category(info):
    path = (info.path or "").lower()
    core = core_name(info.name).upper()
    if info.currency_base in METALS or core[:3] in METALS:
        return "Metals"
    if "energ" in path or any(k in core for k in ENERGY_NAMES):
        return "Energies"
    if "crypto" in path:
        return "Crypto"
    if ("indic" in path and "indicator" not in path) or "index" in path:
        return "Indices"
    if "stock" in path or "share" in path or "equit" in path:
        return "Stocks"
    if "forex" in path or "fx" in path.split("\\"):
        return "Forex"
    return "Other"


def display_label(info):
    """Short label for the chip: XAU/USD, EUR/USD, BTC/USD, USOIL, US30, AAPL."""
    core = core_name(info.name).upper()
    base, quote = info.currency_base, info.currency_profit
    if base and quote and base != quote and core == base + quote:
        return f"{base}/{quote}"
    return core


def badge(info, cat=None):
    """(text, fill, text_colour) for the round icon; fill None = gold coin."""
    cat = cat or category(info)
    core = core_name(info.name).upper()
    if cat == "Metals":
        return METALS.get(info.currency_base) or METALS.get(core[:3], "Au"), None, None
    fill, fg = BADGE_COLORS.get(cat, BADGE_COLORS["Other"])
    if cat == "Energies":
        text = "Gas" if ("NG" in core or "GAS" in core) else "Oil"
    elif cat in ("Forex", "Crypto") and info.currency_base and len(info.currency_base) <= 4:
        text = info.currency_base
    else:
        text = core[:3]
    return text, fill, fg


class Entry:
    """One catalog row. Also quacks like SymbolInfo for category/badge/label."""

    __slots__ = ("name", "path", "currency_base", "currency_profit",
                 "core", "desc", "cat", "label", "haystack")

    def __init__(self, info):
        self.name = info.name
        self.path = info.path
        self.currency_base = info.currency_base
        self.currency_profit = info.currency_profit
        self.core = core_name(info.name).upper()
        self.desc = info.description or ""
        self.cat = category(info)
        self.label = display_label(info)
        self.haystack = f"{self.name} {self.core} {self.desc} {info.path}".lower()


def load_catalog():
    """All symbols the broker offers, as Entry objects (needs mt5 initialised)."""
    syms = mt5.symbols_get() or ()
    return [Entry(s) for s in syms]


def _terms(token):
    """The typed word plus broker spellings of it ("nas" -> nasdaq -> ustec, nas100...)."""
    terms = [token]
    for word, alts in ALIASES.items():
        if word == token or (len(token) >= 3 and word.startswith(token)):
            terms += alts
    return terms


def _popularity(core):
    """Tie-break: USD pairs first (XAUUSD before XAUAUD, BTCUSD before BTCJPY)."""
    return 0 if core.endswith("USD") or core.startswith("USD") else 1


def search(entries, query, cat="All"):
    """Filter + rank entries. Every token must match (name, description or alias)."""
    tokens = [t for t in re.split(r"[\s/]+", query.lower().strip()) if t]
    results = []
    for e in entries:
        if cat != "All" and e.cat != cat:
            continue
        if not tokens:
            results.append((CATEGORIES.index(e.cat), e.core, e))
            continue
        score = 0
        ok = True
        for t in tokens:
            best = None
            for term in _terms(t):
                core = e.core.lower()
                if core == term.replace(" ", ""):
                    s = 0
                elif core.startswith(term):
                    s = 1
                elif term in core:
                    s = 2
                elif re.search(r"\b" + re.escape(term), e.desc.lower()):
                    s = 3
                elif term in e.haystack:
                    s = 4
                else:
                    continue
                best = s if best is None else min(best, s)
            if best is None:
                ok = False
                break
            score += best
        if ok:
            results.append((score, _popularity(e.core), len(e.core), e.core, e))
    results.sort(key=lambda r: r[:-1])
    return [r[-1] for r in results]
