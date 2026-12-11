from tuned.utils.config_parser import ConfigParser, Error
from tuned.exceptions import TunedException
import tuned.logs
import os

log = tuned.logs.get()

PPD_POWER_SAVER = "power-saver"
PPD_BALANCED = "balanced"
PPD_PERFORMANCE = "performance"

MAIN_SECTION = "main"
PROFILES_SECTION = "profiles"
BATTERY_SECTION = "battery"
LAPTOP_SECTION = "laptop"
DEFAULT_PROFILE_OPTION = "default"
BATTERY_DETECTION_OPTION = "battery_detection"
CHASSIS_DETECTION_OPTION = "chassis_detection"
SYSFS_ACPI_MONITOR_OPTION = "sysfs_acpi_monitor"

# Chassis types of portable machines, as named by systemd-hostnamed and, for
# the SMBIOS fallback, by the profile recommender
PORTABLE_CHASSIS_TYPES = {"laptop", "convertible", "tablet", "handset", "watch",
                          "Portable", "Laptop", "Notebook", "Hand Held", "Sub Notebook",
                          "Tablet", "Convertible", "Detachable"}


def get_hostnamed_chassis():
    """
    Returns the chassis type from systemd-hostnamed, or None if it is not
    available or does not know the chassis type.
    """
    try:
        import dbus
        chassis_type = dbus.SystemBus().call_blocking(
            "org.freedesktop.hostname1", "/org/freedesktop/hostname1", dbus.PROPERTIES_IFACE,
            "Get", "ss", ("org.freedesktop.hostname1", "Chassis"), timeout=10)
        return str(chassis_type) or None
    except Exception as error:
        get_dbus_name = getattr(error, "get_dbus_name", None)
        if isinstance(error, ImportError) or \
                (get_dbus_name and get_dbus_name() == "org.freedesktop.DBus.Error.ServiceUnknown"):
            log.debug("systemd-hostnamed is not available: %s" % error)
        else:
            log.info("Could not get the chassis type from systemd-hostnamed: %s" % error)
        return None


def get_chassis_type():
    chassis_type = get_hostnamed_chassis()
    if chassis_type:
        return chassis_type
    from tuned.utils.profile_recommender import ProfileRecommender
    return ProfileRecommender().get_chassis_type()


class ProfileMap:
    """
    Mapping of PPD profiles to TuneD profiles or vice versa.
    """
    def __init__(self, ac_map, dc_map):
        self._ac_map = ac_map
        self._dc_map = dc_map

    def get(self, profile, on_battery):
        """
        Returns a TuneD profile corresponding to the given
        PPD profile and power supply status (or vice versa).
        """
        profile_map = self._dc_map if on_battery else self._ac_map
        return profile_map[profile]

    def keys(self, on_battery):
        """
        Returns the supported PPD or TuneD profiles.
        """
        profile_map = self._dc_map if on_battery else self._ac_map
        return profile_map.keys()


