import unittest
import tempfile
import sys
import os

# tuned-ppd needs Python 3.9 or newer
PPD_SUPPORTED = sys.version_info >= (3, 9)
if PPD_SUPPORTED:
    from tuned.exceptions import TunedException
    from tuned.ppd.config import PPDConfig

BASE_CONFIG = """
[main]
default=balanced
battery_detection=true
%s

[profiles]
power-saver=powersave
balanced=balanced
performance=throughput-performance

%s

[battery]
balanced=balanced-battery
"""

LAPTOP_SECTION = """
[laptop]
performance=desktop-performance
"""


class FakeTunedInterface:
    def profiles(self):
        return ["powersave", "balanced", "balanced-battery",
                "throughput-performance", "desktop-performance"]


@unittest.skipUnless(PPD_SUPPORTED, "tuned-ppd needs Python 3.9 or newer")
class PPDConfigTestCase(unittest.TestCase):
    def setUp(self):
        self._dir = tempfile.TemporaryDirectory()

    def tearDown(self):
        self._dir.cleanup()

    def _load(self, main_extra, laptop_section, chassis_type):
        path = os.path.join(self._dir.name, "ppd.conf")
        with open(path, "w") as f:
            f.write(BASE_CONFIG % (main_extra, laptop_section))
        return PPDConfig(path, FakeTunedInterface(), lambda: chassis_type)

    def test_laptop_uses_laptop_section(self):
        cfg = self._load("chassis_detection=true", LAPTOP_SECTION, "Notebook")
        self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "desktop-performance")
        self.assertEqual(cfg.ppd_to_tuned.get("performance", True), "desktop-performance")
        self.assertEqual(cfg.tuned_to_ppd.get("desktop-performance", False), "performance")
        self.assertEqual(cfg.ppd_to_tuned.get("balanced", True), "balanced-battery")

    def test_desktop_ignores_laptop_section(self):
        for chassis_type in ["Desktop", "Rack Mount Chassis", "Other", ""]:
            cfg = self._load("chassis_detection=true", LAPTOP_SECTION, chassis_type)
            self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "throughput-performance")
            self.assertEqual(cfg.tuned_to_ppd.get("throughput-performance", False), "performance")

    def test_laptop_drops_reverse_mapping_of_replaced_profile(self):
        cfg = self._load("chassis_detection=true", LAPTOP_SECTION, "Notebook")
        with self.assertRaises(KeyError):
            cfg.tuned_to_ppd.get("throughput-performance", False)

    def test_duplicate_laptop_mapping_on_desktop(self):
        with self.assertRaises(TunedException):
            self._load("chassis_detection=true", "[laptop]\nperformance=balanced\n", "Desktop")

    def test_invalid_chassis_detection(self):
        with self.assertRaises(TunedException):
            self._load("chassis_detection=maybe", LAPTOP_SECTION, "Notebook")

    def test_hand_held_uses_laptop_section(self):
        cfg = self._load("chassis_detection=true", LAPTOP_SECTION, "Hand Held")
        self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "desktop-performance")

    def test_chassis_detection_disabled(self):
        def fail():
            raise AssertionError("chassis queried")
        path = os.path.join(self._dir.name, "ppd.conf")
        with open(path, "w") as f:
            f.write(BASE_CONFIG % ("chassis_detection=false", LAPTOP_SECTION))
        cfg = PPDConfig(path, FakeTunedInterface(), fail)
        self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "throughput-performance")

    def test_no_laptop_section(self):
        cfg = self._load("", "", "Notebook")
        self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "throughput-performance")

    def test_missing_laptop_section(self):
        with self.assertRaises(TunedException):
            self._load("chassis_detection=true", "", "Notebook")

    def test_unknown_ppd_profile_in_laptop_section(self):
        with self.assertRaises(TunedException):
            self._load("", "[laptop]\nturbo=desktop-performance\n", "Desktop")

    def test_unknown_tuned_profile_in_laptop_section(self):
        with self.assertRaises(TunedException):
            self._load("", "[laptop]\nperformance=no-such-profile\n", "Desktop")
