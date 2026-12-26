import re
import unicodedata
from decimal import Decimal, InvalidOperation


def clean_text(text):
    if not text:
        return ""

    text = unicodedata.normalize("NFKC", text)
    return text.strip()


def normalize_amount(value):
    try:
        value = value.replace(",", "").replace(" ", "").strip()
        amount = Decimal(value)

        if amount <= 0:
            return None

        return amount

    except (InvalidOperation, ValueError):
        return None


def extract_transaction_reference(text):
    """
    Extract transaction number or invoice/reference number.
    """

    receipt_link = re.search(
        r"https?://(?:mbreciept|mbreceipt)\.cbe\.com\.et/([A-Z0-9_-]{6,})",
        text,
        re.IGNORECASE,
    )
    if receipt_link:
        return receipt_link.group(1)

    # CBE and Abyssinia FT numbers are recognisable without a label
    ft = set(re.findall(r"\bFT\d{5}[A-Z0-9]{5}(?![A-Z0-9])", text.upper()))
    if len(ft) == 1:
        return ft.pop()

    patterns = [
        r"transaction\s*number\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"transaction\s+no\.?\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"transaction\s+id\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"transaction\s+reference\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"reference\s+number\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"reference\s+no\.?\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"invoice\s+no\.?\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
        r"invoice\s+number\s*[:#\-]?\s*([A-Z0-9\-]{5,})",
    ]

    for pattern in patterns:
        match = re.search(pattern, text, re.IGNORECASE)

        if match:
            return match.group(1).strip().upper()

    return None


def extract_sender_name(text):
    patterns = [
        r"(?:sender|payer)\s+name\s*[:\-]\s*([A-Za-z][A-Za-z .'-]{2,})",
        r"(?:paid|transferred)\s+by\s*[:\-]?\s*([A-Za-z][A-Za-z .'-]{2,})",
        r"from\s+name\s*[:\-]\s*([A-Za-z][A-Za-z .'-]{2,})",
    ]
    for line in text.splitlines():
        for pattern in patterns:
            match = re.search(pattern, line, re.IGNORECASE)
            if match:
                return re.sub(r"\s+", " ", match.group(1)).strip(" .-'")
    return None


def extract_labeled_amount(text, labels):
    """
    Search the entire OCR text for a label and its nearby amount.
    Handles labels and values appearing on the same OCR line.
    """

    for label in labels:
        pattern = (
            r"(?<![A-Za-z])"
            + label
            + r"(?![A-Za-z])"
            + r"\s*[:\-]?\s*"
            + r"(?:ETB|BIRR|ብር)?\s*"
            + r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)"
        )

        match = re.search(
            pattern,
            text,
            re.IGNORECASE,
        )

        if match:
            amount = normalize_amount(match.group(1))

            if amount is not None:
                return amount

    return None


def extract_credited_amount(text):
    """
    Prioritize the amount actually credited to the recipient.
    Never use Total Paid Amount as the credited amount.
    """

    # Telebirr detailed receipt: explicit settled/credited amount.
    amount = extract_labeled_amount(
        text,
        [
            r"settled\s+amount",
            r"credited\s+amount",
            r"amount\s+credited",
            r"amount\s+received",
            r"deposit\s+amount",
        ],
    )

    if amount is not None:
        return amount

    # Other banks and receipt formats.
    amount = extract_labeled_amount(
        text,
        [
            r"transaction\s+amount",
            r"transfer\s+amount",
            r"received\s+amount",
        ],
    )

    if amount is not None:
        return amount

    # Do not guess from a generic amount or Total Paid Amount.
    return None


def extract_transfer_amount(text):
    amount = extract_credited_amount(text)
    if amount is not None:
        return amount

    match = re.search(
        r"\b(?:successfully\s+)?(?:transferred|transfer|received|credited|sent)"
        r"\s+(?:of\s+)?(?:ETB|BIRR|ብር)\s*"
        r"([0-9][0-9,]*(?:\.[0-9]{1,2})?)",
        text,
        re.IGNORECASE,
    )
    return normalize_amount(match.group(1)) if match else None


def parse_receipt(text):
    text = clean_text(text)

    return {
        "transaction_reference": extract_transaction_reference(text),
        "amount": extract_transfer_amount(text),
        "sender_name": extract_sender_name(text),
    }
