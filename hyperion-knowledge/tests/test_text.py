"""R1-09: question text normalizer (sem_text). Run: python3.13 tests/test_text.py"""
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "scripts"))

import sem_text as T

# (question, expected content tokens)
PHRASINGS = [
    ("What was cash at the end of Q3 FY13 in the working forecast?", ["cash", "q3", "fy13", "working", "forecast"]),
    ('Show me "Sales East" revenue', ["sales east", "revenue"]),
    ("Покажи Выручка за 3 квартал", ["выручка", "3", "квартал"]),
    ("Show ёлка", ["елка"]),
    ("1110: Cash", ["1110", "cash"]),
    ('"1110: Cash"', ["1110: cash"]),
    ("  Cash   and\tRevenue  ", ["cash", "revenue"]),
    ("What is the revenue for Jan?", ["revenue", "jan"]),
    ("How much is 3.5% of sales?", ["3.5", "sales"]),
    ("Show year-to-date cash for FY13", ["year-to-date", "cash", "fy13"]),
    ("Tell me the cash flow, please.", ["cash", "flow"]),
    ("Give me Q1; Q2; Q3!", ["q1", "q2", "q3"]),
    ("What (roughly) is cash?", ["roughly", "cash"]),
    ("Sales compared to plan", ["sales", "plan"]),
    ("Revenue between Jan and Mar", ["revenue", "jan", "mar"]),
    ("Cash during Q2 within East across regions", ["cash", "q2", "east", "regions"]),
    ("Show the start and beginning balance", ["balance"]),
    ("Which entity is the highest revenue?", ["entity", "highest", "revenue"]),
    ("Who is 1100?", ["1100"]),
    ("Whose cash is this?", ["cash"]),
    ("How many people in Sales", ["people", "sales"]),
    ("Is headcount in cld_hr?", ["headcount", "cld_hr"]),
    ("Please, show me the cash.", ["cash"]),
    ("Сколько выручки на Q2?", ["выручки", "q2"]),
    ("Покажите бюджет по регионам", ["бюджет", "регионам"]),
    ("Какой был прогноз для Sales East?", ["прогноз", "sales", "east"]),
    ("Что в этом месяце: кэш?", ["этом", "месяце", "кэш"]),
    ("Где выручка за 2013 год?", ["выручка", "2013", "год"]),
    ("Show “Sales East” revenue", ["sales east", "revenue"]),
    ("Show «Sales East» revenue", ["sales east", "revenue"]),
    ("Cash – East — North − South", ["cash", "east", "north", "south"]),
    ("Show the customer’s cash", ["customer's", "cash"]),
    ("Q3 FY13 working forecast final actual plan", ["q3", "fy13", "working", "forecast", "final", "actual", "plan"]),
    ("Cash for Jan 2013, Feb 2013", ["cash", "jan", "2013", "feb", "2013"]),
    ("Show the opening balance of 1110", ["opening", "balance", "1110"]),
    ('Show "year to date" cash', ["year to date", "cash"]),
    ('Show "end" and "of" in cash', ["end", "of", "cash"]),
    ("What is the cash (in USD)?", ["cash", "usd"]),
    ("Give me Q1-Q4", ["q1-q4"]),
    ("", []),
    ("   ", []),
    ("a an the of in at", []),
    ('Show "  Sales   East  " now', ["  sales   east  ", "now"]),
]

# Phrasings used for idempotence and tokens checks beyond the table.
EXTRA_PHRASINGS = [
    None,
    "",
    '"SALES East" — "A’B"',
    "Show\n\nthe\tcash   – ok",
    "unbalanced \"quote here",
    "3.5. and 3.5% and year-to-date.",
]


