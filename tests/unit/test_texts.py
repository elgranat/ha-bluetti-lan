"""Names, states and icons of the entities in all languages."""
import json
import re
import unittest

from helpers import ROOT, registers, relay_module

PACKAGE = ROOT / "custom_components" / "bluetti_lan"
ATTRIBUTES = {
    ("binary_sensor", "station_problem"): {"codes": ()},
    ("sensor", "schedule_slot"): {"action": ("off", "charge", "discharge", "standby")},
}


def load(name):
    return json.loads((PACKAGE / name).read_text(encoding="utf-8"))


def flat(data, path=()):
    for key, value in data.items():
        yield from flat(value, (*path, key)) if isinstance(value, dict) else [((*path, key), value)]


class TextTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.english, cls.russian = (dict(flat(load(f"translations/{lang}.json"))) for lang in ("en", "ru"))
        cls.rows = [*registers.READINGS, *registers.cell_readings(12), *(c.as_reading() for c in registers.CONTROLS)]

    def test_every_language_is_complete(self):
        names = {file.name for file in (PACKAGE / "translations").iterdir()}
        self.assertLessEqual({"en.json", "ru.json"}, names)
        self.assertEqual(load("strings.json"), load("translations/en.json"))
        for name in sorted(names):
            self.check_language(name, dict(flat(load(f"translations/{name}"))))
        for path, value in self.russian.items():
            if path[-1] == "name":
                self.assertRegex(value, "[а-я]", path)

    def check_language(self, name, texts):
        """The same keys and placeholders as in English. The order of the placeholders is free."""
        self.assertRegex(name, r"^[a-z]{2,3}(-[A-Za-z0-9]+)?\.json$")
        self.assertEqual(self.english.keys(), texts.keys(), name)
        for path, value in texts.items():
            self.assertTrue(value.strip(), (name, path))
            self.assertEqual(*(sorted(re.findall(r"{\w+}", text)) for text in (self.english[path], value)), (name, path))

    def test_a_faulty_language_is_noticed(self):
        path = ("exceptions", "port_in_use", "message")
        self.check_language("de.json", {**self.english, path: "{port} ist belegt."})
        for faulty in ({**self.english, path: "Belegt."}, {**self.english, path: " "}, {**self.english, ("x",): "x"},
                       {key: value for key, value in self.english.items() if key != path}):
            with self.assertRaises(AssertionError):
                self.check_language("de.json", faulty)

    def test_every_entity_state_and_attribute_has_a_text_and_nothing_else_has(self):
        wanted = set()
        for row in self.rows:
            base = ("entity", row.platform, row.translation_key or row.key)
            wanted |= {(*base, "name")} | {(*base, "state", option) for option in row.options or ()}
            self.assertEqual(bool(row.attributes), base[1:] in ATTRIBUTES, row.key)
        for (platform, key), names in ATTRIBUTES.items():
            for name, states in names.items():
                base = ("entity", platform, key, "state_attributes", name)
                wanted |= {(*base, "name")} | {(*base, "state", state) for state in states}
        for control in registers.CONTROLS:
            base = ("entity", control.platform, control.key)
            wanted |= {(*base, "name")} | {(*base, "state", option) for option in control.names.values()}
        self.assertEqual({path for path in self.english if path[0] == "entity"}, wanted)

    def test_placeholders(self):
        for row in self.rows:
            name = self.english["entity", row.platform, row.translation_key or row.key, "name"]
            self.assertEqual(set(re.findall(r"{(\w+)}", name)), set(row.placeholders), row.key)

    def test_icons_belong_to_entities_and_every_entity_without_a_class_has_one(self):
        icons = {(platform, key) for platform, entries in load("icons.json")["entity"].items() for key in entries}
        entities = {(row.platform, row.translation_key or row.key): row.device_class for row in self.rows}
        entities.update({(c.platform, c.key): c.device_class for c in registers.CONTROLS})
        self.assertEqual(icons - entities.keys(), set())
        self.assertEqual({key for key, device_class in entities.items() if device_class in (None, "enum")} - icons, set())

    def test_names_of_one_platform_differ(self):
        for language in (self.english, self.russian):
            names = [(path[1], value.lower()) for path, value in language.items() if path[0] == "entity" and path[3:] == ("name",)]
            self.assertEqual(len(names), len(set(names)))

    def test_every_error_and_issue_has_a_text_and_nothing_else_has(self):
        def keys(section):
            return {path[1] for path in self.english if path[0] == section}
        self.assertEqual(keys("exceptions"), {
            "offline", "busy", "refused", "unsupported", "not_ready", "soc_order", "unconfirmed",  # CommandError
            "still_connected", "port_in_use"})
        self.assertEqual(keys("issues"), {"unknown_model", "serial_mismatch", "unusable_serial", "unidentified"})
        self.assertEqual({path[1:] for path in self.english if path[0] == "selector"}, {
            ("cloud", "options", host.split(".")[0]) for host in relay_module.CLOUD_HOSTS})
        for host in relay_module.CLOUD_HOSTS:
            for language in (self.english, self.russian):
                self.assertIn(f"({host})", language["selector", "cloud", "options", host.split(".")[0]])

    def test_setup_texts(self):
        """No promise that a connected station comes at once; Home Assistant has its own text for a finished change."""
        self.assertEqual({path[1:3] for path in self.english if path[0] == "config"}, {
            ("step", "user"), ("step", "reconfigure"), ("error", "port_in_use")})
        for language, words in ((self.english, ("connected again", "Do not switch the station off", "remove the DNS entry")),
                                (self.russian, ("подключится заново", "не выключайте", "уберите запись DNS"))):
            for word in words:
                self.assertIn(word, language["config", "step", "user", "description"])
            for step in ("user", "reconfigure"):  # both names must lead here
                self.assertIn(" iot.bluettipower.com", language["config", "step", step, "description"])

    def test_manifest(self):
        manifest = load("manifest.json")
        self.assertEqual(list(manifest), ["domain", "name", *sorted(manifest.keys() - {"domain", "name"})])
        self.assertEqual(manifest["documentation"], "https://github.com/elgranat/ha-bluetti-lan")
        self.assertEqual(manifest["issue_tracker"], "https://github.com/elgranat/ha-bluetti-lan/issues")
        self.assertEqual(manifest["codeowners"], ["@elgranat"])
        self.assertEqual(manifest["categories"], ["energy.backup_power", "energy.solar_batteries"])

    def test_agreed_russian_wording(self):
        """The words of Home Assistant itself; its "Состояние заряда" is the level in percent."""
        sensors = {path[2:]: value for path, value in self.russian.items() if path[:2] == ("entity", "sensor")}
        for key, wording in {
                "battery_level": "Уровень заряда", "charging_state": "Состояние зарядки", "grid_energy": "Энергия из сети",
                "cell_voltage_min": "Минимальное напряжение ячейки", "cell_voltage_max": "Максимальное напряжение ячейки",
                "cell_voltage_spread": "Разброс напряжения ячеек", "ac_output_power": "Мощность выхода AC",
                "dc_output_power": "Мощность выхода DC", "ac_output_energy": "Энергия выхода AC",
                "dc_output_energy": "Энергия выхода DC", "dc_12v_power": "Мощность выхода 12 В"}.items():
            self.assertEqual(sensors[key, "name"], wording)
        self.assertEqual(sensors["charging_state", "state", "idle"], "Бездействие")
        for platform in ("sensor", "select"):
            self.assertEqual(self.russian["entity", platform, "work_mode", "state", "self_use"], "Собственное потребление")
        self.assertNotIn("Состояние заряда", self.russian.values())
        self.assertEqual(self.english["entity", "sensor", "grid_energy", "name"], "Grid energy")
        self.assertEqual(self.russian["entity", "binary_sensor", "station_problem", "name"], "Неисправность станции")


if __name__ == "__main__":
    unittest.main()
