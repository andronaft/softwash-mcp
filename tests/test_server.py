"""Control values from the SoftWash Pro app's own tests (softwash-calc-app test/chem_test.dart, ratio_test.dart,
day_plan_test.dart, wave20_2026_11_21_test.dart and the hand checks of docs/SOURCES.md), through the MCP client the way
ChatGPT or Claude would call the tools.  Run: python -m unittest discover tests"""
import asyncio
import math
import unittest

from softwash_mcp import core as c


def call(tool, args):
    from mcp import Client

    from softwash_mcp import server

    async def run():
        async with Client(server.server) as client:
            return await client.call_tool(tool, args)

    r = asyncio.run(run())
    return (not r.is_error, r.structured_content if not r.is_error else r.content[0].text)


class Core(unittest.TestCase):
    def test_dilution(self):
        # chem_test: 100 gal at 1 % from 12.5 % takes 8 gal; ARMA 1:1 of 6 % bleach is 3 %, CertainTeed 1:3 is 1.5 %.
        self.assertAlmostEqual(c.sh_gallons(100, 1, 12.5), 8, places=9)
        self.assertAlmostEqual(c.strength(1, 6, 2), 3, places=9)
        self.assertAlmostEqual(c.strength(1, 6, 4), 1.5, places=9)

    def test_top_up(self):
        # chem_test 'topping up a leftover tank'.
        t = c.top_up(20, 1, 50, 1, 12.5)
        self.assertAlmostEqual(t.sh_gal, 2.4, places=9)
        self.assertAlmostEqual(t.water_gal, 27.6, places=9)
        s = c.top_up(30, 3, 50, 1, 12.5)
        self.assertTrue(s.already_stronger)
        self.assertAlmostEqual(s.result_pct, 1.8, places=9)
        w = c.top_up(45, 0.5, 50, 3, 12.5)
        self.assertTrue(w.too_weak)
        self.assertEqual(w.sh_gal, 5)

    def test_ratio_text(self):
        # ratio_test 'reading a ratio'.
        self.assertEqual(c.parse_ratio("13:1 downstream").water_parts, 13)
        self.assertEqual(c.parse_ratio("1:13 DS").water_parts, 13)
        self.assertEqual(c.parse_ratio("50/50 roof").water_parts, 1)
        self.assertEqual(c.parse_ratio("2,5:1").water_parts, 2.5)
        self.assertTrue(c.parse_ratio("1:10 x-jet").downstream)
        self.assertFalse(c.parse_ratio("4:1 house mix").downstream)
        b = c.parse_ratio("4:1 + 16 oz per tank")
        self.assertEqual((b.surf_oz, b.surf_per_tank), (16, True))
        self.assertAlmostEqual(c.parse_ratio("4:1 + 15.6 ml/l").surf_oz, 2, delta=0.01)
        self.assertEqual(c.parse_ratio("2 oz/gal surf, 4:1").water_parts, 4)
        self.assertEqual(c.parse_ratio("3% roof").pct, 3)
        self.assertTrue(c.parse_ratio("mix it strong").is_empty)

    def test_decay(self):
        # docs/SOURCES.md hand check: 12.5 % for 42 days at 35 °C = 6.7 %, at 25 °C = 10.1 %.
        self.assertAlmostEqual(c.strength_after(12.5, 42, 35), 12.5 / (1 + 42 / 48), places=9)
        self.assertEqual(c.round_estimate(c.strength_after(12.5, 42, 35)), 6.7)
        self.assertEqual(c.round_estimate(c.strength_after(12.5, 42, 25)), 10.1)
        self.assertAlmostEqual(c.half_life_days(12.5, 25), 180, places=6)

    def test_day_plan(self):
        # day_plan_test: roof 40 gal at 3 %, driveway 20 and house 50 at 1 %, from 12.5 %.
        p = c.day_plan([("Roof", 40, 3), ("Driveway", 20, 1), ("House", 50, 1)], 12.5)
        self.assertEqual([s.label for s in p.steps], ["Driveway", "House", "Roof"])
        s = 40 * 2 / 11.5
        self.assertAlmostEqual(p.steps[-1].add_sh_gal, s, places=9)
        self.assertAlmostEqual(p.first.total_gal, 110 - s, places=9)
        self.assertAlmostEqual(p.total_sh_gal, (70 * 1 + 40 * 3) / 12.5, places=9)
        self.assertTrue(c.day_plan([("Roof", 40, 14)], 12.5).too_strong)