class NormalizeTests(unittest.TestCase):
    """normalize(): casefold, quotes, dashes, ё, whitespace, and the quoted-span rule."""

    def test_none_and_empty(self):
        self.assertEqual(T.normalize(None), "")
        self.assertEqual(T.normalize(""), "")

    def test_casefold_outside_quotes(self):
        self.assertEqual(T.normalize("WHAT Is Cash"), "what is cash")

    def test_yo_replaced(self):
        self.assertEqual(T.normalize("Ёлка"), "елка")

    def test_curly_quotes_become_straight(self):
        self.assertEqual(T.normalize("“Sales” «East» „North“"), '"sales" "east" "north"')

    def test_curly_single_quotes(self):
        self.assertEqual(T.normalize("it’s ‘x’"), "it's 'x'")

    def test_dashes_unified(self):
        self.assertEqual(T.normalize("a–b—c−d"), "a-b-c-d")

    def test_whitespace_collapsed_and_stripped(self):
        self.assertEqual(T.normalize("  a \t\n b   c  "), "a b c")

    def test_quoted_inner_whitespace_kept(self):
        self.assertEqual(T.normalize('x  "A   B"  y'), 'x "a   b" y')

    def test_quoted_inner_dash_and_quote_kept(self):
        self.assertEqual(T.normalize('"A—B"'), '"a—b"')

    def test_idempotent_on_table(self):
        for question, _ in PHRASINGS:
            once = T.normalize(question)
            self.assertEqual(T.normalize(once), once, question)

    def test_idempotent_on_extras(self):
        for question in EXTRA_PHRASINGS:
            once = T.normalize(question)
            self.assertEqual(T.normalize(once), once, question)


class TokensTests(unittest.TestCase):
    """tokens(): quoted spans as one token, punctuation stripped, nothing dropped."""

    def test_empty_and_none(self):
        self.assertEqual(T.tokens(""), [])
        self.assertEqual(T.tokens(None), [])

    def test_stopwords_kept_by_tokens(self):
        self.assertEqual(T.tokens("What was the cash"), ["what", "was", "the", "cash"])

    def test_code_label_split_without_quotes(self):
        self.assertEqual(T.tokens("1110: Cash"), ["1110", "cash"])

    def test_code_label_one_token_with_quotes(self):
        self.assertEqual(T.tokens('"1110: Cash"'), ["1110: cash"])

    def test_percent_stripped_decimal_kept(self):
        self.assertEqual(T.tokens("3.5%"), ["3.5"])

    def test_year_to_date_one_token(self):
        self.assertEqual(T.tokens("year-to-date"), ["year-to-date"])

    def test_ampersand_kept(self):
        self.assertEqual(T.tokens("R&D"), ["r&d"])

    def test_lone_dash_dropped(self):
        self.assertEqual(T.tokens("cash - east"), ["cash", "east"])

    def test_empty_quotes_dropped(self):
        self.assertEqual(T.tokens('cash "" east'), ["cash", "east"])

    def test_quoted_stopword_is_token(self):
        self.assertEqual(T.tokens('"end"'), ["end"])

    def test_fy_and_quarter_plain(self):
        self.assertEqual(T.tokens("fy13 q3 1110"), ["fy13", "q3", "1110"])


class ContentTokensTests(unittest.TestCase):
    """content_tokens(): table-driven phrasings, plus the quoted-token exception."""

    def test_phrasings(self):
        for question, expected in PHRASINGS:
            with self.subTest(question=question):
                self.assertEqual(T.content_tokens(question), expected)

    def test_quoted_stopword_never_dropped(self):
        self.assertEqual(T.content_tokens('show "of" and "the" cash'), ["of", "the", "cash"])

    def test_empty_and_none(self):
        self.assertEqual(T.content_tokens(None), [])
        self.assertEqual(T.content_tokens(""), [])


class StopwordsTests(unittest.TestCase):
    """STOPWORDS: lower-case frozenset of filler words, no member-like words."""

    def test_is_frozenset_of_lowercase_strings(self):
        self.assertIsInstance(T.STOPWORDS, frozenset)
        for word in T.STOPWORDS:
            self.assertIsInstance(word, str)
            self.assertEqual(word, word.casefold(), word)

    def test_no_member_like_words(self):
        members = ["cash", "revenue", "forecast", "plan", "actual", "working", "final",
                   "q1", "q2", "q3", "q4", "jan", "february", "dec", "fy13", "2013", "1110"]
        for word in members:
            self.assertNotIn(word, T.STOPWORDS, word)

    def test_has_expected_filler(self):
        for word in ["the", "what", "end", "of", "show", "покажи", "за", "мне", "есть"]:
            self.assertIn(word, T.STOPWORDS, word)


if __name__ == "__main__":
    unittest.main()
