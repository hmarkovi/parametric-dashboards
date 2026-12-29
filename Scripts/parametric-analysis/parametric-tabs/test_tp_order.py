import unittest

import build_parametric_tabs as builder


class TpPresentationOrderTests(unittest.TestCase):
    def order(self, names):
        return sorted(names, key=lambda p: (builder.CROSS_PRODUCT_ORDER.get(builder.tp_tag(p), 0), builder.tp_release_key(p)))

    def test_nvlax_follows_release_letters_regardless_of_tag_or_size(self):
        names = [
            "NVLAX62A0H25H00S644", "NVLAX62A0H25D10S640", "NVLAX62A0H25C00S638", "NVLAX62A0H25E00S641",
            "NVLAX62A0H25G00S643", "NVLAX62A0H25D00S639", "NVLAX62A0H25M10S649", "NVLAX62A0H25H10S645",
            "NVLAX62A0H25M00S648", "NVLAX62A0H25J00S646", "NVLAX62A0H25F00S643", "NVLAX62A0H25K00S647",
            "NVLAX62A0H25M20S651", "NVLAX62A0H25N00S651", "NVLAX62A0H25N10S651", "NVLAX62A0H25P00S651",
            "NVLAX62A0H25N01S649", "NVLAX62A0H25P01S651",
        ]
        got = [n[len("NVLAX62A0H25"):len("NVLAX62A0H25") + 3] for n in self.order(names)]
        self.assertEqual(got, ["C00", "D00", "D10", "E00", "F00", "G00", "H00", "H10", "J00", "K00",
                               "M00", "M10", "M20", "N00", "N01", "N10", "P00", "P01"])

    def test_sub_variants_follow_their_base_step_and_cross_products_come_last(self):
        got = self.order(["NVLS763C0H03U20S643", "NVLAX62A0H25J0DCX48", "NVLAX62A0H25K00S647", "NVLAX62A0H25J00S646",
                          "NVLHM66B0H31M00S647", "NVLAX62A0H25H00S644"])
        self.assertEqual(got, ["NVLAX62A0H25H00S644", "NVLAX62A0H25J00S646", "NVLAX62A0H25J0DCX48", "NVLAX62A0H25K00S647",
                               "NVLHM66B0H31M00S647", "NVLS763C0H03U20S643"])


if __name__ == "__main__":
    unittest.main()
