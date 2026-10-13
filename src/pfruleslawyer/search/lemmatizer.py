"""Lemmatizer for normalizing words to their base form."""

import re

import spacy
from nltk.stem import PorterStemmer

# spaCy model for lemmatization
SPACY_MODEL = "en_core_web_sm"

# Markdown escape sequences like ``\*`` or ``\_``. Section titles scraped from
# the site keep these escapes, and spaCy glues the backslash onto the preceding
# word, which then fails ``is_alpha`` and is silently dropped.
_MARKDOWN_ESCAPE_RE = re.compile(r"\\(.)")


class Lemmatizer:
    """Lemmatizer for normalizing words to their base form.

    Uses a hybrid approach: spaCy lemmatization for words spaCy knows, with
    Porter stemming as a fallback only for words outside spaCy's lemma tables
    (e.g. 'polymorphed', 'spellcasting', 'bloodragers').

    Stemming everything was the previous behaviour, but Porter strips
    derivational suffixes too, which merged unrelated words such as
    'divine'/'divination' -> 'divin' and 'wit'/'witness' -> 'wit'. Restricting
    the stemmer to unknown words keeps the recall benefit for domain terms
    without those collisions.
    """

    _instance: "Lemmatizer | None" = None
    _nlp: spacy.Language | None = None
    _stemmer: PorterStemmer | None = None
    _known_lemmas: frozenset[str] | None = None

    def __new__(cls) -> "Lemmatizer":
        """Singleton pattern to avoid loading model multiple times."""
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def _ensure_model(self) -> spacy.Language:
        """Lazy load the spaCy model and its table of known lemmas."""
        if self._nlp is None:
            # Disable unnecessary pipeline components for speed
            self._nlp = spacy.load(SPACY_MODEL, disable=["parser", "ner"])
            self._known_lemmas = self._load_known_lemmas(self._nlp)
        return self._nlp

    @staticmethod
    def _load_known_lemmas(nlp: spacy.Language) -> frozenset[str]:
        """Collect every base form listed in spaCy's rule lemmatizer index.

        The rule-based lemmatizer ships a ``lemma_index`` table of known base
        forms per part of speech. If a lemma is in that table spaCy produced a
        real word; otherwise it fell back to a rule-generated guess (e.g.
        'polymorphe') and the Porter stemmer is a better normalizer.

        Returns an empty set if the tables are unavailable, in which case every
        word is stemmed (the old behaviour).
        """
        try:
            lemmatizer = nlp.get_pipe("lemmatizer")
            index = lemmatizer.lookups.get_table("lemma_index")
        except (KeyError, AttributeError):
            return frozenset()
        known: set[str] = set()
        for forms in index.values():
            known.update(forms)
        return frozenset(known)

    def _ensure_stemmer(self) -> PorterStemmer:
        """Lazy load the Porter stemmer."""
        if self._stemmer is None:
            self._stemmer = PorterStemmer()
        return self._stemmer

    def warmup(self) -> None:
        """Eagerly load models to avoid first-query latency.

        Call this at application startup to pre-load the spaCy model
        and Porter stemmer, which would otherwise load lazily on first use.
        """
        self._ensure_model()
        self._ensure_stemmer()

    def _normalize_word(self, token: spacy.tokens.Token) -> str:
        """Normalize a single token.

        Uses spaCy's lemma when it is a known English base form. Otherwise the
        word is a domain term spaCy could not lemmatize reliably, so the Porter
        stem of the original surface form is used instead. Stemming the surface
        form (not spaCy's guess) keeps inflections of the same unknown word
        consistent, e.g. 'polymorph'/'polymorphed' -> 'polymorph'.

        Args:
            token: spaCy token

        Returns:
            Normalized form (lowercase)
        """
        lemma = token.lemma_.lower()
        if self._known_lemmas and lemma in self._known_lemmas:
            return lemma
        return self._ensure_stemmer().stem(token.lower_)

    @staticmethod
    def _clean_text(text: str) -> str:
        """Lowercase and strip markdown escapes before tokenizing."""
        return _MARKDOWN_ESCAPE_RE.sub(r"\1", text.lower())

    def lemmatize(self, text: str) -> list[str]:
        """Lemmatize text and return list of normalized forms.

        Uses spaCy lemmatization for known words and Porter stemming for
        domain-specific terms spaCy does not recognize.

        Args:
            text: Text to lemmatize

        Returns:
            List of normalized forms (lowercase)
        """
        nlp = self._ensure_model()
        doc = nlp(self._clean_text(text))
        # Return normalized forms for words (skip punctuation, spaces)
        return [self._normalize_word(token) for token in doc if token.is_alpha]

    def is_known_word(self, word: str) -> bool:
        """True when spaCy lists the word's lemma as an English base form.

        Names such as "Barbazu" or "Kayal" are unknown; "giant", "envy" and
        "human" are known. Used to tell an alternate name from a qualifier.
        """
        nlp = self._ensure_model()
        known = self._known_lemmas or frozenset()
        doc = nlp(self._clean_text(word))
        return any(token.lemma_.lower() in known for token in doc if token.is_alpha)

    def lemmatize_with_spans(self, text: str) -> list[tuple[str, int, int, bool]]:
        """Lemmatize text, keeping each word's character span.

        Returns ``(lemma, start, end, is_stop)`` for every alphabetic token,
        with ``start``/``end`` indexing into ``text``. Unlike ``lemmatize()``
        the markdown escapes are not stripped first (that would shift the
        offsets), so callers pass text with the escapes already removed.
        """
        nlp = self._ensure_model()
        doc = nlp(text.lower())
        return [
            (self._normalize_word(token), token.idx, token.idx + len(token.text), token.is_stop)
            for token in doc
            if token.is_alpha
        ]

    def lemmatize_word(self, word: str) -> str:
        """Lemmatize a single word.

        Args:
            word: Word to lemmatize

        Returns:
            Normalized form (lowercase)
        """
        nlp = self._ensure_model()
        doc = nlp(self._clean_text(word))
        # Return the normalized form of the first token, or the word itself if empty
        for token in doc:
            if token.is_alpha:
                return self._normalize_word(token)
        return word.lower()
