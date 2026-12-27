from datetime import datetime, timedelta, timezone
from unittest import TestCase, mock
from urllib.parse import parse_qs, urlsplit

from cornflow_client.raw_cornflow_client import RawCornFlow


class TestQueryArgs(TestCase):
    def setUp(self):
        self.client = RawCornFlow(url="http://cornflow.test/", token="test")

    def test_datetime_offset_survives_query_decoding(self):
        for tz in (timezone.utc, timezone(timedelta(hours=5, minutes=30))):
            with self.subTest(tz=tz), mock.patch("requests.Session.send") as send:
                date = datetime(2026, 1, 2, 3, 4, 5, tzinfo=tz)
                self.client.api_for_id("execution", id=1, query_args={"date": date})

                # Inspect the prepared request, after requests has quoted the URL.
                query = urlsplit(send.call_args.args[0].url).query
                self.assertEqual(parse_qs(query)["date"], [str(date)])

    def test_string_with_plus_is_left_as_supplied(self):
        with mock.patch("requests.Session.send") as send:
            self.client.api_for_id("execution", query_args={"search": "one+two"})

        self.assertEqual(urlsplit(send.call_args.args[0].url).query, "search=one+two")
