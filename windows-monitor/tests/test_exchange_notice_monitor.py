import unittest
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from exchange_notice_monitor import (
    OFFICIAL_ANNOUNCEMENT_FEEDS, OFFICIAL_ANNOUNCEMENT_APIS, OFFICIAL_ANNOUNCEMENT_PAGES,
    Exchange, parse_cmc_exchange_rankings, select_target_exchanges, _request_headers,
    parse_notice_page, classify_network_upgrade_notice, discover_official_site, discover_notice_pages,
    discover_notice_feeds, parse_notice_feed, parse_bitget_announcements, parse_bingx_announcements, parse_gate_announcement_message,
)


class ExchangeNoticeMonitorTests(unittest.TestCase):

    def test_known_official_announcement_sources_are_explicit(self):
        self.assertEqual(
            OFFICIAL_ANNOUNCEMENT_FEEDS["kraken"],
            "https://blog.kraken.com/feed/",
        )
        self.assertIn("bitget", OFFICIAL_ANNOUNCEMENT_APIS)
        self.assertIn("/api/v3/public/annoucements", OFFICIAL_ANNOUNCEMENT_APIS["bitget"])
        self.assertIn("bingx", OFFICIAL_ANNOUNCEMENT_APIS)
        self.assertIn("/openApi/content/v1/announcement", OFFICIAL_ANNOUNCEMENT_APIS["bingx"])


    def test_crypto_com_uses_official_announcements_page(self):
        expected = "https://crypto.com/exchange-pro/en-US/announcements/list"
        self.assertEqual(OFFICIAL_ANNOUNCEMENT_PAGES["crypto.com"], expected)
        self.assertEqual(OFFICIAL_ANNOUNCEMENT_PAGES["crypto.com exchange"], expected)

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
            Exchange("OKX", "https://coinmarketcap.com/exchanges/okx/", 5),
            Exchange("Gate", "https://coinmarketcap.com/exchanges/gate/", 6),
        ]
        selected = select_target_exchanges(ranked, 2)
        self.assertEqual([row.name for row in selected], ["Bitget", "Gate"])

    def test_excluded_exchange_families_reject_suffix_variants(self):
        ranked = [
            Exchange("KuCoin Futures", "https://coinmarketcap.com/exchanges/kucoin-futures/", 1),
            Exchange("Bybit EU", "https://coinmarketcap.com/exchanges/bybit-eu/", 2),
            Exchange("MEXC Global", "https://coinmarketcap.com/exchanges/mexc-global/", 3),
            Exchange("Coinone", "https://coinmarketcap.com/exchanges/coinone/", 4),
            Exchange("Independent Exchange", "https://coinmarketcap.com/exchanges/independent-exchange/", 5),
        ]
        self.assertEqual(
            [item.name for item in select_target_exchanges(ranked, 5)],
            ["Independent Exchange"],
        )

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


    def test_official_rss_feed_discovery(self):
        class Response:
            text = '<html><head><link rel="alternate" type="application/rss+xml" href="/announcements.xml"></head></html>'
            def raise_for_status(self):
                pass

        class Client:
            def get(self, url):
                return Response()

        self.assertEqual(
            discover_notice_feeds(Client(), ["https://exchange.example/"]),
            ["https://exchange.example/announcements.xml"],
        )

    def test_rss_and_atom_entries_are_parsed(self):
        rss = """<?xml version="1.0"?>
        <rss version="2.0"><channel><item>
          <title>New asset listing notice</title>
          <link>https://exchange.example/notices/123</link>
          <guid>notice-123</guid><pubDate>Mon, 21 Dec 2026 10:00:00 GMT</pubDate>
        </item></channel></rss>"""
        atom = """<?xml version="1.0"?>
        <feed xmlns="http://www.w3.org/2005/Atom"><entry>
          <title>Wallet maintenance announcement</title>
          <link href="/announcements/456" rel="alternate"/>
          <id>tag:exchange.example,2026:456</id><updated>2026-12-21T10:00:00Z</updated>
        </entry></feed>"""
        rss_items = parse_notice_feed("Example", "https://exchange.example/feed.xml", rss)
        atom_items = parse_notice_feed("Example", "https://exchange.example/atom.xml", atom)
        self.assertEqual(rss_items[0].url, "https://exchange.example/notices/123")
        self.assertEqual(rss_items[0].published_at, "Mon, 21 Dec 2026 10:00:00 GMT")
        self.assertEqual(atom_items[0].url, "https://exchange.example/announcements/456")
        self.assertEqual(atom_items[0].title, "Wallet maintenance announcement")


    def test_json_feed_entries_are_parsed_and_external_urls_rejected(self):
        feed = """{
          "version": "https://jsonfeed.org/version/1.1",
          "items": [
            {"id": "listing-1", "title": "New spot listing announcement",
             "url": "https://exchange.example/announcements/1",
             "date_published": "2026-12-22T10:00:00Z"},
            {"id": "external-1", "title": "External copied notice",
             "url": "https://other.example/notices/2"}
          ]
        }"""
        items = parse_notice_feed("Example", "https://exchange.example/feed.json", feed)
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0].url, "https://exchange.example/announcements/1")
        self.assertEqual(items[0].published_at, "2026-12-22T10:00:00Z")


    def test_bitget_official_announcement_api_response(self):
        response = """{
          "code": "00000",
          "data": [
            {"annId": "98765", "annTitle": "New spot trading pair announcement",
             "annUrl": "https://www.bitget.com/support/articles/12345",
             "createdTime": "1797933600000"},
            {"annId": "bad", "annTitle": "Untrusted copied notice",
             "annUrl": "https://bitget.com.evil.example/notice"}
          ]
        }"""
        notices = parse_bitget_announcements(response)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].exchange, "Bitget")
        self.assertEqual(notices[0].url, "https://www.bitget.com/support/articles/12345")
        self.assertEqual(notices[0].published_at, "2026-12-22T10:00:00+00:00")


    def test_bingx_request_uses_documented_source_header_only_for_bingx(self):
        self.assertEqual(
            _request_headers("https://open-api.bingx.com/openApi/content/v1/announcement"),
            {"X-SOURCE-KEY": "BX-AI-SKILL"},
        )
        self.assertEqual(_request_headers("https://api.bitget.com/api/v3/public/annoucements"), {})

    def test_bingx_api_error_response_is_not_treated_as_empty_feed(self):
        with self.assertRaisesRegex(ValueError, "BingX announcement API error 100410"):
            parse_bingx_announcements('{"code":100410,"msg":"rate limit exceeded","data":{}}')

    def test_bingx_official_announcement_api_response(self):
        response = """{
          "code": 0,
          "msg": "",
          "data": {
            "list": [
              {"title": "BingX announces a new spot listing",
               "releaseTime": "2026-12-22 10:00:00",
               "url": "https://bingx.com/en/support/announcement/detail/12345",
               "type": "SpotListing"},
              {"title": "Untrusted copied notice",
               "releaseTime": "2026-12-22 10:00:00",
               "url": "https://bingx.com.evil.example/announcement/1"}
            ],
            "total": 2,
            "page": 1
          }
        }"""
        notices = parse_bingx_announcements(response)
        self.assertEqual(len(notices), 1)
        self.assertEqual(notices[0].exchange, "BingX")
        self.assertEqual(notices[0].url, "https://bingx.com/en/support/announcement/detail/12345")
        self.assertTrue(notices[0].notice_id)

    def test_gate_websocket_announcement_update(self):
        message = """{
          "event": "update",
          "result": {
            "title": "Gate announces a new spot listing",
            "origin_url": "https://www.gate.com/announcements/article/123456",
            "published_at": 1797933600,
            "type": "listing"
          }
        }"""
        notice = parse_gate_announcement_message(message)
        self.assertIsNotNone(notice)
        self.assertEqual(notice.exchange, "Gate")
        self.assertEqual(notice.url, "https://www.gate.com/announcements/article/123456")
        self.assertEqual(notice.published_at, "2026-12-22T10:00:00+00:00")

    def test_gate_websocket_rejects_untrusted_hosts_and_non_updates(self):
        bad_host = """{"event":"update","result":{"title":"Copied announcement title","origin_url":"https://gate.com.evil.example/a"}}"""
        subscription_ack = """{"event":"subscribe","result":{"status":"success"}}"""
        self.assertIsNone(parse_gate_announcement_message(bad_host))
        self.assertIsNone(parse_gate_announcement_message(subscription_ack))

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

    def test_network_upgrade_notice_filter_requires_concrete_schedule_or_exchange_response(self):
        classify = classify_network_upgrade_notice
        self.assertEqual(classify("Ethereum network upgrade scheduled for block height 25,000,000"), "일정 확정")
        self.assertEqual(classify("Ethereum network upgrade scheduled at block 25000000"), "일정 확정")
        self.assertEqual(classify("Ethereum network upgrade at height: 25,000,000"), "일정 확정")
        self.assertEqual(classify("Mainnet upgrade scheduled for December 24, 2026"), "일정 확정")
        self.assertEqual(classify("Protocol upgrade activation: 2026-12-24 10:00 UTC"), "일정 확정")
        self.assertEqual(classify("하드포크 일정 확정: 2026년 12월 24일"), "일정 확정")
        self.assertEqual(classify("Passed network upgrade proposal at block 25,000,000"), "일정 확정")
        self.assertEqual(classify("Exchange to support the network upgrade; deposits and withdrawals suspended"), "거래소 대응")
        self.assertEqual(classify("입출금 일시 중단: 네트워크 업그레이드 지원"), "거래소 대응")
        self.assertIsNone(classify("Network upgrade proposal opens for community discussion"))
        self.assertIsNone(classify("Network upgrade voting period is open"))
        self.assertIsNone(classify("Network upgrade is being considered"))
        self.assertIsNone(classify("Network upgrade announcement - UTC"))
        self.assertIsNone(classify("Network upgrade scheduled soon"))
        self.assertIsNone(classify("New spot trading pair announcement"))
        self.assertIsNone(classify("Wallet maintenance scheduled for tomorrow"))
        self.assertIsNone(classify("Possible hard fork under consideration"))

if __name__ == "__main__":
    unittest.main()
