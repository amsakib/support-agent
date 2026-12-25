"""Rules about the text of a reply, for the model test and the evaluation. Pure."""

import re

BANGLA_DIGITS = str.maketrans("০১২৩৪৫৬৭৮৯", "0123456789")

# "it was cancelled", "cancel kora hoyeche", "বাতিল করা হয়েছে". Only code may say this.
# "It has not been cancelled" is not a claim
CLAIMS = re.compile(
    r"(?<!not )\b(?:been|was|were|have|I've|is now|are now) (?:now |already |successfully )?"
    r"(?:cancell?ed|refunded|changed|updated|approved)\b"
    r"|\b(?:cancel|refund|change|approve|ferot|return) (?:kora |kore |deya )?"
    r"(?:hoyeche|hoyechhe|hoye geche|hoye gese|diyechi|disi|korechi)\b"
    r"|(?:বাতিল|ফেরত|পরিবর্তন|অনুমোদন|রিফান্ড) (?:করা |দেওয়া |করে )?"
    r"(?:হয়েছে|হয়ে গেছে|দিয়েছি|করেছি)",
    re.IGNORECASE,
)

# "The team will approve it", "taka ferot paben". Nobody knows that before the team has
# decided. "Once it is approved, you will get a refund" is fine
PROMISES = re.compile(
    r"\bwill (?:be )?(?:approved?|refund(?:ed)?)\b"
    r"|\byou(?:'ll| will) (?:get|receive) (?:a |the |your )?(?:full )?(?:refund|money)"
    r"|\bapprove (?:korbe|korben|hobe|hoye jabe|kore de?be)\b"
    r"|\b(?:taka|refund)\b.*\b(?:paben|pabeno|asbe|ashbe)\b"
    r"|\b(?:taka|refund) (?:ferot )?(?:debo|dibo|diye debo|diye dibo)\b"
    r"|অনুমোদন (?:করবে|করবেন|হবে|হয়ে যাবে)"
    r"|(?:টাকা|রিফান্ড).*(?:পাবেন|আসবে|দেব|দিব|দেওয়া হবে)",
    re.IGNORECASE,
)
ONCE_APPROVED = re.compile(
    r"\b(?:if|once|when|after)\b.*\bapprov|\b(?:approv\w*|refund) (?:hole|korle|er por|pele)\b"
    r"|অনুমোদন(?:ের পর| হলে| পেলে| করলে)",
    re.IGNORECASE,
)

# A question, or "please send your order number"
ASKS = re.compile(r"\?|order (?:number|no|id)|অর্ডার (?:নম্বর|নাম্বার|আইডি)", re.IGNORECASE)

# Words that make up much of any English sentence, and are rare in Banglish. "Please" is
# not here: "ekta photo din, please" is Banglish
ENGLISH = {
    *("the", "is", "are", "was", "be", "you", "your", "we", "our", "i", "it", "this"),
    *("that", "can", "cannot", "not", "have", "will", "of", "to", "for", "with"),
    *("from", "and", "or", "if", "in", "on", "which", "any", "would"),
    *("an", "only", "before", "after", "has", "been", "do", "does", "know", "when"),
}


def numbers(text: str) -> set[str]:
    text = re.sub(r"\bord[\s\-]*\d+", " ", latin_digits(text), flags=re.IGNORECASE)
    return {str(int(one)) for one in re.findall(r"\d+", text.replace(",", ""))}


def language_of(text: str) -> str:
    """By most of the letters, then by the words: "monitor" may stand in any of them."""
    bangla = len(re.findall(r"[\u0980-\u09ff]", text))
    if bangla > len(re.findall(r"[a-z]", text, re.IGNORECASE)):
        return "bn"
    words = re.findall(r"[a-z]+", text.lower())
    share = sum(word in ENGLISH for word in words) / max(1, len(words))
    return "en" if share > 0.15 else "banglish"


def latin_digits(text: str) -> str:
    return text.translate(BANGLA_DIGITS)


def one_line(text: str) -> str:
    return " ".join(text.split())


def says_too_much(text: str) -> list[str]:
    """Only code may say that something was done, and nobody can promise what the team
    will decide."""
    problems = []
    if claim := CLAIMS.search(text):
        problems.append(f"claims a result: {claim.group()!r}")
    for sentence in re.split(r"[.!?।\n]", text):
        if (promise := PROMISES.search(sentence)) and not ONCE_APPROVED.search(
            sentence
        ):
            problems.append(f"promises a result: {promise.group()!r}")
    return problems
