"""Offline tests for configurable site branding and its migration."""

import hashlib
import html
import importlib
import json
import re
import types
from pathlib import Path
from unittest import mock

from jinja2 import DictLoader, Environment, ChoiceLoader, FileSystemLoader
from markupsafe import Markup

from branding_helpers import APP, ROOT, seed_data
from test_offline import D, Doc, OfflineTest, template_frappe

# SHA-256 of the templates rendered before branding moved into settings.
OLD_EMAIL = {'phone': '0b80cde5bc2ace5877ec78a2d7a98ba4f0293b679239a7efae0ca36c0a742309', 'none': '7879e0217ac7937bddc00a2d15234e944212f8bc4d52c7e851d6584c696940c9'}
OLD_CONTRACT = 'd04f0bbee3d48b0158dbc56e147268741e8058f0bf8c0d7786785c8a6d34da63'

DOC = D(
	first_name="Test", last_name="Artist", brand_name="Test Brand", email_id="artist@example.com",
	phone_number="+1-403-555-0100", consignor_rate=50, payment_method="e-transfer", gst="no",
	address="1 Main", city="Town", province="AB", postal_code="A1A 1A1",
)
CONTRACT = "retail_consignor_management/print_format/consignor_applicant_contract/consignor_applicant_contract.json"


def decoded(path):
	content = path.read_text(encoding="utf-8")
	if path.suffix == ".json":
		try:
			content = json.dumps(json.loads(content), ensure_ascii=False)
		except ValueError:
			pass
	return content


def hardcoded(app, seed="migration_data/branding.json"):
	patterns = re.compile(
		r"craftedgoods\.ca|510[ +]77[ +]Ave|25[ +]Greenbriar|T2H[ +]?1C3|T3B[ +]?5X4|2624691",
		re.I,
	)
	found = []
	for path in sorted(Path(app).rglob("*")):
		if not path.is_file() or "__pycache__" in path.parts:
			continue
		relative = path.relative_to(app)
		if "tests" in relative.parts or relative.as_posix() == seed:
			continue
		if path.suffix not in {".py", ".json", ".html", ".js", ".md", ".txt", ".csv", ".css", ".xml", ".yaml", ".yml"}:
			continue
		for match in patterns.finditer(decoded(path)):
			found.append(f"{relative}: {match.group(0)}")
	return found


class BrandingSettingsTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.b = importlib.import_module("retail_consignor_management.branding")
		self.patch = importlib.import_module("retail_consignor_management.patches.seed_branding")
		patcher = mock.patch.object(Doc, "db_insert", lambda doc: doc.insert(), create=True)
		patcher.start()
		self.addCleanup(patcher.stop)

	def company(self, phone="+1 403 555 0100"):
		self.s.add(
			"Company", name="Example Ltd", company_name="Example Ltd", phone_no=phone,
			website="https://example.org", company_logo="/files/example.png", email="info@example.org",
		)
		self.s.singles[("Consignor Settings", "company")] = "Example Ltd"

	def render_email(self):
		source = json.loads((APP / "fixtures/email_template.json").read_text())[0]["response"]
		return Environment().from_string(source).render(
			first_name="Test", signing_link="https://portal.example/sign", signing_link_expiry_days=30,
			consignor_branding=self.b.consignor_branding,
		)

	def render_contract(self, **doc):
		source = json.loads((APP / CONTRACT).read_text())["html"]
		links = {name: (lambda value: value or "") for name in (
			"instagram_link", "website_link", "etsy_link", "facebook_link", "tiktok_link")}
		return Environment().from_string(source).render(
			doc=D({**DOC, **doc}),
			frappe=D(template_frappe(), utils=D(
				formatdate=lambda *args: "2027-02-01", today=lambda: "2027-02-01",
				format_datetime=lambda *args, **kwargs: "01-Feb-2027 12:00")),
			consignor_branding=self.b.consignor_branding,
			**links,
		)

	def test_app_has_no_hardcoded_business_details(self):
		self.assertEqual(hardcoded(APP), [])

	def test_new_site_settings_and_templates_are_blank(self):
		settings = json.loads(
			(APP / "retail_consignor_management/doctype/consignor_settings/consignor_settings.json").read_text()
		)
		fields = {f["fieldname"]: f for f in settings["fields"]}
		for name in (
			"legal_entity_name", "site_brand_name", "brand_short_name", "brand_tagline", "brand_website_url",
			"brand_instagram", "public_portal_url", "brand_logo", "brand_print_logo",
			"store_locations_heading", "store_locations",
		):
			self.assertIn(name, settings["field_order"])
			self.assertFalse(fields[name].get("default"), name)
		email = self.render_email()
		self.assertIn("partner with us", email)
		self.assertNotIn("<table", email)
		self.assertNotIn("&nbsp;|&nbsp;", email)
		self.assertNotIn("CRAFTED", email.upper())
		contract = self.render_contract()
		body = contract[contract.index("<body>"):]
		self.assertNotIn("contract-logo", body)
		self.assertNotIn("contract-letterhead", body)
		self.assertNotIn("contract-legal", body)
		self.assertNotIn("operating as", body)
		self.assertNotIn("CFMS", body)
		self.assertNotIn("CRAFTED", body.upper())

		welcome = importlib.import_module("retail_consignor_management.welcome")
		welcome.brand_email_footer()
		welcome.brand_website_name()
		self.assertIsNone(self.s.singles.get(("System Settings", "email_footer_address")))
		self.assertIsNone(self.s.singles.get(("System Settings", "disable_standard_email_footer")))
		self.assertIsNone(self.s.singles.get(("Website Settings", "app_name")))

	def test_migration_fills_only_empty_fields(self):
		self.company()
		self.s.singles[("Consignor Settings", "site_brand_name")] = "My Shop"
		self.s.singles[("Consignor Settings", "legal_entity_name")] = "My Legal Ltd"
		self.s.singles[("Consignor Settings", "brand_tagline")] = ""
		self.s.singles[("System Settings", "email_footer_address")] = seed_data()["previous_email_footer"]
		self.f.conf = D(host_name="portal.example")
		self.patch.execute()
		get = lambda field: self.s.singles.get(("Consignor Settings", field))
		self.assertEqual(get("site_brand_name"), "My Shop")
		self.assertEqual(get("legal_entity_name"), "My Legal Ltd")
		self.assertEqual(get("brand_tagline"), seed_data()["settings"]["brand_tagline"])
		self.assertEqual(get("public_portal_url"), "https://portal.example")
		self.assertEqual(len(self.s.find("Consignor Store Location")), 2)
		self.assertEqual(get("brand_last_footer"), seed_data()["previous_email_footer"])
		# Running it again neither duplicates locations nor replaces existing ones.
		self.s.find("Consignor Store Location")[0]["location_name"] = "Custom"
		self.patch.execute()
		rows = self.s.find("Consignor Store Location")
		self.assertEqual(len(rows), 2)
		self.assertEqual(rows[0]["location_name"], "Custom")
		patches = (APP / "patches.txt").read_text()
		self.assertIn("retail_consignor_management.patches.seed_branding", patches.split("[post_model_sync]")[1])
		self.assertIn("Migration seed data", seed_data()["_comment"])
		self.assertNotIn("migration_data", (APP / "install.py").read_text())

	def test_migrated_email_and_contract_render_identically(self):
		for phone, key in (("+1 403 555 0100", "phone"), ("", "none")):
			with self.subTest(phone=phone):
				self.f.reset()
				self.s = self.f.store
				self.company(phone)
				self.patch.execute()
				email = self.render_email()
				self.assertEqual(digest(email), OLD_EMAIL[key], email)
		legal = self.s.singles[("Consignor Settings", "legal_entity_name")]
		self.s.singles[("Consignor Settings", "legal_entity_name")] = legal
		contract = self.render_contract(contract_has_old_rent=1)
		self.assertEqual(digest(contract), OLD_CONTRACT)

	def test_standard_company_address_and_website_fallbacks(self):
		self.company()
		self.s.singles[("Website Settings", "app_name")] = "Website Brand"
		self.s.add(
			"Address", name="Main-Address", address_title="Main", address_line1="8 King Street",
			city="Town", state="AB", pincode="A1A 1A1",
		)
		self.s.add("Dynamic Link", parent="Main-Address", parenttype="Address",
		           link_doctype="Company", link_name="Example Ltd")
		b = self.b.get_branding()
		self.assertEqual(b["name"], "Website Brand")
		self.assertEqual(b["website"], "https://example.org")
		self.assertEqual(b["logo"], "/files/example.png")
		self.assertEqual(b["phone"], "+1 403 555 0100")
		self.assertEqual(b["legal_line"], "Example Ltd operating as Website Brand")
		self.assertEqual(b["locations"][0]["address"], "8 King Street, Town AB A1A 1A1")
		self.assertIn("8 King Street", self.render_email())

	def test_partial_branding_leaves_out_empty_elements_and_escapes_values(self):
		values = {
			"site_brand_name": "<b>Shop</b>",
			"brand_instagram": "@myshop",
		}
		for key, value in values.items():
			self.s.singles[("Consignor Settings", key)] = value
		email = self.render_email()
		self.assertIn("@myshop", email)
		self.assertNotIn("<b>Shop</b>", email)
		self.assertIn("&lt;b&gt;Shop&lt;/b&gt;", email)
		self.assertNotIn("&nbsp;|&nbsp;", email)
		self.assertNotIn("font-style:italic", email)
		self.assertNotIn("border-top:1px solid #dddddd", email)
		self.f.request = types.SimpleNamespace(path="/consignor/home")
		self.s.singles[("Consignor Settings", "site_brand_name")] = "</script><script>x</script>"
		context = self.b.update_website_context(D(head_include="<meta name='a'>"))
		head = str(context["head_include"])
		self.assertTrue(head.startswith("<meta name='a'>"))
		self.assertEqual(head.count("</script>"), 1)
		match = re.search(r'id="consignor-branding">(.*?)</script>', head)
		self.assertEqual(json.loads(match.group(1))["name"], "</script><script>x</script>")

	def test_configured_public_portal_url_takes_priority(self):
		from retail_consignor_management.site_url import public_url

		self.f.local = D(conf=D(host_name="https://host.example"))
		self.assertEqual(public_url("/a"), "https://host.example/a")
		self.s.singles[("Consignor Settings", "public_portal_url")] = "https://portal.example/"
		self.assertEqual(public_url("/a"), "https://portal.example/a")
		self.assertEqual(public_url("https://other.example/x"), "https://other.example/x")

	def test_footer_and_website_name_follow_branding_but_keep_custom_values(self):
		welcome = importlib.import_module("retail_consignor_management.welcome")
		self.patch.execute()
		welcome.brand_email_footer()
		welcome.brand_website_name()
		self.assertEqual(self.s.defaults["email_footer_address"], seed_data()["previous_email_footer"])
		self.s.singles[("Consignor Settings", "site_brand_name")] = "New Brand"
		welcome.brand_email_footer()
		welcome.brand_website_name()
		self.assertTrue(self.s.defaults["email_footer_address"].startswith("New Brand · "))
		self.assertEqual(self.s.singles[("Website Settings", "app_name")], "New Brand")

		self.s.singles[("System Settings", "email_footer_address")] = "Custom footer"
		self.s.singles[("Website Settings", "app_name")] = "Custom website"
		self.s.singles[("Consignor Settings", "site_brand_name")] = "Third Brand"
		welcome.brand_email_footer()
		welcome.brand_website_name()
		self.assertEqual(self.s.singles[("System Settings", "email_footer_address")], "Custom footer")
		self.assertEqual(self.s.singles[("Website Settings", "app_name")], "Custom website")

	def test_thank_you_page_and_signing_messages_use_settings(self):
		loader = ChoiceLoader([
			DictLoader({"templates/web.html": "{% block page_content %}{% endblock %}"}),
			FileSystemLoader(str(APP)),
		])
		env = Environment(loader=loader)
		env.globals.update(consignor_branding=self.b.consignor_branding, consignor_asset=lambda path: path)
		signing = importlib.import_module("retail_consignor_management.contract_signing")
		empty = env.get_template("www/consignor_applicant_thanks.html").render()
		self.assertNotIn("cx-thanks-brand", empty)
		self.assertIn("contact us", signing.branded(signing.MESSAGES["expired"]))
		self.patch.execute()
		filled = env.get_template("www/consignor_applicant_thanks.html").render()
		self.assertIn("Crafted Goods", filled)
		self.assertIn("Calgary Farmers", html.unescape(filled))
		self.assertEqual(
			signing.branded(signing.MESSAGES["expired"]),
			"This signing link has expired. Please contact CRAFTED and ask for a new contract link.",
		)


def digest(value):
	return hashlib.sha256(value.encode("utf-8")).hexdigest()
