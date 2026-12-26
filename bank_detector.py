
import re
import unicodedata


BANK_ALIASES = {
    "Commercial Bank of Ethiopia": [
        "commercial bank of ethiopia",
        "cbe",
        "ንግድ ባንክ",
    ],
    "Telebirr": [
        "telebirr",
        "tele birr",
    ],
    "Awash Bank": [
        "awash bank",
        "awash international bank",
    ],
    "Dashen Bank": [
        "dashen bank",
    ],
    "Bank of Abyssinia": [
        "bank of abyssinia",
        "boa",
    ],
    "Wegagen Bank": [
        "wegagen bank",
    ],
    "Cooperative Bank of Oromia": [
        "cooperative bank of oromia",
        "oromia bank",
    ],
    "Nib International Bank": [
        "nib international bank",
        "nib bank",
    ],
    "Oromia Bank": [
        "oromia bank",
    ],
    "Zemen Bank": [
        "zemen bank",
    ],
    "Bunna Bank": [
        "bunna bank",
    ],
    "Hibret Bank": [
        "hibret bank",
        "united bank",
    ],
    "Enat Bank": [
        "enat bank",
    ],
    "Berhan Bank": [
        "berhan bank",
    ],
    "Lion International Bank": [
        "lion international bank",
    ],
    "Siinqee Bank": [
        "siinqee bank",
    ],
    "Amhara Bank": [
        "amhara bank",
    ],
    "Tsehay Bank": [
        "tsehay bank",
    ],
    "Gadaa Bank": [
        "gadaa bank",
    ],
    "Global Bank Ethiopia": [
        "global bank ethiopia",
    ],
    "Bank of America": [
        "bank of america",
    ],
    "JPMorgan Chase": [
        "jpmorgan chase",
        "chase bank",
    ],
    "Citibank": [
        "citibank",
        "citi bank",
    ],
    "Wells Fargo": [
        "wells fargo",
    ],
    "HSBC": [
        "hsbc",
    ],
    "Barclays": [
        "barclays",
    ],
    "Standard Chartered": [
        "standard chartered",
    ],
    "Deutsche Bank": [
        "deutsche bank",
    ],
    "BNP Paribas": [
        "bnp paribas",
    ],
    "Santander": [
        "santander",
    ],
    "UBS": [
        "ubs",
    ],
    "Royal Bank of Canada": [
        "royal bank of canada",
        "rbc",
    ],
    "TD Bank": [
        "td bank",
        "toronto dominion",
    ],
    "Emirates NBD": [
        "emirates nbd",
    ],
    "First Abu Dhabi Bank": [
        "first abu dhabi bank",
        "fab bank",
    ],
    "Qatar National Bank": [
        "qatar national bank",
        "qnb",
    ],
    "Saudi National Bank": [
        "saudi national bank",
        "snb",
    ],
    "Abu Dhabi Commercial Bank": [
        "abu dhabi commercial bank",
        "adcb",
    ],
    "Mashreq Bank": [
        "mashreq bank",
    ],
    "State Bank of India": [
        "state bank of india",
        "sbi",
    ],
    "HDFC Bank": [
        "hdfc bank",
    ],
    "ICICI Bank": [
        "icici bank",
    ],
    "Standard Bank": [
        "standard bank",
    ],
    "Equity Bank": [
        "equity bank",
    ],
    "KCB Bank": [
        "kcb bank",
        "kenya commercial bank",
    ],
    "Absa Bank": [
        "absa bank",
    ],
}


def normalize_text(text):
    text = unicodedata.normalize("NFKC", text or "")
    return re.sub(r"\s+", " ", text).strip().lower()


def detect_bank(text):
    """
    Returns:
        (bank_name, category)

    category is either 'identified' or 'other'.
    """
    normalized = normalize_text(text)

    if not normalized:
        return "Other Banks", "other"

    matches = []

    for bank_name, aliases in BANK_ALIASES.items():
        for alias in aliases:
            alias_normalized = normalize_text(alias)

            pattern = (
                r"(?<![a-z0-9])"
                + re.escape(alias_normalized)
                + r"(?![a-z0-9])"
            )

            if re.search(pattern, normalized):
                matches.append((len(alias_normalized), bank_name))
                break

    if matches:
        # Prefer the longest matching bank name.
        matches.sort(reverse=True)
        return matches[0][1], "identified"

    return "Other Banks", "other"


def detect_provider(text):
    """
    Compatibility helper for older bot code.
    """
    bank_name, category = detect_bank(text)
    return bank_name
