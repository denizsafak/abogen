"""Tests for domain/chapter_classification.py."""

from abogen.domain.chapter_classification import (
    supplement_score,
    should_preselect_chapter,
    ensure_at_least_one_chapter_enabled,
)


class TestSupplementScore:
    def test_title_page_high_score(self):
        score = supplement_score("Title Page", "", 0)
        assert score > 3.0

    def test_chapter_title_negative_score(self):
        score = supplement_score("Chapter 1", "", 0)
        assert score < 0

    def test_copyright_high_score(self):
        score = supplement_score("Copyright", "All rights reserved.", 0)
        assert score > 2.0

    def test_short_text_adds_score(self):
        score = supplement_score("Some Title", "Short text.", 0)
        assert score > 0.5

    def test_long_text_low_score_contribution(self):
        score = supplement_score("Some Title", "word " * 200, 0)
        assert score < 0.5

    def test_index_zero_bonus(self):
        score_title = supplement_score("Dedication", "For my family.", 0)
        score_other = supplement_score("Dedication", "For my family.", 3)
        assert score_title > score_other

    def test_empty_title_and_text(self):
        score = supplement_score("", "", 5)
        assert score == 0.9  # short text bonus only (len("") ≤ 150)

    def test_newsletter_keyword_high_score(self):
        score = supplement_score("Subscribe", "Join our newsletter today", 0)
        assert score > 3.0

    def test_acknowledgments_pattern(self):
        score = supplement_score("Acknowledgements", "", 0)
        assert score > 2.0

    def test_glossary_in_title(self):
        score = supplement_score("Glossary", "", 0)
        assert score > 2.0


class TestShouldPreselectChapter:
    def test_single_chapter_always_preselected(self):
        assert should_preselect_chapter("Anything", "", 0, 1) is True

    def test_chapter_preselected_when_low_score(self):
        assert should_preselect_chapter("Chapter 1", "The story begins.", 0, 10) is True

    def test_title_page_not_preselected(self):
        assert should_preselect_chapter("Title Page", "", 0, 10) is False

    def test_copyright_not_preselected(self):
        assert should_preselect_chapter("Copyright", "All rights reserved.", 0, 10) is False

    def test_toc_not_preselected(self):
        assert should_preselect_chapter("Table of Contents", "", 0, 10) is False


class TestEnsureAtLeastOneChapterEnabled:
    def test_empty_list(self):
        chapters = []
        ensure_at_least_one_chapter_enabled(chapters)
        assert chapters == []

    def test_already_has_enabled(self):
        chapters = [
            {"title": "Ch1", "enabled": False},
            {"title": "Ch2", "enabled": True},
        ]
        ensure_at_least_one_chapter_enabled(chapters)
        assert chapters[1]["enabled"] is True
        assert chapters[0]["enabled"] is False

    def test_none_enabled_picks_longest(self):
        chapters = [
            {"title": "Ch1", "enabled": False, "characters": 100},
            {"title": "Ch2", "enabled": False, "characters": 500},
            {"title": "Ch3", "enabled": False, "characters": 200},
        ]
        ensure_at_least_one_chapter_enabled(chapters)
        assert chapters[1]["enabled"] is True

    def test_single_chapter_gets_enabled(self):
        chapters = [{"title": "Only", "enabled": False}]
        ensure_at_least_one_chapter_enabled(chapters)
        assert chapters[0]["enabled"] is True


class TestLongChapterKeywords:
    """Regression tests for #147: a passing keyword mention in a long chapter."""

    LONG_BODY = "The engineers argued about the schedule all afternoon. " * 200

    def _with(self, sentence: str) -> str:
        mid = len(self.LONG_BODY) // 2
        return self.LONG_BODY[:mid] + sentence + self.LONG_BODY[mid:]

    def test_mentions_keep_numbered_chapter_selected(self):
        text = self._with(
            " The newsletter's publisher needed permission to quote her. "
        )
        assert should_preselect_chapter("Chapter 4: Success", text, 8, 20) is True

    def test_newsletter_mention_keeps_untitled_chapter_selected(self):
        text = self._with(" She had read about it in the company newsletter. ")
        assert should_preselect_chapter("Cogs in the Great Machine", text, 12, 20) is True

    def test_several_mentions_keep_long_chapter_selected(self):
        text = self._with(
            " The publisher refused permission to reprint the newsletter,"
            " printed in Ohio with an index. "
        )
        assert should_preselect_chapter("Cogs in the Great Machine", text, 12, 20) is True

    def test_short_newsletter_page_still_unselected(self):
        text = "Sign up for my newsletter to hear about new releases first."
        assert should_preselect_chapter("Stay in Touch", text, 30, 31) is False

    def test_short_copyright_page_still_unselected(self):
        text = "Copyright 2024. All rights reserved. ISBN 978-0-00-000000-0. Printed in the USA."
        assert should_preselect_chapter("Legal", text, 1, 20) is False

    def test_issue_title_without_chapter_prefix_stays_selected(self):
        # The web UI prints "Chapter N ·" itself; the EPUB title is "4 . Success".
        text = self._with(
            " She acknowledged that the publisher had given permission"
            " to print the index. "
        )
        assert should_preselect_chapter("4 . Success", text, 5, 20) is True

    def test_long_supplement_title_still_unselected(self):
        assert should_preselect_chapter("Glossary", self.LONG_BODY, 30, 31) is False
        assert should_preselect_chapter("Bibliography", self.LONG_BODY, 30, 31) is False

    def test_untitled_copyright_page_near_threshold_still_unselected(self):
        text = (
            "Copyright 2024 by the author. All rights reserved. "
            "ISBN 978-0-00-000000-0. Printed in the United States of America. "
        )
        text = (text * 12)[:1400]
        assert should_preselect_chapter("", text, 1, 20) is False


class TestKeywordFadeBoundaries:
    @staticmethod
    def _text(length: int) -> str:
        prefix = "newsletter "
        return prefix + "a" * (length - len(prefix))

    def test_full_weight_up_to_1500_chars(self):
        assert supplement_score("Some Title", self._text(1500), 5) == 3.2

    def test_half_weight_at_3000_chars(self):
        assert abs(supplement_score("Some Title", self._text(3000), 5) - 1.6) < 1e-9

    def test_empty_text_does_not_divide_by_zero(self):
        assert supplement_score("Some Title", "", 5) == 0.9
