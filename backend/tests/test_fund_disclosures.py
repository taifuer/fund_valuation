import unittest

from backend.fund_disclosures import assignment, depositary_receipt_weights, disclosure_allocations, disclosure_history


class FundDisclosureTests(unittest.TestCase):
    def test_receipts_require_the_same_fund_date_and_stock_series(self):
        text = ('<title>建信(539002)基金资产配置</title>var chartData = '
                '{"Dates":["2026-06-30","2026-09-30"],"GP":[68.92,59.76],'
                '"IsShowCTPZ":true,"CTPZ":[12.68,16.7]};')
        def parse(page):
            return depositary_receipt_weights(page, '539002', [('2026-09-30', .5976)])
        self.assertAlmostEqual(parse(text)['2026-09-30'], .167)
        self.assertEqual(parse(text.replace('16.7', '0')), {'2026-09-30': 0})
        for before, after in [('539002', '017436'), ('59.76', '59.77'), ('true', 'false'),
                              ('2026-09-30', '2025-09-30'), ('2026-06-30', '2026-09-30'),
                              ('12.68,', ''), ('16.7', 'false'), ('16.7', '-1'), ('16.7', '50'),
                              ('16.7', 'NaN'), ('16.7', 'null'), ('16.7', 'alert(1)')]:
            with self.subTest(after=after):
                self.assertEqual(parse(text.replace(before, after)), {})

    def test_parser_does_not_execute_javascript(self):
        self.assertIsNone(assignment('var value = (() => 42)();', 'value'))
        self.assertEqual(assignment('var value = {"safe":true};', 'value'), {'safe': True})

    def test_older_zero_placeholder_is_not_an_official_return(self):
        text = 'var Data_netWorthTrend = [{"x":0,"y":2,"equityReturn":0},{"x":86400000,"y":1,"equityReturn":0}];var Data_ACWorthTrend = [[0,2],[86400000,2]];'
        rows = disclosure_history(text)
        self.assertIsNone(rows[1]['JZZZL'])
        self.assertEqual(rows[1]['LJJZ'], 2)

    def test_allocation_is_taken_from_the_dated_stock_series(self):
        text = 'var Data_assetAllocation = {"categories":["2026-06-30"],"series":[{"name":"现金占净比","data":[15]},{"name":"股票占净比","data":[80]}]};'
        self.assertEqual(disclosure_allocations(text), [('2026-06-30', 0.8)])
