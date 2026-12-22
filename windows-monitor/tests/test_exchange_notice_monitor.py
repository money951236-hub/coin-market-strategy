import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from exchange_notice_monitor import (
    Exchange, parse_cmc_exchange_rankings, select_target_exchanges,
    parse_notice_page, discover_official_site, discover_notice_pages,
)


class ExchangeNoticeMonitorTests(unittest.TestCase):
    def test_rankings_preserve_order_and_profile_links(self):
        page = """
        <a href="/exchanges/binance/">Binance</a>
        <a href="/exchanges/coinbase-exchange/">Coinbase Exchange</a>
        <a href="/exchanges/bitget/">Bitget</a>
        """
        rows = parse_cmc_exchange_rankings(page)
        self.assertEqual([row.name for row in rows], ["Binance", "Coinbase Exchange", "Bitget"])
        self.assertEqual(rows[0].profile_url, "https://coinmarketcap.com/exchanges/binance/")
        self.assertEqual([row.rank for row in rows], [1, 2, 3])

    def test_exclusions_are_skipped_before_taking_thirty(self):
        ranked = [
            Exchange("Binance", "https://coinmarketcap.com/exchanges/binance/", 1),
            Exchange("Coinbase Exchange", "https://coinmarketcap.com/exchanges/coinbase-exchange/", 2),
            Exchange("Bitget", "https://coinmarketcap.com/exchanges/bitget/", 3),
            Exchange("Upbit", "https://coinmarketcap.com/exchanges/upbit/", 4),
            Exchange("Gate", "https://coinmarketcap.com/exchanges/gate/", 5),
        ]
        selected = select_target_exchanges(ranked, 2)
        self.assertEqual([row.name for row in selected], ["Bitget", "Gate"])

    def test_huobi_and_exchange_exclusions_include_aliases(self):
        ranked = [
            Exchange("Huobi Global", "https://coinmarketcap.com/exchanges/huobi/", 1),
            Exchange("HTX", "https://coinmarketcap.com/exchanges/htx/", 2),
            Exchange("MEXC Global", "https://coinmarketcap.com/exchanges/mexc/", 3),
            Exchange("Binance TR", "https://coinmarketcap.com/exchanges/binance-tr/", 4),
            Exchange("Coinbase International Exchange", "https://coinmarketcap.com/exchanges/coinbase-international-exchange/", 5),
            Exchange("Bitget", "https://coinmarketcap.com/exchanges/bitget/", 6),
        ]
        self.assertEqual([x.name for x in select_target_exchanges(ranked, 1)], ["Bitget"])


    def test_official_site_discovery_accepts_bare_domain_and_rejects_social(self):
        class Response:
            status_code = 200
            text = """
            <a href="https://www.example-exchange.com/">www.example-exchange.com</a>
            <a href="https://x.com/example">x.com</a>
            """
            def raise_for_status(self):
                pass

        class Client:
            def get(self, url):
                return Response()

        self.assertEqual(
            discover_official_site(Client(), "https://coinmarketcap.com/exchanges/example/"),
            "https://www.example-exchange.com/",
        )


    def test_notice_discovery_accepts_official_support_center_link(self):
        class Response:
            text = '<a href="https://help.example.com/">Support Center</a>'
            def raise_for_status(self):
                pass

        class Client:
            def get(self, url):
                return Response()

        self.assertEqual(
            discover_notice_pages(Client(), "https://www.example.com/"),
            ["https://help.example.com/"],
        )

    def test_notice_page_only_accepts_same_domain_notice_links(self):
        html = """
        <a href="/support/announcements/123">New listing announcement</a>
        <a href="https://other.example/announcements/456">External copy</a>
        <a href="/markets/btc-usdt">BTC market</a>
        """
        notices = parse_notice_page("Example", "https://example.com/support/announcements", html)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].title, "New listing announcement")
        self.assertEqual(notices[0].url, "https://example.com/support/announcements/123")


if __name__ == "__main__":
    unittest.main()
