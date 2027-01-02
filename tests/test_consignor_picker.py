"""Offline tests for the staff consignor picker and shared status colours."""

import importlib
from pathlib import Path
from unittest import mock

from jinja2 import Environment, FileSystemLoader

from test_offline import D, OfflineTest

ROOT = Path(__file__).resolve().parents[1]


class ConsignorPickerTests(OfflineTest):
    def setUp(self):
        super().setUp()
        self.portal = importlib.import_module("retail_consignor_management.portal")
        self.st = importlib.import_module("retail_consignor_management.statuses")
        patch = mock.patch.object(self.portal, "is_staff", lambda *args: True)
        patch.start()
        self.addCleanup(patch.stop)

    def add(self, name, brand, status=None, **kwargs):
        return self.s.add("Store Consignor", name=name, brand_name=brand,
                          consignor_status=status, **kwargs)

    def render(self, **context):
        env = Environment(loader=FileSystemLoader(str(ROOT / "retail_consignor_management")),
                          autoescape=True)
        return env.get_template("templates/includes/consignor_picker.html").render(
            is_staff=True, consignor_list=self.portal.list_store_consignors(), **context)

    def test_sorts_by_display_name_ignoring_case(self):
        self.add("01", "zebra Crafts", "Doing Business", prefix="AA")
        self.add("02", "The Cross-eyed Cat", "New", prefix="TC")
        self.add("03", "apple Studio", "On Hold", prefix="ZZ")
        self.add("04", "beta Goods", "Doing Business")
        self.add("delta Fallback", None, "New")
        self.add("06", "Apple Studio", "Terminated", prefix="BB")
        for include_status in (False, True):
            rows = self.portal.list_store_consignors(include_status=include_status)
            self.assertEqual([r.name for r in rows], ["06", "03", "04", "delta Fallback", "02", "01"])
        rows = self.portal.list_store_consignors()
        context = D()
        with mock.patch.object(self.portal, "is_manager", lambda: True), \
             mock.patch.object(self.portal, "is_associate", lambda: False), \
             mock.patch.object(self.portal, "has_pending_returns", lambda _: False), \
             mock.patch.object(self.portal, "get_portal_rights", lambda: {}):
            self.portal.apply_portal_context(context, None)
        self.assertEqual([r.name for r in context.consignor_list], [r.name for r in rows if r.name != "06"])
        self.f.form_dict["show_terminated"] = "1"
        shown = D()
        with mock.patch.object(self.portal, "is_manager", lambda: True), \
             mock.patch.object(self.portal, "is_associate", lambda: False), \
             mock.patch.object(self.portal, "has_pending_returns", lambda _: False), \
             mock.patch.object(self.portal, "get_portal_rights", lambda: {}):
            self.portal.apply_portal_context(shown, None)
        self.assertEqual([r.name for r in shown.consignor_list], [r.name for r in rows])

    def test_every_status_has_a_shared_colour(self):
        self.st.seed_statuses()
        self.s.add("Consignor Status", name="Ended", colour="#bf4343")
        self.s.add("Consignor Status", name="Wholesale", colour="#db2777")
        self.s.add("Consignor Status", name="Unassigned colour", colour=None)
        for i, status in enumerate(list(self.st.DEFAULT_STATUSES) +
                                   ["Ended", "Wholesale", "Unassigned colour"]):
            self.add(str(i), "Brand " + str(i), status)
        self.add("legacy", "Legacy Brand", contract_status="Imported Status")
        self.add("empty", "Empty Brand")

        rows = {r.name: r for r in self.portal.list_store_consignors()}
        colours = {r.picker_status: r.picker_colour for r in rows.values() if r.picker_status}
        expected = {
            "New": "#2563eb",
            "Doing Business": "#16a34a",
            "On Hold": "#0891b2",
            "Leaving Selling Stock": "#d97706",
            "Leaving Return Stock": "#9333ea",
            "Terminated": "#e57373",
            "Ended": "#bf4343",
            "Wholesale": "#db2777",
        }
        for status, colour in expected.items():
            self.assertEqual(colours[status], colour, status)
        for status, colour in colours.items():
            self.assertRegex(colour, r"^#[0-9a-f]{6}$", status)
            red, green, blue = (int(colour[i:i + 2], 16) for i in (1, 3, 5))
            self.assertGreater(max(red, green, blue) - min(red, green, blue), 30, status)
        self.assertEqual(len(set(colours.values())), len(colours))
        self.assertEqual(rows["legacy"].picker_status, "Imported Status")
        self.assertEqual(rows["empty"].picker_status, "")

        desk = self.st.desk_status_colours()
        for status, colour in colours.items():
            self.assertEqual(desk[status]["colour"], colour)
            self.assertNotIn(desk[status]["theme"], ("gray", "grey", ""))
        boot = {}
        with mock.patch.object(self.f.db, "table_exists", lambda _: True, create=True):
            self.st.extend_bootinfo(boot)
        self.assertEqual(boot["consignor_status_colours"], desk)

    def test_manager_colours_and_invalid_colours(self):
        records = [
            D(name="On Hold", colour="#AB1234"),
            D(name="New", colour="red; background:url(x)"),
            D(name="Custom", colour="invalid"),
        ]
        colours = self.st.build_status_colours(records)
        self.assertEqual(colours["On Hold"], "#ab1234")
        self.assertEqual(colours["New"], "#2563eb")
        self.assertTrue(self.st.valid_colour(colours["Custom"]))
        self.assertEqual(colours, self.st.build_status_colours(list(reversed(records))))

    def test_template_preserves_submission_and_escapes_labels(self):
        self.st.seed_statuses()
        self.add("one", "Shelley <Test>", "Doing Business", prefix="SM")
        self.add("two", "Old Brand", "Terminated", prefix="OB")
        html = self.render(consignor_name="one")
        self.assertIn('id="consignor-pick" name="consignor" onchange="this.form.submit()"', html)
        self.assertIn('value="SM"', html)
        self.assertIn("Shelley &lt;Test&gt; (SM)", html)
        self.assertNotIn("<Test>", html)
        self.assertIn('data-status="Doing Business"', html)
        self.assertIn('data-colour="#e57373"', html)
        self.assertRegex(html, r'value="SM" selected')
        env = Environment(loader=FileSystemLoader(str(ROOT / "retail_consignor_management")))
        self.assertEqual(env.get_template("templates/includes/consignor_picker.html")
                         .render(is_staff=False).strip(), "")

    def test_non_staff_cannot_get_picker_list(self):
        self.add("one", "Brand", "Doing Business")
        with mock.patch.object(self.portal, "is_staff", lambda *args: False):
            self.assertEqual(self.portal.list_store_consignors(), [])

    def test_non_staff_cannot_get_desk_colours(self):
        with mock.patch("retail_consignor_management.permissions.is_staff", lambda *args: False):
            with self.assertRaises(Exception):
                self.st.get_desk_status_colours()
