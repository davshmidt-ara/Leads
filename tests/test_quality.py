"""Data-quality rules: email checks, website identity, category suggestions, chain handling."""
import os
import sqlite3
import tempfile
import unittest

from leadgen import config, db, scoring
from leadgen.sources import overture


class EmailTests(unittest.TestCase):
    def test_check_email(self):
        self.assertEqual(db.check_email(" Hello@Zest.com. "), ("hello@zest.com", None))
        self.assertEqual(db.check_email("mailto:a@b.co?subject=x"), ("a@b.co", None))
        self.assertEqual(db.check_email("x@gmial.com")[1], "domain looks mistyped")
        self.assertEqual(db.check_email("x@shop.com.com")[1], "domain looks mistyped")
        self.assertEqual(db.check_email("x@example.com")[1], "placeholder address")
        self.assertEqual(db.check_email("not-an-email")[1], "not a valid address")

    def test_bad_email_is_dropped_with_a_note(self):
        s = db.Store(os.path.join(tempfile.mkdtemp(), "l.db"))
        s.add("t", {"company": "Kiwi Co", "email": "sales@kiwi.com.com"})
        lead = s.get(1)
        self.assertFalse(lead["email"])
        self.assertIn("email removed (domain looks mistyped)", lead["notes"])
        s.close()

    def test_best_email_prefers_own_domain(self):
        self.assertEqual(overture.best_email(["investors@jamba.com", "info@gmail.com", "hi@zest.com"],
                                             "https://zest.com/"), "hi@zest.com")
        self.assertIsNone(overture.best_email(["press@x.com", "noreply@x.com"], "x.com"))


class SiteIdentityTests(unittest.TestCase):
    def test_directory_pages_are_not_identities(self):
        self.assertEqual(db.site_identity("Rodericks Dental", "https://rodericksdental.co.uk/branch/7"),
                         "rodericksdental.co.uk")
        self.assertEqual(db.site_identity("Smile Clinic", "https://acme.com/"), "acme.com")
        self.assertIsNone(db.site_identity("151 Dental", "https://www.nhs.uk/services/dentist/x?id=9"))
        self.assertIsNone(db.site_identity("Smile Clinic", "https://acme.com/listing/smile"))

    def test_shared_directory_url_does_not_merge_leads(self):
        s = db.Store(os.path.join(tempfile.mkdtemp(), "l.db"))
        url = "https://www.nhs.uk/services/dentist/profile?id="
        self.assertTrue(s.add("t", {"company": "Alpha Dental", "website": url + "1"}))
        self.assertTrue(s.add("t", {"company": "Beta Dental", "website": url + "2"}))
        self.assertEqual(s.stats()["total"], 2)
        s.close()


class CategoryTests(unittest.TestCase):
    CATS = ["cocktail_bar", "barber", "smoothie_juice_bar", "juice_bar", "bakery", "dentist", "cafe"]

    def test_suggest_is_word_based(self):
        got = overture.suggest(["bar", "juice"], self.CATS)
        self.assertIn("cocktail_bar", got)
        self.assertIn("smoothie_juice_bar", got)
        self.assertNotIn("barber", got)
        self.assertEqual(overture.suggest(["bakeries"], self.CATS), [])  # plural keyword, no stem magic needed

    def test_unknown_pattern_gets_did_you_mean(self):
        rows = [{"cats": ["dentist"]}, {"cats": ["cafe"]}]
        out = overture.check_patterns(rows, ["dentists", "cafe", "caf*"])
        self.assertEqual(list(out), ["dentists"])
        self.assertIn("dentist", out["dentists"])


class ChainScoringTests(unittest.TestCase):
    def test_own_domain_email_and_chain_penalty(self):
        cfg = config.load("fruits")
        base = {"company": "Zest Juice", "website": "https://zest.com", "phone": "1",
                "location": "Austin", "signal": "Overture Maps: juice bar"}
        own = scoring.score({**base, "email": "hi@zest.com"}, cfg)
        other = scoring.score({**base, "email": "zest@gmail.com"}, cfg)
        chain = scoring.score({**base, "email": "hi@zest.com", "notes": "chain: 12 locations in area"}, cfg)
        self.assertEqual(own - other, cfg["scoring"]["own_domain_email"])
        self.assertEqual(own - chain, cfg["scoring"]["chain_penalty"])
        group = scoring.score({**base, "email": "hi@zest.com", "notes": "multi-site: 5 locations in area"}, cfg)
        self.assertEqual(group - own, cfg["scoring"]["multi_site_bonus"])


class MigrationTests(unittest.TestCase):
    def test_old_database_gains_memo_column(self):
        path = os.path.join(tempfile.mkdtemp(), "old.db")
        db.Store(path).close()
        conn = sqlite3.connect(path)
        conn.execute("ALTER TABLE leads DROP COLUMN memo")      # what a v0.3 database looks like
        conn.commit()
        conn.close()
        s = db.Store(path)
        s.update(s.conn.execute("INSERT INTO leads (source, company, created_at, updated_at) "
                                "VALUES ('t', 'Old Co', 0, 0)").lastrowid, memo="kept")
        self.assertEqual(s.get(1)["memo"], "kept")
        s.close()
        conn = sqlite3.connect(path)
        cols = [r[1] for r in conn.execute("PRAGMA table_info(leads)")]
        conn.close()
        self.assertIn("memo", cols)


if __name__ == "__main__":
    unittest.main()
