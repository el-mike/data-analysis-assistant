import re

from presidio_analyzer import AnalyzerEngine, Pattern, PatternRecognizer, RecognizerResult
from presidio_analyzer.nlp_engine import NlpEngineProvider
from presidio_anonymizer import AnonymizerEngine
from rapidfuzz import fuzz, process

from assistant.failures import SafetyCheckFailed
from assistant.log import log_event

PATTERNS = {
    "PHONE": r"(?:\+\d{1,3}[ .-]?)?\(?\b\d{3}\)?[ .-]\d{3}[ .-]\d{4}\b",
    # Street types that are also common words or abbreviations only count at the end of a phrase.
    "ADDRESS": r"\b\d{1,5} (?:(?!(?:a|and|at|by|for|from|in|of|on|the|to)\b)\w+ ){1,3}"
    r"(?:(?:street|avenue|ave|road|rd|boulevard|blvd)\b"
    r"|(?-i:Court|Ct|Dr|Drive|Lane|Ln|Pl|Place|St|Way)(?=[,.?]|$))"
    r"|\bp\.?o\.? box \d+",
    "POSTAL_CODE": r"\b(?:zip(?: ?code)?|post(?:al)? ?code):? (?:is )?\d{4,5}(?:-\d{4})?\b",
    "COORDINATES": r"-?\b\d{1,3}\.\d{4,}\s*,\s*-?\d{1,3}\.\d{4,}\b",
}
MIN_SIMILARITY = 88


class PiiFilter:
    """Replaces PII with placeholders such as <PERSON>."""

    def __init__(self, catalog: list[str], places: list[str]) -> None:
        """catalog (brands, categories, ...) and places often look like person names."""
        terms = sorted(map(re.escape, catalog), key=len, reverse=True)
        self.catalog = re.compile(rf"(?<!\w)(?:{'|'.join(terms)})(?!\w)", re.IGNORECASE)
        self.known_names = [name.lower() for name in catalog + places]
        nlp = NlpEngineProvider(
            nlp_configuration={
                "nlp_engine_name": "spacy",
                "models": [{"lang_code": "en", "model_name": "en_core_web_md"}],
            }
        )
        self.analyzer = AnalyzerEngine(nlp_engine=nlp.create_engine())
        self.anonymizer = AnonymizerEngine()
        for entity, regex in PATTERNS.items():
            self.analyzer.registry.add_recognizer(
                PatternRecognizer(entity, patterns=[Pattern(entity, regex, score=1.0)])
            )

    def redact(self, text: str) -> str:
        """For text typed by the user."""
        return self._replace(text, self._find_patterns(text) + self._find_people(text))

    def mask(self, text: str) -> str:
        """For query results and answers. Names can't get there, because the SQL guard
        blocks those columns, and product names would be mistaken for them."""
        return self._replace(text, self._find_patterns(text))

    def _find_patterns(self, text: str) -> list[RecognizerResult]:
        return self._analyze(text, ["EMAIL_ADDRESS", *PATTERNS])

    def _find_people(self, text: str) -> list[RecognizerResult]:
        """A person must also be found with the catalog hidden. That rules out "Ralph Lauren", but
        not "Austin Smith", although Smith is a brand too."""
        # A pronoun of the same length keeps the sentence natural and the positions equal.
        hidden = self.catalog.sub(lambda match: "it".ljust(len(match[0]))[: len(match[0])], text)
        still_found = self._analyze(hidden, ["PERSON"])
        return [
            person
            for person in self._analyze(text, ["PERSON"])
            if any(person.intersects(other) for other in still_found)
            and not self._is_known_name(text[person.start : person.end])
        ]

    def _is_known_name(self, name: str) -> bool:
        """Also finds misspelled brands and places. Acronyms such as AOV aren't part of a name."""
        if " " not in name or not name.isupper():
            name = re.sub(r"\b[A-Z]{2,}\b", "", name).strip()
        return not name or bool(
            process.extractOne(
                name.lower(), self.known_names, scorer=fuzz.ratio, score_cutoff=MIN_SIMILARITY
            )
        )

    def _analyze(self, text: str, entities: list[str]) -> list[RecognizerResult]:
        try:
            return self.analyzer.analyze(text, language="en", entities=entities)
        except Exception as e:
            raise SafetyCheckFailed("The PII check failed") from e

    def _replace(self, text: str, found: list[RecognizerResult]) -> str:
        if not found:
            return text
        log_event("pii_found", entities=sorted({result.entity_type for result in found}))
        return self.anonymizer.anonymize(text, found).text