class Tools(unittest.TestCase):
    def test_tank_with_surfactant(self):
        # chem_test: a 50 gal tank at 1 % with 1 oz/gal surfactant: 4 gal SH, 50 oz, water 50 − 4 − 50/128.
        ok, r = call("mix_soft_wash_tank", {"tank_volume": 50, "target_percent": 1})
        self.assertTrue(ok, r)
        self.assertEqual(r["sh_to_add"], 4)
        self.assertEqual(r["surfactant_to_add"], 50)
        self.assertAlmostEqual(r["water_to_add"], 50 - 4 - 50 / 128, delta=0.005)
        self.assertEqual(r["ratio"], "11.50 : 1 (water : SH)")
        self.assertIn("utm_source=mcp", r["more"]["google_play"])
        self.assertIsNone(r["more"]["web_calculator"])

    def test_roof_from_10_percent(self):
        # wave20: 100 gal at 3 % from 10 % SH = 30 gal SH and 70 gal water; roof warning shown.
        ok, r = call("mix_soft_wash_tank", {"tank_volume": 100, "surface": "roof", "sh_percent": 10,
                                            "surfactant_per_volume": 0})
        self.assertTrue(ok, r)
        self.assertEqual(r["target_percent"], 3)
        self.assertEqual((r["sh_to_add"], r["water_to_add"]), (30, 70))
        self.assertTrue(any("ARMA" in w for w in r["warnings"]))

    def test_too_strong_and_metric(self):
        # chem_test: 15 % from 12.5 % is flagged, never more SH than the tank.
        ok, r = call("mix_soft_wash_tank", {"tank_volume": 10, "target_percent": 15, "surfactant_per_volume": 0})
        self.assertTrue(ok, r)
        self.assertTrue(r["too_strong"])
        self.assertEqual((r["sh_to_add"], r["water_to_add"]), (10, 0))
        # 200 L at 1 % from 12.5 % = 16 L SH; 7.8125 mL/L is 1 oz/gal → 1 562.5 mL.
        ok, r = call("mix_soft_wash_tank", {"tank_volume": 200, "target_percent": 1, "units": "metric",
                                            "surfactant_per_volume": 7.8125})
        self.assertTrue(ok, r)
        self.assertEqual(r["sh_to_add"], 16)
        self.assertAlmostEqual(r["surfactant_to_add"], 1562, delta=1)
        self.assertEqual(r["units"]["volume"], "L")

    def test_top_up_tool(self):
        ok, r = call("mix_soft_wash_tank", {"tank_volume": 50, "target_percent": 1, "leftover_volume": 20,
                                            "leftover_percent": 1, "surfactant_per_volume": 1})
        self.assertTrue(ok, r)
        self.assertEqual(r["sh_to_add"], 2.4)
        self.assertEqual(r["surfactant_to_add"], 30)  # surfactant for the new part only
        self.assertAlmostEqual(r["water_to_add"], 27.6 - 30 / 128, delta=0.005)

    def test_downstream(self):
        # chem_test: straight 12.5 % at 1:10 is 1.136 %; 1 % through 1:10 needs an 11 % bucket.
        # wave20: a 5 gal bucket of 11 % is 4.4 gal of 12.5 % and 0.6 gal water.
        ok, r = call("convert_downstream_ratio", {"injector_water_parts": 10, "target_percent": 1})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["surface_percent_straight_sh"], 1.136, delta=0.001)
        self.assertEqual(r["bucket_percent_needed"], 11)
        self.assertEqual((r["bucket_sh"], r["bucket_water"]), (4.4, 0.6))
        self.assertEqual(r["leanest_draw_for_target"], "1:11.5")
        self.assertFalse(r["too_lean"])

    def test_bucket_test_and_ratio_text(self):
        # chem_test: 4 gpm for 1 minute pulling 0.4 gal is 1:10. ratio_test: 12.5 % at 13:1 is 0.89 %; the same mix
        # through a 1:10 injector is a tenth of that... ÷ 11.
        ok, r = call("convert_downstream_ratio", {"bucket_test_water": 4, "bucket_test_chemical": 0.4,
                                                  "ratio_text": "13:1 downstream", "target_percent": 3})
        self.assertTrue(ok, r)
        self.assertTrue(r["measured_from_bucket_test"])
        self.assertAlmostEqual(r["injector_water_parts"], 10, places=6)
        t = r["ratio_text"]
        self.assertAlmostEqual(t["percent_on_wall_if_sprayed_as_is"], 12.5 / 14, delta=0.001)
        self.assertAlmostEqual(t["percent_on_wall_if_bucket_then_your_injector"], 12.5 / 14 / 11, delta=0.001)
        self.assertTrue(t["downstream_mentioned"])
        self.assertTrue(r["too_lean"])  # 3 % through 1:10 needs a 33 % bucket

    def test_storage_estimate(self):
        ok, r = call("estimate_sh_strength_in_storage", {"days": 42, "storage_temperature": 95,
                                                         "temperature_unit": "F"})
        self.assertTrue(ok, r)
        self.assertEqual(r["estimate_percent"], 6.7)
        self.assertEqual(r["half_life_days"], 48)
        self.assertLess(r["low_percent"], r["estimate_percent"])
        self.assertGreater(r["high_percent"], r["estimate_percent"])
        self.assertAlmostEqual(r["days_until_below"], 48, delta=0.1)  # half the label = one half-life

    def test_job_plan(self):
        # day_plan_test in areas: 2000 ft² roof (50 ft²/gal → 40 gal at 3 %), 2000 ft² driveway (100 → 20 gal),
        # 2500 ft² house (50 → 50 gal).
        ok, r = call("plan_soft_wash_job", {"surfaces": [
            {"surface": "roof", "area": 2000, "label": "Roof"},
            {"surface": "concrete", "area": 2000, "label": "Driveway"},
            {"surface": "house", "area": 2500, "label": "House"}], "surfactant_per_volume": 0})
        self.assertTrue(ok, r)
        self.assertEqual([s["mix"] for s in r["surfaces"]], [40, 20, 50])
        self.assertEqual(r["total_mix"], 110)
        self.assertAlmostEqual(r["total_sh"], (70 + 120) / 12.5, delta=0.01)
        self.assertEqual([s["label"] for s in r["one_tank_steps"]], ["Driveway", "House", "Roof"])
        self.assertAlmostEqual(r["one_tank_first_mix"]["volume"], 110 - 80 / 11.5, delta=0.01)
        self.assertAlmostEqual(r["one_tank_steps"][-1]["add_sh_before"], 80 / 11.5, delta=0.01)

    def test_roof_pitch(self):
        # chem_test: pitch factor 6/12 = 1.118; a 40 × 30 footprint.
        ok, r = call("plan_soft_wash_job", {"surfaces": [{"surface": "roof", "area": 1200, "roof_pitch": 6}]})
        self.assertTrue(ok, r)
        self.assertAlmostEqual(r["surfaces"][0]["area"], 1200 * math.sqrt(1.25), delta=0.1)

    def test_limits(self):
        for args in ({"tank_volume": float("inf"), "target_percent": 1},
                     {"tank_volume": float("nan"), "target_percent": 1},
                     {"tank_volume": 1e12, "target_percent": 1},
                     {"tank_volume": 0, "target_percent": 1},
                     {"tank_volume": 50, "target_percent": 99}):
            ok, _ = call("mix_soft_wash_tank", args)
            self.assertFalse(ok, args)
        ok, msg = call("mix_soft_wash_tank", {"tank_volume": 50})
        self.assertFalse(ok)
        self.assertIn("target_percent", msg)  # the reason reaches the model, not just "Error executing tool"
        ok, msg = call("mix_soft_wash_tank", {"tank_volume": 50, "target_percent": 1, "leftover_volume": 60,
                                              "leftover_percent": 1})
        self.assertFalse(ok)
        self.assertIn("leftover", msg)
        self.assertFalse(call("plan_soft_wash_job", {"surfaces": []})[0])
        self.assertFalse(call("plan_soft_wash_job", {"surfaces": [{"surface": "roof", "area": 100}] * 21})[0])
        self.assertFalse(call("convert_downstream_ratio", {"ratio_text": "1:10 " * 30})[0])
        self.assertFalse(call("estimate_sh_strength_in_storage", {"days": 1e9})[0])
        ok, msg = call("convert_downstream_ratio", {"bucket_test_water": 4})
        self.assertFalse(ok)
        self.assertIn("bucket_test_chemical", msg)


if __name__ == "__main__":
    unittest.main()
