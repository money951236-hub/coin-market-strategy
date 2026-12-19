import unittest

from live_rpc_smoke import redact_endpoint_url, sanitize_report_payload


class RpcReportRedactionTests(unittest.TestCase):
    def test_endpoint_paths_queries_and_userinfo_are_removed(self):
        self.assertEqual(
            redact_endpoint_url("https://user:secret@rpc.example:443/private/path?token=abc#frag"),
            "https://rpc.example:443/[REDACTED]",
        )

    def test_nested_report_endpoint_and_error_urls_are_redacted(self):
        source = {
            "networks": [{
                "endpoints": [{
                    "endpoint": "https://rpc.example/private?apikey=secret",
                    "error": "Request failed at https://rpc.example/private?apikey=secret",
                }]
            }]
        }
        result = sanitize_report_payload(source)
        endpoint = result["networks"][0]["endpoints"][0]
        self.assertEqual(endpoint["endpoint"], "https://rpc.example/[REDACTED]")
        self.assertNotIn("apikey", str(result))
        self.assertNotIn("secret", str(result))
        self.assertNotIn("/private", str(result))


if __name__ == "__main__":
    unittest.main()
