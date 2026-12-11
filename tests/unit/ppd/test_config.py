import unittest
import tempfile
import sys
import types
import os

# tuned-ppd needs Python 3.9 or newer
PPD_SUPPORTED = sys.version_info >= (3, 9)
if PPD_SUPPORTED:
    from tuned.exceptions import TunedException
    from tuned.ppd.config import PPDConfig
    import tuned.ppd.config as ppd_config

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

    def test_hostnamed_chassis_names(self):
        for chassis_type in ["laptop", "convertible", "tablet", "handset", "watch"]:
            cfg = self._load("chassis_detection=true", LAPTOP_SECTION, chassis_type)
            self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "desktop-performance")
        for chassis_type in ["desktop", "server", "vm", "embedded"]:
            cfg = self._load("chassis_detection=true", LAPTOP_SECTION, chassis_type)
            self.assertEqual(cfg.ppd_to_tuned.get("performance", False), "throughput-performance")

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


@unittest.skipUnless(PPD_SUPPORTED, "tuned-ppd needs Python 3.9 or newer")
class ChassisTypeTestCase(unittest.TestCase):
    def setUp(self):
        self._hostnamed = ppd_config.get_hostnamed_chassis

    def tearDown(self):
        ppd_config.get_hostnamed_chassis = self._hostnamed

    def test_hostnamed_first(self):
        ppd_config.get_hostnamed_chassis = lambda: "handset"
        self.assertEqual(ppd_config.get_chassis_type(), "handset")

    def _fake_dbus(self, call_blocking):
        class FakeBus:
            def call_blocking(self, *args, **kwargs):
                return call_blocking()
        fake = types.ModuleType("dbus")
        fake.SystemBus = FakeBus
        fake.PROPERTIES_IFACE = "org.freedesktop.DBus.Properties"
        return fake

    def _with_module(self, name, module, func):
        orig = sys.modules.get(name)
        sys.modules[name] = module
        try:
            return func()
        finally:
            if orig is None:
                del sys.modules[name]
            else:
                sys.modules[name] = orig

    def test_hostnamed_chassis(self):
        calls = []
        def call_blocking(*args, **kwargs):
            calls.append(args)
            return "laptop"
        class FakeBus:
            def call_blocking(self, *args, **kwargs):
                return call_blocking(*args, **kwargs)
        fake = self._fake_dbus(None)
        fake.SystemBus = FakeBus
        self.assertEqual(self._with_module("dbus", fake, ppd_config.get_hostnamed_chassis), "laptop")
        self.assertEqual(calls, [("org.freedesktop.hostname1", "/org/freedesktop/hostname1",
                                  "org.freedesktop.DBus.Properties", "Get", "ss",
                                  ("org.freedesktop.hostname1", "Chassis"))])

    def test_hostnamed_unknown_chassis(self):
        fake = self._fake_dbus(lambda: "")
        self.assertIsNone(self._with_module("dbus", fake, ppd_config.get_hostnamed_chassis))

    def test_hostnamed_error(self):
        def fail():
            raise RuntimeError("no hostnamed")
        fake = self._fake_dbus(fail)
        self.assertIsNone(self._with_module("dbus", fake, ppd_config.get_hostnamed_chassis))

    def test_fallback_without_hostnamed(self):
        class FakeRecommender:
            def get_chassis_type(self):
                return "Notebook"
        fake = types.ModuleType("tuned.utils.profile_recommender")
        fake.ProfileRecommender = FakeRecommender
        ppd_config.get_hostnamed_chassis = lambda: None
        orig = sys.modules.get("tuned.utils.profile_recommender")
        sys.modules["tuned.utils.profile_recommender"] = fake
        try:
            self.assertEqual(ppd_config.get_chassis_type(), "Notebook")
        finally:
            if orig is None:
                del sys.modules["tuned.utils.profile_recommender"]
            else:
                sys.modules["tuned.utils.profile_recommender"] = orig