class PPDConfig:
    """
    Configuration for the tuned-ppd daemon.
    """
    def __init__(self, config_file, tuned_interface, get_chassis=get_chassis_type):
        self._tuned_interface = tuned_interface
        self._get_chassis = get_chassis
        self.load_from_file(config_file)

    @property
    def battery_detection(self):
        """
        Whether battery detection is enabled.
        """
        return self._battery_detection

    @property
    def default_profile(self):
        """
        Default PPD profile to set during initialization.
        """
        return self._default_profile

    @property
    def ppd_to_tuned(self):
        """
        Mapping of PPD profiles to TuneD profiles.
        """
        return self._ppd_to_tuned

    @property
    def tuned_to_ppd(self):
        """
        Mapping of TuneD profiles to PPD profiles.
        """
        return self._tuned_to_ppd

    @property
    def sysfs_acpi_monitor(self):
        """
        Whether to react to changes of ACPI platform profile
        done via function keys (e.g., Fn-L) on newer Thinkpad
        machines. Experimental feature.
        """
        return self._sysfs_acpi_monitor

    def load_from_file(self, config_file):
        """
        Loads the configuration from the provided file.
        """
        cfg = ConfigParser()

        if not os.path.isfile(config_file):
            raise TunedException("Configuration file '%s' does not exist" % config_file)
        try:
            cfg.read(config_file)
        except Error:
            raise TunedException("Error parsing the configuration file '%s'" % config_file)

        if PROFILES_SECTION not in cfg:
            raise TunedException("Missing profiles section in the configuration file '%s'" % config_file)
        profile_dict_ac = dict(cfg[PROFILES_SECTION])
        ppd_profiles = set(profile_dict_ac.keys())

        if PPD_POWER_SAVER not in profile_dict_ac:
            raise TunedException("Missing power-saver profile in the configuration file '%s'" % config_file)

        if PPD_BALANCED not in profile_dict_ac:
            raise TunedException("Missing balanced profile in the configuration file '%s'" % config_file)

        if PPD_PERFORMANCE not in profile_dict_ac:
            raise TunedException("Missing performance profile in the configuration file '%s'" % config_file)

        if MAIN_SECTION not in cfg or DEFAULT_PROFILE_OPTION not in cfg[MAIN_SECTION]:
            self._default_profile = PPD_BALANCED
        else:
            self._default_profile = cfg[MAIN_SECTION][DEFAULT_PROFILE_OPTION]

        if self._default_profile not in profile_dict_ac:
            raise TunedException("Default profile '%s' missing in the profile mapping" % self._default_profile)

        try:
            chassis_detection = cfg.getboolean(MAIN_SECTION, CHASSIS_DETECTION_OPTION, fallback=LAPTOP_SECTION in cfg)
        except ValueError:
            raise TunedException("Invalid %s value in the configuration file '%s'" % (CHASSIS_DETECTION_OPTION, config_file))

        if chassis_detection and LAPTOP_SECTION not in cfg:
            raise TunedException("Missing laptop section in the configuration file '%s'" % config_file)

        laptop_dict = dict(cfg[LAPTOP_SECTION]) if chassis_detection else {}
        unknown_laptop_profiles = set(laptop_dict.keys()) - ppd_profiles
        if unknown_laptop_profiles:
            raise TunedException("Unknown PPD profiles in the laptop section of '%s': %s" % (config_file, ", ".join(sorted(unknown_laptop_profiles))))

        if chassis_detection:
            chassis_type = self._get_chassis()
            portable = chassis_type in PORTABLE_CHASSIS_TYPES
            log.info("Chassis type: %s, %s the laptop section" % (chassis_type or "unknown", "using" if portable else "not using"))
            if portable:
                profile_dict_ac = profile_dict_ac | laptop_dict

        self._battery_detection = cfg.getboolean(MAIN_SECTION, BATTERY_DETECTION_OPTION, fallback=BATTERY_SECTION in cfg)

        if self._battery_detection and BATTERY_SECTION not in cfg:
            raise TunedException("Missing battery section in the configuration file '%s'" % config_file)

        profile_dict_dc = profile_dict_ac | dict(cfg[BATTERY_SECTION]) if self._battery_detection else profile_dict_ac

        # Make sure all of the TuneD profiles specified in the configuration file actually exist
        unknown_tuned_profiles = (set(profile_dict_ac.values()) | set(profile_dict_dc.values()) | set(laptop_dict.values())) - set(self._tuned_interface.profiles())
        if unknown_tuned_profiles:
            raise TunedException("Unknown TuneD profiles in the configuration file: " + ", ".join(unknown_tuned_profiles))

        # Make sure there are no PPD profiles appearing in the battery section which are not defined before
        unknown_battery_profiles = set(profile_dict_dc.keys()) - set(profile_dict_ac.keys())
        if unknown_battery_profiles:
            raise TunedException("Unknown PPD profiles in the battery section: " + ", ".join(unknown_battery_profiles))

        # Make sure the profile mapping is injective so it can be reverted, also
        # with the laptop section applied when this machine is not a laptop
        battery_dict = dict(cfg[BATTERY_SECTION]) if self._battery_detection else {}
        laptop_ac = dict(cfg[PROFILES_SECTION]) | laptop_dict
        for profile_map in (profile_dict_ac, profile_dict_dc, laptop_ac, laptop_ac | battery_dict):
            if len(set(profile_map.values())) != len(profile_map):
                raise TunedException("Duplicate profile mapping in the configuration file '%s'" % config_file)

        self._ppd_to_tuned = ProfileMap(profile_dict_ac, profile_dict_dc)
        self._tuned_to_ppd = ProfileMap({v: k for k, v in profile_dict_ac.items()}, {v: k for k, v in profile_dict_dc.items()})

        self._sysfs_acpi_monitor = cfg.getboolean(MAIN_SECTION, SYSFS_ACPI_MONITOR_OPTION, fallback=True)
