"""Offline unit tests. Run: python3 -m unittest discover -s tests -v

Frappe is replaced by a small in-memory fake; no site or database is needed.
All records below exist only in memory during the tests.
"""

import calendar
import calendar
import configparser
import datetime
import html
import importlib
import io
import json
import re
import shutil
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tests"))
from branding_helpers import ensure_seeded, seed_data  # noqa: E402


class D(dict):
	def __getattr__(self, key):
		if key.startswith("__"):
			raise AttributeError(key)
		return self.get(key)

	def __setattr__(self, key, value):
		self[key] = value


class ValidationError(Exception):
	pass


class PermissionError_(Exception):
	pass


class Store:
	def __init__(self):
		self.rows = {}
		self.singles = {}
		self.defaults = {}
		self.counter = 0

	def add(self, doctype, **values):
		self.counter += 1
		if "name" not in values:
			for key in ("role_name", "workflow_name", "workflow_state_name", "workflow_action_name"):
				if values.get(key):
					values["name"] = values[key]
					break
			else:
				values["name"] = f"{doctype}-{self.counter}"
		doc = Doc(self, doctype=doctype, **values)
		self.rows.setdefault(doctype, []).append(doc)
		return doc

	def move_stock(self, item, warehouse, qty):
		bins = self.find("Bin", {"item_code": item, "warehouse": warehouse})
		stock = bins[0] if bins else self.add("Bin", item_code=item, warehouse=warehouse, actual_qty=0)
		stock.actual_qty += qty

	def find(self, doctype, filters=None):
		rows = self.rows.get(doctype, [])
		if filters is None:
			return list(rows)
		if isinstance(filters, str):
			return [r for r in rows if r.name == filters]
		return [r for r in rows if all(matches(r.get(k), v) for k, v in filters.items())]


def matches(actual, expected):
	if isinstance(expected, (list, tuple)) and len(expected) == 2:
		if isinstance(actual, (datetime.date, datetime.datetime)) or isinstance(expected[1], (datetime.date, datetime.datetime)):
			actual = str(actual)[:10] if actual is not None else None
			if expected[0] != "between":
				expected = (expected[0], str(expected[1])[:10])
		op, value = expected
		if op == "in":
			return actual in value
		if op == "!=":
			return actual != value
		if op == "is":
			return bool(actual) == (value == "set")
		if op == ">":
			return actual is not None and actual > value
		if op == "<":
			return actual is not None and actual < value
		if op == "<=":
			return actual is not None and actual <= value
		if op == ">=":
			return actual is not None and actual >= value
		if op == "between":
			return actual is not None and str(value[0])[:10] <= str(actual)[:10] <= str(value[1])[:10]
		raise AssertionError(f"Unsupported operator {op}")
	return actual == expected


class Doc(D):
	def __getattribute__(self, key):
		# Frappe documents expose child tables named "items" as fields.
		if key == "items" and dict.__contains__(self, key):
			return dict.__getitem__(self, key)
		return super().__getattribute__(key)

	def __init__(self, store, **values):
		super().__init__({k: [D(r) if isinstance(r, dict) else r for r in v] if isinstance(v, list) else v
		                  for k, v in values.items()})
		object.__setattr__(self, "_store", store)
		self.setdefault("flags", D())
		self.setdefault("docstatus", 0)

	def set(self, key, value):
		self[key] = value

	def append(self, key, value):
		if self.get(key) is None:
			self[key] = []
		row = D(value)
		self[key].append(row)
		return row

	def get_doc_before_save(self):
		return self.get("_before")

	def db_set(self, key, value=None, update_modified=True):
		self.update(key if isinstance(key, dict) else {key: value})

	def insert(self, ignore_permissions=False):
		s = self._store
		if self.doctype == "Account" and not self.name:
			company = s.find("Company", self.company)[0]
			prefix = f"{self.account_number} - " if self.account_number else ""
			self.name = f"{prefix}{self.account_name} - {company.abbr}"
		if not self.name and self.doctype == "User":
			self.name = self.email
		if not self.name and self.doctype == "Brand":
			self.name = self.brand
		if not self.name:
			s.counter += 1
			for key in ("role_name", "workflow_name", "workflow_state_name", "workflow_action_name"):
				if self.get(key):
					self.name = self[key]
					break
			else:
				self.name = f"{self.doctype}-{s.counter}"
		s.rows.setdefault(self.doctype, []).append(self)
		if self.doctype == "Consignor Adjustment":
			from retail_consignor_management.consignment_dropoff import set_default_adjustment_warehouse

			set_default_adjustment_warehouse(self)
		return self

	def submit(self):
		self.docstatus = 1
		if self.doctype == "Stock Entry":
			for line in self["items"]:
				for field, sign in (("t_warehouse", 1), ("s_warehouse", -1)):
					if line.get(field):
						self._store.move_stock(line.item_code, line[field], sign * line.qty)
		if self.doctype == "Consignor Adjustment":
			from retail_consignor_management.retail_consignor_management.doctype.consignor_adjustment.consignor_adjustment import ConsignorAdjustment
			from retail_consignor_management.consignment_dropoff import post_adjustment_stock

			ConsignorAdjustment.before_submit(self)
			ConsignorAdjustment.on_submit(self)
			post_adjustment_stock(self)

	def cancel(self):
		self.docstatus = 2


class DB:
	def __init__(self, store):
		self.s = store

	def has_column(self, doctype, column):
		# Optional fields from other apps are absent unless a test enables them.
		return False

	def exists(self, doctype, filters=None):
		rows = self.s.find(doctype, filters)
		return rows[0].name if rows else None

	def count(self, doctype, filters=None):
		return len(self.s.find(doctype, filters))

	def get_single_value(self, doctype, field):
		return self.s.singles.get((doctype, field))

	def set_single_value(self, doctype, field, value, update_modified=True):
		self.s.singles[(doctype, field)] = value

	def get_value(self, doctype, filters, field="name", as_dict=False, for_update=False, order_by=None, cache=False):
		rows = self.s.find(doctype, filters)
		if not rows:
			return None
		row = rows[0]
		if isinstance(field, (list, tuple)):
			values = D({f: row.get(f) for f in field})
			return values if as_dict else tuple(values.values())
		return row.get(field)

	def get_values(self, doctype, filters=None, fieldname="name", as_dict=False, for_update=False, order_by=None, **kwargs):
		rows = self.s.find(doctype, filters)
		if as_dict:
			return [D(r) for r in rows]
		return [tuple(r.get(f) for f in fieldname) if isinstance(fieldname, (list, tuple)) else r.get(fieldname) for r in rows]

	def get_singles_dict(self, doctype):
		return D({field: value for (dt, field), value in self.s.singles.items() if dt == doctype})

	def set_single_value(self, doctype, field, value, **kwargs):
		self.s.singles[(doctype, field)] = value

	def get_default(self, key, parent=None):
		return self.s.defaults.get(key)

	def set_default(self, key, value, parent=None):
		self.s.defaults[key] = value

	def set_value(self, doctype, name, field, value=None, **kwargs):
		row = self.s.find(doctype, name)[0]
		if isinstance(field, dict):
			row.update(field)
		else:
			row[field] = value

	def sql(self, *args, **kwargs):
		return []

	def escape(self, value):
		return "'" + str(value).replace("'", "''") + "'"


def add_months(date, months):
	"""Like Frappe: the 31st becomes the last day of a shorter month."""
	month = date.month - 1 + months
	year, month = date.year + month // 12, month % 12 + 1
	return date.replace(year=year, month=month, day=min(date.day, calendar.monthrange(year, month)[1]))


def make_frappe():
	f = types.ModuleType("frappe")
	f._dict = D
	f.ValidationError = ValidationError
	f.PermissionError = PermissionError_
	f.DoesNotExistError = type("DoesNotExistError", (Exception,), {})
	f.Redirect = type("Redirect", (Exception,), {})

	def throw(message, exc=ValidationError, **kwargs):
		raise exc(message)

	def flt(value=0, precision=None):
		try:
			result = float(value or 0)
		except (TypeError, ValueError):
			result = 0.0
		return round(result, precision) if precision is not None else result

	def cint(value=0):
		try:
			return int(float(value or 0))
		except (TypeError, ValueError):
			return 0

	def whitelist(*args, **kwargs):
		if len(args) == 1 and callable(args[0]) and not kwargs:
			return args[0]
		return lambda fn: fn

	f.throw = throw
	f.parse_json = lambda value: json.loads(value) if isinstance(value, str) and value else value
	f._ = lambda text: text
	f.bold = lambda text: text
	f.whitelist = whitelist
	import secrets
	f.generate_hash = lambda txt=None, length=56: secrets.token_hex((length + 1) // 2)[:length]
	f.set_user = lambda user: setattr(f.session, "user", user)
	def get_print(doctype, name, print_format=None, as_pdf=False, **kwargs):
		if as_pdf:
			return b"%PDF-test"
		return '<html><body><div class="consignor-monthly-report-content">' + html.escape(str(name)) + "</div></body></html>"

	f.get_print = get_print
	f.msgprint = lambda *args, **kwargs: f.messages.append(args[0])
	f.sendmail = lambda **kwargs: f.emails.append(kwargs)

	def log_error(*args, **kwargs):
		f.errors.append((args, kwargs))

	f.log_error = log_error
	utils = types.ModuleType("frappe.utils")
	utils.cint = cint
	utils.flt = flt
	utils.nowtime = lambda: "12:00:00"
	utils.nowdate = lambda: "2027-02-01"
	utils.today = utils.nowdate
	utils.escape_html = html.escape
	utils.cstr = lambda value: "" if value is None else str(value)
	utils.getdate = lambda value: datetime.date.fromisoformat(str(value))

	def get_datetime(value):
		if isinstance(value, datetime.datetime):
			return value
		return datetime.datetime.fromisoformat(str(value))

	utils.get_datetime = get_datetime
	utils.now_datetime = lambda: datetime.datetime(2027, 2, 1, 12, 0, 0)
	utils.add_days = lambda value, days: value + datetime.timedelta(days=days)
	utils.get_url = lambda uri=None, **kwargs: "https://test.example.com" + (uri or "")
	utils.format_datetime = lambda value, fmt=None: str(value)
	utils.get_first_day = lambda value: utils.getdate(value).replace(day=1)
	utils.get_last_day = lambda value: utils.getdate(value).replace(
		day=calendar.monthrange(utils.getdate(value).year, utils.getdate(value).month)[1]
	)
	utils.add_months = lambda value, months: add_months(utils.getdate(value), months)
	utils.date_diff = lambda a, b: (utils.getdate(a) - utils.getdate(b)).days
	f.utils = utils

	rate_limiter = types.ModuleType("frappe.rate_limiter")

	def rate_limit(*args, **kwargs):
		return lambda fn: fn

	rate_limiter.rate_limit = rate_limit
	file_manager = types.ModuleType("frappe.utils.file_manager")
	file_manager.save_file = lambda *args, **kwargs: None
	modules = {
		"frappe": f,
		"frappe.utils": utils,
		"frappe.rate_limiter": rate_limiter,
		"frappe.utils.file_manager": file_manager,
	}
	for name in (
		"frappe.custom",
		"frappe.custom.doctype",
		"frappe.custom.doctype.custom_field",
		"frappe.custom.doctype.custom_field.custom_field",
		"frappe.permissions",
		"frappe.model",
		"frappe.model.document",
		"frappe.model.workflow",
	):
		modules[name] = types.ModuleType(name)

	modules["frappe.custom.doctype.custom_field.custom_field"].create_custom_fields = (
		lambda fields, **kwargs: f.custom_fields.append(fields)
	)
	modules["frappe.permissions"].add_permission = lambda dt, role, level, ptype=None: f.store.add(
		"Custom DocPerm", parent=dt, role=role, permlevel=level
	)
	modules["frappe.permissions"].update_permission_property = lambda *args: None
	modules["frappe.model.document"].Document = Doc
	modules["frappe.utils"].strip_html = lambda text: re.sub(r"<[^>]*>", "", text)
	modules["frappe.model.workflow"].get_workflow_name = lambda dt: f.db.exists("Workflow", {"document_type": dt})
	modules["frappe.model.workflow"].get_workflow = lambda dt: f.store.find("Workflow", {"document_type": dt})[0]

	def get_all(doctype, filters=None, fields=None, pluck=None, order_by=None, limit_page_length=None, **kwargs):
		rows = f.store.find(doctype, filters)
		if limit_page_length:
			rows = rows[:limit_page_length]
		if pluck:
			return [r.get(pluck) for r in rows]
		return [D(r) for r in rows]

	def get_doc(doctype, name=None):
		if isinstance(doctype, dict):
			return Doc(f.store, **doctype)
		rows = f.store.find(doctype, name)
		if not rows:
			raise LookupError(f"{doctype} {name} not found")
		return rows[0]

	f.get_all = get_all
	f.get_list = get_all
	f.get_doc = get_doc
	f.new_doc = lambda doctype: Doc(f.store, doctype=doctype)
	f.get_app_path = lambda app, *parts: str(ROOT.joinpath(app, *parts))
	f.has_permission = lambda *args, **kwargs: True
	f.get_roles = lambda user=None: f.user_roles
	f.only_for = lambda roles: None
	f.get_installed_apps = lambda: list(f.installed_apps)

	def reset():
		f.store = Store()
		f.db = DB(f.store)
		f.conf = D()
		f.flags = D()
		f.session = D(user="staff@example.com")
		f.form_dict = D()
		f.user_roles = ["Consignor Manager"]
		f.installed_apps = ["frappe", "erpnext", "hrms", "retail_store"]
		cache = {}
		f.cache = lambda: types.SimpleNamespace(
			get_value=cache.get,
			set_value=lambda key, value, expires_in_sec=None: cache.__setitem__(key, value),
		)
		f.defaults = types.SimpleNamespace(get_user_default=lambda *args, **kwargs: None)
		f.messages, f.emails, f.errors, f.custom_fields = [], [], [], []
		for dt in ("Consignor Settings", "Consignor Settings Warehouse"):
			f.store.add("DocType", name=dt)

	f.reset = reset
	reset()
	return f, modules


class OfflineTest(unittest.TestCase):
	@classmethod
	def setUpClass(cls):
		cls.f, modules = make_frappe()
		cls.saved = {name: sys.modules.get(name) for name in modules}
		sys.modules.update(modules)
		cls._clear_app()
		cls.drop = importlib.import_module("retail_consignor_management.consignment_dropoff")
		cls.install = importlib.import_module("retail_consignor_management.install")
		cls.validation = importlib.import_module("retail_consignor_management.validation")
		cls.applicant = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_applicant.consignor_applicant"
		)
		cls.returns = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_return.consignor_return"
		)
		cls.dropoffs = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_dropoff.consignor_dropoff"
		)
		cls.stock = importlib.import_module("retail_consignor_management.stock")
		cls.pos = importlib.import_module("retail_consignor_management.pos_integration")
		cls.tasks = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.scheduled_tasks"
		)

	@staticmethod
	def _clear_app():
		for name in list(sys.modules):
			if name.startswith("retail_consignor_management."):
				del sys.modules[name]
				# "from retail_consignor_management import x" would find the old module here.
				vars(sys.modules.get("retail_consignor_management") or types.SimpleNamespace()).pop(name.split(".")[1], None)

	@classmethod
	def tearDownClass(cls):
		cls._clear_app()
		for name, module in cls.saved.items():
			if module is None:
				sys.modules.pop(name, None)
			else:
				sys.modules[name] = module

	def setUp(self):
		self.f.reset()
		self.s = self.f.store

	def company(self, name="Test Company", abbr="TST"):
		self.s.add("Company", name=name, abbr=abbr, default_currency="CAD", cost_center=f"Main - {abbr}")
		self.s.add(
			"Account",
			name=f"Current Liabilities - {abbr}",
			account_name="Current Liabilities",
			company=name,
			is_group=1,
			root_type="Liability",
		)
		wh = f"Stores - {abbr}"
		self.s.add("Warehouse", name=f"Retail - {abbr}", warehouse_name="Retail", company=name, is_group=1, disabled=0, lft=1, rgt=100)
		self.s.add("Warehouse", name=wh, warehouse_name="Stores", company=name, is_group=0, disabled=0, lft=2, rgt=3)
		return wh

	def consignment(self, rate=50, stock=0):
		wh = self.company()
		self.s.add("User", name="staff@example.com", user_type="System User")
		self.s.add("Store Consignor", name="artist@example.com", consignor_rate=rate)
		self.s.add("Item", name="SKU-1", product_id="PID-1")
		self.s.add(
			"Consignor Product",
			name="SKU-1",
			product_name="Test Product",
			product_sku="SKU-1",
			item="SKU-1",
			email_id="artist@example.com",
			product_sell_price=40,
			consignor_rate=0,
			approval_status="Approved",
			qty_on_hand=stock,
			quantity_in_stock=stock,
		)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 1
		if stock:
			self.s.move_stock("SKU-1", wh, stock)
		return wh

	def dropoff(self, wh, state="Approved"):
		return self.s.add(
			"Consignor Dropoff",
			consignor="artist@example.com",
			workflow_state=state,
			custom_target_warehouse=wh,
			dropoff_date="2027-02-01",
			items_section=[D(product="SKU-1", quantity=3, estimated_value=120)],
		)

	def adjustment(self, wh, qty=2):
		return self.s.add(
			"Consignor Adjustment",
			responsibility="Consignor",
			consignor="artist@example.com",
			workflow_state="Approved",
			custom_source_warehouse=wh,
			date="2027-02-01",
			products=[D(product_name="SKU-1", quantity=qty)],
		)


class InstallTests(OfflineTest):
	def test_blank_site_install_is_idempotent_and_creates_no_business_data(self):
		self.install.before_install()
		self.install.after_install()
		self.install.after_sync()
		self.install.after_migrate()
		roles = [r.name for r in self.s.find("Role")]
		self.assertEqual(sorted(roles), sorted(self.install.ROLES))
		self.assertEqual(len(self.s.find("Workflow")), 2)
		self.assertEqual(len(self.s.find("Custom DocPerm")), 10)
		for dt in ("Company", "User", "Store Consignor", "Consignor Product", "Account", "Has Role"):
			self.assertEqual(self.s.find(dt), [], dt)
		self.assertEqual(self.s.find("Role", "Consignor")[0].desk_access, 0)
		self.assertEqual(self.f.errors, [])

	def test_records_from_the_future_are_updated_again(self):
		module = "Retail Consignor Management"
		self.s.add("Web Form", name="Form", module=module, is_standard=1, modified=datetime.datetime(2999, 1, 1))
		self.s.add("Web Form", name="Own form", module=module, is_standard=0, modified=datetime.datetime(2999, 1, 1))
		self.s.add("Web Form", name="Other app", module="Website", is_standard=1, modified=datetime.datetime(2999, 1, 1))
		self.s.add("Print Format", name="Older", module=module, standard="Yes", modified=datetime.datetime(2020, 1, 1))
		self.install.allow_overdue_updates()
		modified = {r.name: str(r.modified)[:4] for dt in ("Web Form", "Print Format") for r in self.s.find(dt)}
		self.assertEqual(modified, {"Form": "2000", "Own form": "2999", "Other app": "2999", "Older": "2020"})

	def test_existing_roles_are_preserved(self):
		self.s.add("Role", name="Consignor Manager", desk_access=0)
		self.install.ensure_roles()
		self.assertEqual(self.s.find("Role", "Consignor Manager")[0].desk_access, 0)

	def test_company_created_after_install_gets_clearing_account(self):
		self.company("Test Retail", "TRT")
		company = self.s.find("Company", "Test Retail")[0]
		self.install.on_company_created(company)
		self.install.on_company_created(company)
		accounts = self.s.find("Account", {"account_name": "Consignment Stock Clearing"})
		self.assertEqual(len(accounts), 1)
		self.assertEqual(accounts[0].name, "2220 - Consignment Stock Clearing - TRT")

	def test_clearing_account_number_collision_and_fallback_parent(self):
		self.company()
		self.s.add("Account", name="Other", company="Test Company", account_number="2220")
		parent = self.s.find("Account", "Current Liabilities - TST")[0]
		parent.account_name = "Obligations"
		name, created, _ = self.drop.ensure_clearing_account()
		self.assertTrue(created)
		self.assertEqual(name, "Consignment Stock Clearing - TST")
		self.assertEqual(self.s.find("Account", name)[0].parent_account, parent.name)

	def test_existing_workflow_is_preserved(self):
		self.s.add("Workflow", name="Existing", document_type="Consignor Dropoff")
		self.drop.ensure_workflows()
		self.assertEqual(len(self.s.find("Workflow", {"document_type": "Consignor Dropoff"})), 1)
		self.assertEqual(len(self.s.find("Workflow", {"document_type": "Consignor Adjustment"})), 1)


class ResolutionTests(OfflineTest):
	def test_no_company_gives_clear_error(self):
		self.assertIsNone(self.drop.get_company(required=False))
		with self.assertRaisesRegex(ValidationError, "Consignor Settings"):
			self.drop.get_company()

	def test_company_resolution_order(self):
		self.company("First", "FST")
		self.assertEqual(self.drop.get_company(), "First")
		self.company("Second", "SND")
		self.assertIsNone(self.drop.get_company(required=False))
		self.s.singles[("Global Defaults", "default_company")] = "Second"
		self.assertEqual(self.drop.get_company(), "Second")
		self.f.conf.consignor_company = "First"
		self.assertEqual(self.drop.get_company(), "First")
		self.s.singles[("Consignor Settings", "company")] = "Second"
		self.assertEqual(self.drop.get_company(), "Second")
		self.assertEqual(self.drop.get_company_abbr(), "SND")

	def test_warehouses_are_limited_to_company_and_settings(self):
		wh = self.consignment()
		self.s.singles[("Consignor Settings", "company")] = "Test Company"
		other = self.company("Other", "OTH")
		self.s.add("Warehouse", name="Disabled - TST", company="Test Company", disabled=1, is_group=0)
		self.s.add("Warehouse", name="Group - TST", company="Test Company", disabled=0, is_group=1)
		self.s.add("Warehouse", name="Goods In Transit - TST", company="Test Company", disabled=0, is_group=0, lft=101, rgt=102)
		self.assertEqual(self.drop.get_allowed_warehouses(), [wh])
		self.assertEqual(self.drop.get_default_store_warehouse(), wh)
		self.s.add("Warehouse", name="Second - TST", company="Test Company", disabled=0, is_group=0, lft=6, rgt=7)
		self.assertIsNone(self.drop.get_default_store_warehouse())
		self.s.singles[("Consignor Settings", "default_warehouse")] = "Second - TST"
		self.assertEqual(self.drop.get_default_store_warehouse(), "Second - TST")
		self.s.add("User Permission", user="staff@example.com", allow="Warehouse", for_value=wh, is_default=1)
		self.assertEqual(self.drop.get_default_store_warehouse(), wh)
		self.s.add(
			"Consignor Settings Warehouse",
			parent="Consignor Settings",
			parenttype="Consignor Settings",
			warehouse="Second - TST",
		)
		self.assertEqual(self.drop.get_allowed_warehouses(), ["Second - TST"])
		with self.assertRaises(ValidationError):
			self.drop.build_stock_entry(self.dropoff(other))

	def test_guest_gets_no_default_warehouse(self):
		self.consignment()
		self.f.session.user = "Guest"
		self.assertIsNone(self.drop.get_default_store_warehouse())


class DropoffFixTests(OfflineTest):
	def new_dropoff(self):
		self.consignment()
		doc = self.dropoffs.ConsignorDropoff(
			self.s,
			doctype="Consignor Dropoff",
			consignor="artist@example.com",
			status="Created",
			delivery_date="2027-02-02",
			items_section=[D(product="SKU-1", quantity=1)],
		)
		doc.get_doc_before_save = lambda: None
		doc.is_new = lambda: True
		return doc

	def test_new_dropoff_status_matches_first_workflow_state(self):
		doc = self.new_dropoff()
		self.drop.ensure_workflows()
		doc.validate()
		self.assertEqual((doc.workflow_state, doc.status), ("Created", "Created"))

	def test_new_dropoff_without_workflow_starts_created(self):
		doc = self.new_dropoff()
		doc.validate()
		self.assertEqual(doc.status, "Created")

	def test_approval_fills_in_the_missing_warehouse(self):
		wh = self.consignment()
		doc = self.dropoff(None)
		doc.docstatus = 1
		self.drop.set_default_dropoff_warehouse(doc)
		self.assertIsNone(doc.custom_target_warehouse)
		doc._action = "submit"
		self.drop.set_default_dropoff_warehouse(doc)
		self.assertEqual(doc.custom_target_warehouse, wh)

	def test_only_consignor_managers_approve_returns(self):
		self.drop.ensure_workflows()
		roles = {w.name: {t.allowed for t in w.transitions} for w in self.s.find("Workflow")}
		self.assertEqual(roles["Consignor Dropoff Workflow"], set(self.drop.APPROVER_ROLES) | {"Consignor", "Consignor User"})
		self.assertEqual(roles["Consignor Return Workflow"], {"Consignor Manager", "System Manager"})

	def test_patch_removes_store_roles_from_the_return_workflow(self):
		self.drop.ensure_workflows()
		workflow = self.s.find("Workflow", "Consignor Return Workflow")[0]
		expected = self.drop._workflow_roles(workflow)
		workflow.append("states", {**workflow.states[0], "allow_edit": "Store Associate"})
		workflow.append("transitions", {**workflow.transitions[0], "allowed": "Store Manager"})
		with mock.patch.object(Doc, "save", lambda doc, ignore_permissions=False: None, create=True):
			self.drop.update_workflow_roles()
		self.assertEqual(self.drop._workflow_roles(workflow), expected)

	def test_patch_puts_the_starting_state_first(self):
		self.drop.ensure_workflows()
		workflow = self.s.find("Workflow", "Consignor Return Workflow")[0]
		workflow.states.append(workflow.states.pop(0))  # Approved, Cancelled, Prepared
		saves = []
		with mock.patch.object(Doc, "save", lambda doc, ignore_permissions=False: saves.append(1), create=True):
			self.drop.update_workflow_roles()
		self.assertEqual([(s.state, s.idx) for s in workflow.states], [("Prepared", 1), ("Approved", 2), ("Cancelled", 3)])
		self.assertEqual(saves, [1])

	def test_patch_adds_store_manager_to_existing_workflow_once(self):
		self.drop.ensure_workflows()
		workflow = self.s.find("Workflow", "Consignor Dropoff Workflow")[0]
		total = len(workflow.transitions)
		rows = len(workflow.states)
		workflow.transitions = [t for t in workflow.transitions if t.allowed != "Store Manager"]
		workflow.states = [s for s in workflow.states if s.state != "Created" or s.allow_edit == "Store Associate"]
		saves = []
		save = lambda doc, ignore_permissions=False: saves.append(doc.name)
		with mock.patch.object(Doc, "save", save, create=True):
			self.drop.update_workflow_roles()
			self.drop.update_workflow_roles()
		self.assertEqual((len(workflow.transitions), len(workflow.states)), (total, rows))
		self.assertEqual(saves, ["Consignor Dropoff Workflow"])


class PackagingTests(OfflineTest):
	def test_patches_file_has_both_sections_frappe_requires(self):
		parser = configparser.ConfigParser(allow_no_value=True, delimiters="\n")
		parser.optionxform = str
		parser.read(ROOT / "retail_consignor_management" / "patches.txt")
		self.assertEqual(parser.sections(), ["pre_model_sync", "post_model_sync"])
		for section in parser.sections():
			for path in parser[section]:
				self.assertTrue(callable(importlib.import_module(path).execute))

	def test_sidebar_finds_the_app_doctypes(self):
		sidebar = importlib.import_module("retail_consignor_management.sidebar")
		module = (ROOT / "retail_consignor_management" / "modules.txt").read_text().strip()
		self.s.add("DocType", name="Consignor Dropoff", module=module, istable=0)
		self.assertEqual(sidebar.get_consignor_doctypes(), ["Consignor Dropoff"])


class MenuTests(unittest.TestCase):
	def test_every_portal_page_shows_the_menu(self):
		# Retail Store draws the menu on pages whose context has retail_menu_page.
		portal = (ROOT / "retail_consignor_management" / "portal.py").read_text(encoding="utf-8")
		self.assertIn("context.retail_menu_page = True", portal)
		for page in (ROOT / "retail_consignor_management" / "www").rglob("*.html"):
			text = page.read_text(encoding="utf-8")
			if "consignor_picker" in text:
				self.assertIn("apply_portal_context", page.with_suffix(".py").read_text(encoding="utf-8"), page.name)

	def test_desk_sidebar_lists_every_top_level_doctype(self):
		module = ROOT / "retail_consignor_management" / "retail_consignor_management"
		sidebar = json.loads((module / "sidebar" / "consignment" / "consignment.json").read_text())
		listed = {i["link_to"] for i in sidebar["items"] if i.get("link_type") == "DocType" and i.get("link_to")}
		docs = [json.loads(p.read_text()) for p in (module / "doctype").glob("*/*.json")]
		self.assertEqual(listed, {d["name"] for d in docs if not d.get("istable")})


class MenuEntryTests(OfflineTest):
	def test_menu_entries_by_role(self):
		menu = importlib.import_module("retail_consignor_management.menu")

		def routes(*roles, linked=None):
			with mock.patch.object(menu.frappe, "get_roles", lambda *a: list(roles)), \
				mock.patch.object(menu, "get_store_consignor_for_user", lambda: linked):
				return {i["route"] for i in menu.get_menu_items()}

		manager_only = {"/consignor-transfer", "/consignor-adjustments"}
		self.assertTrue(manager_only <= routes("Consignor Manager"))
		self.assertEqual(manager_only & routes("Store Manager"), {"/consignor-transfer"})
		self.assertFalse({"/consignor-ledger", "/consignor-payout", "/consignor-sales"} & routes("Store Associate"))
		with mock.patch.object(menu.frappe, "has_permission", lambda *a, **k: True):
			self.assertIn("/consignor-applicants", routes("Consignor Manager"))
			self.assertNotIn("/consignor-applicants", routes("Consignor", linked="C-1"))
		with mock.patch.object(menu.frappe, "has_permission", lambda *a, **k: False):
			self.assertNotIn("/consignor-applicants", routes("Store Manager"))
		self.assertIn("/consignor-ledger", routes("Consignor", linked="C-1"))
		self.assertFalse(manager_only & routes("Consignor", linked="C-1"))
		self.assertEqual(routes("Consignor"), set())
		self.assertEqual(routes("HR Manager"), set())
		self.assertNotIn("/label-creator", routes("Consignor", linked="C-1"))
		self.f.installed_apps = ["frappe", "erpnext", "hrms", "retail_store", "retail_labels"]
		self.assertIn("/label-creator", routes("Consignor", linked="C-1"))
		self.assertIn("/label-creator", routes("Consignor Manager"))
		items = []
		with mock.patch.object(menu.frappe, "get_roles", lambda *a: ["Consignor"]), \
			mock.patch.object(menu, "get_store_consignor_for_user", lambda: "C-1"):
			items = menu.get_menu_items()
		titles = [i["title"] for i in items]
		self.assertEqual(titles[titles.index("Products") + 1], "Print labels")


class PageScriptTests(unittest.TestCase):
	@unittest.skipUnless(shutil.which("node"), "node is not installed")
	def test_page_scripts_parse(self):
		app = ROOT / "retail_consignor_management"
		for page in [*(app / "www").rglob("*.html"), *(app / "templates").rglob("*.html")]:
			for script in re.findall(r"<script>(.*?)</script>", page.read_text(encoding="utf-8"), re.S):
				source = re.sub(r"\{\{.*?\}\}", "0", re.sub(r"\{%.*?%\}", "", script, flags=re.S), flags=re.S)
				result = subprocess.run(["node", "--check", "-"], input=source, capture_output=True, text=True)
				self.assertEqual(result.returncode, 0, f"{page.name}: {result.stderr}")
		for path in (
			app / "retail_consignor_management/doctype/consignor_applicant/consignor_applicant.js",
			app / "retail_consignor_management/doctype/store_consignor/store_consignor.js",
			app / "public/js/consignor_portal.js",
		):
			result = subprocess.run(["node", "--check", str(path)], capture_output=True, text=True)
			self.assertEqual(result.returncode, 0, f"{path.name}: {result.stderr}")

	def test_desk_social_links_cover_all_five_fields(self):
		for rel in (
			"retail_consignor_management/retail_consignor_management/doctype/consignor_applicant/consignor_applicant.js",
			"retail_consignor_management/retail_consignor_management/doctype/store_consignor/store_consignor.js",
		):
			js = (ROOT / rel).read_text(encoding="utf-8")
			for field in ("instagram", "website", "etsy", "facebook", "tiktok"):
				self.assertIn(f'["{field}"', js)
			self.assertIn('__("Social")', js)
			self.assertIn("cx-social-open", js)
			self.assertIn(".control-input", js)

	def test_apply_to_consign_link_is_once_in_the_nav_and_on_root_sign_in(self):
		js = (ROOT / "retail_consignor_management/public/js/consignor_portal.js").read_text(encoding="utf-8")
		self.assertIn('path === "/"', js)
		self.assertIn('path === "/login"', js)
		self.assertNotIn('querySelectorAll(".navbar-nav, .nav, .footer-links, .web-footer")', js)
		self.assertIn("alreadyLinked(navbar)", js)

	@unittest.skipUnless(shutil.which("node"), "node is not installed")
	def test_web_form_client_script_validates_every_social_field(self):
		web = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/web_form/consignor_applicant/consignor_applicant.json").read_text()
		)
		script = web["client_script"]
		self.assertIn('[["etsy", "Etsy"], ["facebook", "Facebook"], ["tiktok", "TikTok"]].forEach', script)
		self.assertNotIn('["etsy", "Etsy"], ["facebook", "Facebook"], ["tiktok", "TikTok"].forEach', script)
		start = script.index('[["etsy"')
		end = script.index("var website", start)
		loop = script[start:end]
		source = (
			'const values = {etsy: "bad shop!", facebook: "has space", tiktok: "also bad"};\n'
			"function getv(field) { return values[field] || ''; }\n"
			'let message = "";\n'
			+ loop
			+ "if (!message.includes('Etsy') || !message.includes('Facebook') || !message.includes('TikTok')) {\n"
			"  console.error(message); process.exit(1);\n"
			"}\n"
		)
		result = subprocess.run(["node", "-e", source], capture_output=True, text=True)
		self.assertEqual(result.returncode, 0, result.stderr)

	@unittest.skipUnless(shutil.which("node"), "node is not installed")
	def test_signing_page_clears_the_name_error_on_input(self):
		page = (ROOT / "retail_consignor_management/www/consignor_contract_sign.html").read_text(encoding="utf-8")
		self.assertIn('nameInput.addEventListener("input"', page)
		self.assertIn("Please type your full legal name.", page)
		script = re.search(r"<script>(.*?)</script>", page, re.S).group(1)
		script = re.sub(r"\{\{.*?\}\}", "0", re.sub(r"\{%.*?%\}", "", script, flags=re.S), flags=re.S)
		source = r"""
const listeners = {};
function el(id) {
  return {
    id,
    value: "",
    textContent: "",
    hidden: false,
    disabled: false,
    style: {},
    addEventListener(type, fn) { (listeners[id] ||= []).push([type, fn]); },
    getContext() { return { setTransform() {}, clearRect() {}, beginPath() {}, arc() {}, fill() {}, moveTo() {}, lineTo() {}, stroke() {}, drawImage() {}, fillRect() {} }; },
    getBoundingClientRect() { return { width: 100, height: 40, left: 0, top: 0 }; },
    setPointerCapture() {},
    toDataURL() { return "data:image/png;base64,xx"; },
  };
}
const nodes = {};
global.document = { getElementById(id) { return nodes[id] ||= el(id); } };
global.window = { devicePixelRatio: 1, addEventListener() {}, confirm() { return false; } };
""" + script + r"""
const form = document.getElementById("cs-form");
const name = document.getElementById("cs-name");
const error = document.getElementById("cs-error");
listeners["cs-form"].find(([type]) => type === "submit")[1]({ preventDefault() {} });
if (error.textContent !== "Please type your full legal name.") { console.error("missing name error", error.textContent); process.exit(1); }
name.value = "Ann Artist";
listeners["cs-name"].find(([type]) => type === "input")[1]();
if (error.textContent !== "") { console.error("name error stayed", error.textContent); process.exit(1); }
"""
		result = subprocess.run(["node", "-e", source], capture_output=True, text=True)
		self.assertEqual(result.returncode, 0, result.stderr + result.stdout)


class ProductTests(OfflineTest):
	def test_portal_product_has_every_required_field(self):
		path = "retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		product_class = importlib.import_module(path).ConsignorProduct
		portal = importlib.import_module("retail_consignor_management.portal")
		self.f.user_roles = ["Consignor"]
		self.f.session.user = "artist@example.com"
		self.s.add("Brand", name="Artist")
		self.s.add(
			"Store Consignor", name="artist@example.com", portal_user="artist@example.com",
			prefix="ART", brand_name="Artist", consignor_rate=60,
		)
		name = portal.create_product("Mug", "MUG-1", retail_price="12.50", description="A mug")["name"]
		product = self.s.find("Consignor Product", name)[0]
		product_class.before_insert(product)
		product.is_new = lambda: True
		product_class.validate(product)
		meta = json.loads(ROOT.joinpath(*path.split(".")).with_suffix(".json").read_text())
		missing = [f["fieldname"] for f in meta["fields"] if f.get("reqd") and not product.get(f["fieldname"])]
		self.assertEqual(missing, [])
		self.assertEqual((product.original_price, product.approval_status), (12.5, "Pending Manager Approval"))


class OrderListTests(unittest.TestCase):
	def test_orders_are_expandable_and_escape_names(self):
		folder = ROOT / "retail_consignor_management" / "templates" / "includes"
		for page, name in (("consignor_dropoff", "dropoff_order"), ("consignor_return", "return_order")):
			text = (ROOT / "retail_consignor_management" / "www" / f"{page}.html").read_text(encoding="utf-8")
			self.assertEqual(text.count(f"includes/{name}.html"), 2)
			row = (folder / f"{name}.html").read_text(encoding="utf-8")
			self.assertIn("<summary>", row)
			self.assertRegex(row, r"it\.product_name or .*\| e")


class ReportWithoutSalesTests(unittest.TestCase):
	def test_a_month_with_rent_but_no_sales_can_be_saved(self):
		path = next(ROOT.glob("**/doctype/consignor_sales_report/consignor_sales_report.json"))
		fields = {field["fieldname"]: field for field in json.loads(path.read_text())["fields"]}
		self.assertFalse(fields["summary_of_consignor_sales"].get("reqd"))


class ManagerOnlyTests(OfflineTest):
	def test_returns_and_adjustments_need_a_manager(self):
		portal = importlib.import_module("retail_consignor_management.portal")
		returns = (
			lambda: portal.create_return([]),
			lambda: portal.respond_to_return("RET-1", "approve"),
			lambda: portal.transfer_stock([], "A", "B"),
			lambda: portal.read_order_file("Return"),
		)
		adjustments = (lambda: portal.create_inventory_adjustment([]), lambda: portal.create_inventory_count([]))
		# Store managers make returns and transfers, but only consignor managers adjust stock.
		for role, blocked in (
			("Consignor", returns + adjustments),
			("Store Associate", returns + adjustments),
			("Store Manager", adjustments),
		):
			self.f.user_roles = [role]
			for call in blocked:
				with self.assertRaisesRegex(PermissionError_, "consignor managers"):
					call()

	def test_documents_are_writable_by_consignor_managers_only(self):
		folder = ROOT / "retail_consignor_management" / "retail_consignor_management" / "doctype"
		for name in ("consignor_return", "consignor_adjustment", "consignor_ledger_entry"):
			permissions = json.loads((folder / name / f"{name}.json").read_text())["permissions"]
			writers = {p["role"] for p in permissions if p.get("write") or p.get("create") or p.get("submit")}
			self.assertEqual(writers, {"System Manager", "Consignor Manager"}, name)


class TemplateTests(unittest.TestCase):
	def test_included_templates_exist(self):
		"""Frappe looks templates up from the app folder, so includes need the full path."""
		app = ROOT / "retail_consignor_management"
		for page in [*app.glob("www/**/*.html"), *app.glob("templates/**/*.html")]:
			text = page.read_text()
			self.assertNotIn("ignore missing", text, page.name)
			for path in re.findall(r'{%-?\s*include\s+"([^"]+)"', text):
				self.assertTrue((app / path).is_file(), f"{page.name}: {path}")


class ActivityLedgerTests(OfflineTest):
	def entries(self):
		return [(e.entry_type, e.qty, e.amount) for e in self.s.find("Consignor Ledger Entry")]

	def test_types_match_the_ledger_field(self):
		path = ROOT / "retail_consignor_management/retail_consignor_management/doctype"
		fields = json.loads((path / "consignor_ledger_entry/consignor_ledger_entry.json").read_text())["fields"]
		options = next(f["options"] for f in fields if f["fieldname"] == "entry_type").split("\n")
		self.assertEqual(set(options), set(self.stock.ACTIVITY_LABELS))

	def test_sales_keep_the_number_on_the_receipt(self):
		ledger = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry"
		)
		self.s.add("Consignor Product Sale", name="abc123", sale_receipt_number="10457")
		for doctype, name, number in (
			("POS Invoice", "ACC-PSINV-1", "ACC-PSINV-1"), ("Sales Invoice", "ACC-SINV-1", "ACC-SINV-1"),
			("Consignor Product Sale", "abc123", "10457"), ("Consignor Dropoff", "DROP-1", None),
		):
			entry = Doc(self.s, reference_doctype=doctype, reference_name=name)
			ledger.ConsignorLedgerEntry.before_insert(entry)
			self.assertEqual(entry.invoice_number, number)

	def test_payout_and_its_cancellation_are_recorded(self):
		self.consignment()
		payouts = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		)
		payout = self.s.add("Consignor Payout", consignor="artist@example.com", payout_amount=30,
		                    payment_method="Cheque", payout_date="2026-12-01")
		payouts.ConsignorPayout.create_ledger_entry(payout)
		payouts.ConsignorPayout.create_ledger_entry(payout, cancelled=True)
		self.assertEqual(self.entries(), [("Payout", 0, -30), ("Payout", 0, 30)])
		self.assertEqual(self.s.find("Consignor Ledger Entry")[0].posting_date, "2026-12-01")

	def test_batch_payout_uses_payment_methods_that_payouts_know(self):
		folder = ROOT / "retail_consignor_management/retail_consignor_management/doctype"
		def options(doctype):
			fields = json.loads((folder / doctype / f"{doctype}.json").read_text())["fields"]
			return next(f["options"] for f in fields if f["fieldname"] == "payment_method").split("\n")
		batch = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout"
		)
		for method in options("store_consignor"):
			self.s.add("Store Consignor", name=method, payment_method=method)
			doc = Doc(self.s, consignors=[D(consignor=method), D(consignor=method, payment_method=method)])
			batch.ConsignorBatchPayout.set_payment_methods(doc)
			for row in doc.consignors:
				self.assertIn(row.payment_method, options("consignor_batch_payout_item"))
				self.assertIn(row.payment_method, options("consignor_payout"))
				self.assertEqual(bool(row.payout_as_store_credit), method == "Store Credit")
		self.assertEqual(batch.get_payout_method("EFT"), "Direct Deposit")

	def test_sale_is_owed_to_the_consignor_until_cancelled(self):
		self.consignment(stock=5)
		invoice = Doc(self.s, doctype="POS Invoice", name="POS-1", docstatus=1, posting_date="2026-12-01",
		            items=[D(item_code="SKU-1", qty=2, amount=80)])
		consignor = self.s.find("Store Consignor", "artist@example.com")[0]
		self.pos.on_pos_invoice_submit(invoice)
		self.assertEqual(consignor.account_balance, 40)
		invoice["docstatus"] = 2
		self.pos.on_pos_invoice_cancel(invoice)
		self.assertEqual(consignor.account_balance, 0)
		self.assertEqual(self.entries(), [("Sale", -2, 40), ("Sale", 2, -40)])

	def test_sale_return_takes_back_what_the_sale_gave(self):
		report = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		self.consignment(stock=5)
		consignor = self.s.find("Store Consignor", "artist@example.com")[0]
		product = self.s.find("Consignor Product", "SKU-1")[0]
		product.consignor_rate = 60
		self.pos.on_pos_invoice_submit(Doc(self.s, doctype="POS Invoice", name="POS-1", docstatus=1,
			posting_date="2026-12-01", items=[D(item_code="SKU-1", qty=3, amount=120)]))
		product.consignor_rate = 40
		back = Doc(self.s, doctype="POS Invoice", name="POS-2", docstatus=1, posting_date="2026-12-02",
			is_return=1, return_against="POS-1", items=[D(item_code="SKU-1", qty=-1, amount=-40, net_amount=-36)])
		self.pos.on_pos_invoice_submit(back)
		self.assertEqual(self.entries(), [("Sale", -3, 72), ("Sale Return", 1, -24)])
		self.assertEqual((round(consignor.account_balance, 2), product.qty_on_hand), (48, 3))
		entry = self.s.find("Consignor Ledger Entry")[1]
		self.assertEqual((entry.original_invoice, entry.remarks), ("POS-1", "Sale return of SKU-1 x 1.0"))
		row = D(invoice="POS-2", consignor="artist@example.com", item_code="SKU-1", quantity=-1.0, consignor_rate=40)
		report.add_recorded_shares([row])
		self.assertEqual((row.consignor_share, row.consignor_rate), (-24, 60))
		back["docstatus"] = 2
		self.pos.on_pos_invoice_cancel(back)
		self.assertEqual(self.entries()[2], ("Sale Return", -1, 24))
		self.assertEqual((round(consignor.account_balance, 2), product.qty_on_hand), (72, 2))

	def test_store_pays_for_lost_and_damaged_products(self):
		self.consignment(rate=60, stock=9)
		portal = importlib.import_module("retail_consignor_management.portal")
		self.f.user_roles = ["Consignor Manager"]
		product, consignor = self.s.find("Consignor Product")[0], self.s.find("Store Consignor")[0]

		def adjust(qty, reason):
			portal.create_inventory_adjustment([{"product": "SKU-1", "qty_delta": qty}], "Note", reason=reason)

		with mock.patch.object(portal, "require_consignor_user", lambda: "artist@example.com"):
			adjust(-2, "Lost")
			product.product_sell_price = 50  # later price changes don't touch what was paid
			adjust(-1, "Damage")
			adjust(-1, "Correction")
			portal.create_inventory_count([{"product": "SKU-1", "counted": 4}], pay_missing="0")
			portal.create_inventory_count([{"product": "SKU-1", "counted": 3}])
			self.assertEqual([e[2] for e in self.entries()], [48, 30, 0, 0, 30])
			self.assertEqual((consignor.account_balance, product.qty_on_hand), (108, 3))
			adjust(1, "Found")
			self.assertEqual(self.entries()[-1], ("Lost", 1, -27))
			with self.assertRaisesRegex(ValidationError, "found again"):
				adjust(4, "Found")
			product.qty_on_hand = 4  # Frappe rolls back the refused request
			adjust(3, "Found")
			self.assertEqual((round(consignor.account_balance, 2), product.qty_on_hand), (0, 7))
			for qty, reason in ((1, "Lost"), (-1, "Found"), (1, "Because")):
				with self.assertRaises(ValidationError):
					adjust(qty, reason)
			product.product_sell_price = 0
			with self.assertRaisesRegex(ValidationError, "no price"):
				adjust(-1, "Lost")

	def test_inventory_count_sets_stock_and_is_always_recorded(self):
		self.consignment(stock=5)
		portal = importlib.import_module("retail_consignor_management.portal")
		self.f.user_roles = ["Consignor Manager"]
		product = self.s.find("Consignor Product", "SKU-1")[0]
		with mock.patch.object(portal, "require_consignor_user", lambda: "artist@example.com"):
			portal.create_inventory_count([{"product": "SKU-1", "counted": "3"}])
			portal.create_inventory_count([{"product": "SKU-1", "counted": "3"}])
			self.assertEqual(product.qty_on_hand, 3)
			self.assertEqual(self.entries(), [("Inventory Count", -2, 40), ("Inventory Count", 0, 0)])
			for bad in ("", None, "-1", "1.5"):
				with self.assertRaises(Exception):
					portal.create_inventory_count([{"product": "SKU-1", "counted": bad}])
			portal.create_inventory_count([{"product": "SKU-1", "counted": 0}])
			self.assertEqual(product.qty_on_hand, 0)


class ScriptTests(unittest.TestCase):
	def test_scripts_call_methods_that_exist(self):
		"""The app was renamed once, and a call with the old name only fails when someone presses the button."""
		app = ROOT / "retail_consignor_management"
		called = set()
		for path in [*app.rglob("*.js"), *app.rglob("*.html")]:
			text = path.read_text(encoding="utf-8")
			for name in re.findall(r"(?:/api/method/|method:\s*[\"'])((?:\w+\.){2,}\w+)(?=[\"'?])", text):
				if not name.startswith("frappe."):
					called.add((path.name, name))
		self.assertTrue(called)
		for script, name in sorted(called):
			module, function = name.rsplit(".", 1)
			source = ROOT / (module.replace(".", "/") + ".py")
			self.assertTrue(source.is_file(), f"{script} calls {name}")
			self.assertRegex(source.read_text(encoding="utf-8"), rf"@frappe\.whitelist[^\n]*\n(?:@[^\n]*\n)*def {function}\(", script)


class ActivityLinkTests(OfflineTest):
	def link(self, doctype, **values):
		return self.stock.get_activity_link(D(name="CLE-1", reference_doctype=doctype, reference_name="X 1"), **values)

	def test_every_activity_opens_a_portal_page_that_exists(self):
		hooks = importlib.import_module("retail_consignor_management.hooks")
		routes = {r["from_route"]: r["to_route"] for r in hooks.website_route_rules}
		page = (ROOT / "retail_consignor_management/www/consignor_ledger.html").read_text(encoding="utf-8")
		for doctype in ("Consignor Dropoff", "Consignor Return", "Consignor Adjustment", "Consignor Payout",
		                "Consignor Product", "POS Invoice", "Sales Invoice", "Consignor Product Sale"):
			route = self.link(doctype).split("?")[0]
			self.assertTrue((ROOT / "retail_consignor_management/www" / f"{routes[route]}.html").is_file(), doctype)
			self.assertIn(f'"{doctype}"', page)
		self.assertEqual(self.link("POS Invoice", consignor="a@b.c"), "/consignor-sales?invoice=X+1&consignor=a%40b.c")
		self.assertIsNone(self.link("Customer"))

	def test_return_link_opens_returns_made_in_the_portal_and_in_desk(self):
		get_returns = importlib.import_module("retail_consignor_management.www.consignor_return").get_returns
		self.consignment(stock=5)
		me = "artist@example.com"
		self.s.add("Consignor Return", name="RET-1", consignor=me, status="Approved", modified="1")
		self.s.add("Consignor Adjustment", name="CON-RE-1", consignor=me, consignor_return="RET-1", modified="2")
		self.s.add("Consignor Adjustment", name="CON-RE-2", consignor=me, status="Approved", date="2026-12-28",
		           comments="<p>Unsold</p>", modified="3")
		self.s.add("Consignor Adjustment", name="CON-RE-3", consignor="other@example.com", modified="4")
		self.s.add("Consignor Dropoff Products", parent="CON-RE-2", parenttype="Consignor Adjustment",
		           product_name="SKU-1", quantity=1)
		names = lambda name=None: [r.name for r in get_returns(me, name)]
		self.assertEqual(names(), ["CON-RE-2", "RET-1"])
		self.assertEqual((names("CON-RE-1"), names("CON-RE-2"), names("CON-RE-3")), (["RET-1"], ["CON-RE-2"], []))
		made_in_desk = get_returns(me, "CON-RE-2")[0]
		self.assertEqual((made_in_desk.return_date, made_in_desk.line_items[0]["product"], made_in_desk.line_items[0]["qty"]),
		                 ("2026-12-28", "SKU-1", 1))


class EmailThreadTests(OfflineTest):
	def test_consignor_sees_only_their_own_emails(self):
		module = importlib.import_module("retail_consignor_management.email_thread")

		def email(name, **values):
			return D({"name": name, "reference_doctype": "Store Consignor", "sender": "store@example.com",
			          "recipients": "Artist <Artist@example.com>", "content": "Hi", **values})

		emails = [
			email("SENT", content="<style>x{}</style><p>Hello &lt;you&gt;</p><p>Bye<img src='http://t'></p>"),
			email("RECEIVED", sender="artist@example.com", recipients="store@example.com"),
			email("STAFF", recipients="other@example.com", cc="notartist@example.com"),
			email("SPAM", email_status="Spam"),
			email("LATER", delivery_status="Scheduled"),
			email("OTHER-RECORD", reference_doctype="Customer"),
			email("LINKED", reference_doctype="Customer"),
		]
		rows = lambda doctype, **kw: emails if doctype == "Communication" else ["LINKED"]
		with mock.patch.object(self.f, "get_all", rows):
			own = module.get_email_thread("artist@example.com", "artist@example.com")
			everything = module.get_email_thread("artist@example.com")
			nobody = module.get_email_thread("artist@example.com", "")
		self.assertEqual([m.name for m in own], ["SENT", "RECEIVED", "LINKED"])
		self.assertEqual([m.name for m in everything], ["SENT", "RECEIVED", "STAFF", "LINKED"])
		self.assertEqual(nobody, [])
		self.assertEqual(own[0].body, "Hello <you>\nBye")


class ProductApprovalTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.product = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		)

	def product_with(self, changed, **values):
		doc = self.s.add("Consignor Product", **{"approval_status": "Approved", **values})
		doc.is_new = lambda: False
		doc.has_value_changed = lambda field: field in changed
		doc.meta = D(get_label=lambda field: field)
		return doc

	def test_consignor_cannot_approve_or_change_stock(self):
		check = self.product.check_manager_changes
		self.f.user_roles = ["Consignor"]
		for field in ("approval_status", "qty_on_hand", "email_id"):
			with self.assertRaises(PermissionError_):
				check(self.product_with([field]))
		repriced = self.product_with(["sale_price"])
		check(repriced)
		self.assertEqual(repriced.approval_status, "Pending Manager Approval")
		new = self.product_with([], qty_on_hand=50, use_manual_pricing=1, email_id="artist@example.com")
		new.is_new = lambda: True
		check(new)
		self.assertEqual(
			(new.approval_status, new.qty_on_hand, new.use_manual_pricing, new.email_id),
			("Pending Manager Approval", 0, 0, "artist@example.com"),
		)
		self.f.user_roles = ["Consignor Manager"]
		check(self.product_with(["approval_status", "qty_on_hand"]))


class StoreCreditTests(OfflineTest):
	"""The balance is held by the Retail Store app, here replaced by a small stand-in."""

	def setUp(self):
		super().setUp()
		self.credit = importlib.import_module("retail_consignor_management.store_credit")
		self.payouts = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		)
		self.s.singles[("Selling Settings", "customer_group")] = "Individual"
		self.s.singles[("Selling Settings", "territory")] = "Canada"
		self.f.get_single = lambda dt: D(enable_store_credit=1, store_credit_bonus_percent=10)
		self.s.add("Store Consignor", name="CONS-1", brand_name="Fern", email_id="fern@example.com",
		           customer=None, account_balance=100, store_credit=0)
		self.consignor = self.s.find("Store Consignor", "CONS-1")[0]

		def get_balance(customer, company=None):
			return sum(e.amount for e in self.s.find("Store Credit Entry", {"customer": customer}))

		def add_credit(customer, amount, company=None, **values):
			if get_balance(customer) + amount < 0:
				self.f.throw("Not enough store credit")
			doc = self.s.add("Store Credit Entry", customer=customer, amount=amount, docstatus=1,
			                 entry_type="Added" if amount > 0 else "Removed", company="C", **values)
			self.credit.on_credit_entry(doc)
			return doc.name

		retail = types.ModuleType("retail_store")
		retail.store_credit = types.SimpleNamespace(
			add_credit=add_credit, get_balance=get_balance,
			is_walk_in_customer=lambda name: name == "Walk-in",
		)
		patcher = mock.patch.dict(sys.modules, {"retail_store": retail})
		patcher.start()
		self.addCleanup(patcher.stop)

	def payout(self, amount=30, method="Store Credit", **values):
		doc = self.s.add("Consignor Payout", consignor="CONS-1", payout_amount=amount,
		                 payment_method=method, payout_date="2026-12-01", **values)
		P = self.payouts.ConsignorPayout
		for method in ("calculate_store_credit", "create_ledger_entry"):
			object.__setattr__(doc, method, types.MethodType(getattr(P, method), doc))
		P.validate(doc)
		P.on_submit(doc)
		return doc

	def test_payout_with_bonus_goes_to_a_new_customer_and_can_be_cancelled(self):
		doc = self.payout()
		self.assertEqual(self.s.find("Customer")[0].customer_name, "Fern")
		self.assertEqual(self.consignor.customer, self.s.find("Customer")[0].name)
		self.assertEqual((self.consignor.store_credit, self.consignor.account_balance), (33, 70))
		self.payouts.ConsignorPayout.on_cancel(doc)
		self.assertEqual((self.consignor.store_credit, self.consignor.account_balance), (0, 100))
		self.assertIn("Store Credit Entry", doc.ignore_linked_doctypes)
		self.assertEqual([u.label for u in self.uses()], ["Payout", "Payout cancelled"])

	def uses(self):
		self.s.add("DocType", name="Store Credit Entry")
		return self.credit.get_uses(self.consignor.customer)

	def test_payout_cannot_be_cancelled_after_the_credit_is_spent(self):
		doc = self.payout()
		sys.modules["retail_store"].store_credit.add_credit(self.consignor.customer, -10)
		self.assertEqual(self.consignor.store_credit, 23)
		with self.assertRaisesRegex(ValidationError, "Not enough"):
			self.payouts.ConsignorPayout.on_cancel(doc)

	def ledger(self):
		return [(e.entry_type, e.amount) for e in self.s.find("Consignor Ledger Entry")]

	def test_only_the_store_credit_part_gets_the_bonus(self):
		doc = self.payout(33.33, "e-Transfer", store_credit_percent=40)
		self.assertEqual((doc.payment_method, doc.payout_as_store_credit), ("e-Transfer", 0))
		self.assertEqual((doc.store_credit_amount, doc.money_amount, doc.store_credit_bonus), (13.33, 20, 1.33))
		self.assertEqual((self.consignor.store_credit, round(self.consignor.account_balance, 2)), (14.66, 66.67))
		self.assertEqual(self.ledger(), [("Payout", -20), ("Store Credit", -13.33)])
		self.payouts.ConsignorPayout.on_cancel(doc)
		self.assertEqual((round(self.consignor.store_credit, 2), round(self.consignor.account_balance, 2)), (0, 100))
		self.assertEqual(self.ledger()[2:], [("Payout", 20), ("Store Credit", 13.33)])

	def test_split_payout_cannot_be_cancelled_after_the_credit_is_spent(self):
		doc = self.payout(50, "Cash", store_credit_percent=50)
		sys.modules["retail_store"].store_credit.add_credit(self.consignor.customer, -10)
		with self.assertRaisesRegex(ValidationError, "Not enough"):
			self.payouts.ConsignorPayout.on_cancel(doc)

	def test_store_credit_choice(self):
		def choice(**values):
			doc = Doc(self.s, **{"payment_method": "Cheque", "payout_as_store_credit": 0, **values})
			self.credit.set_choice(doc)
			return doc.payment_method, doc.store_credit_percent, doc.payout_as_store_credit
		self.assertEqual(choice(), ("Cheque", 0, 0))
		self.assertEqual(choice(store_credit_percent=25), ("Cheque", 25, 0))
		for every in ({"store_credit_percent": 100}, {"payout_as_store_credit": 1}, {"payment_method": "Store Credit"}):
			self.assertEqual(choice(**every), ("Store Credit", 100, 1))
		for wrong in ({"store_credit_percent": 101}, {"store_credit_percent": -1},
		              {"payment_method": "Store Credit", "store_credit_percent": 40}):
			with self.assertRaises(ValidationError):
				choice(**wrong)

	def test_split_needs_store_credit_payouts_turned_on(self):
		self.f.get_single = lambda dt: D(enable_store_credit=0, store_credit_bonus_percent=10)
		with self.assertRaisesRegex(ValidationError, "not enabled"):
			self.payout(30, "Cash", store_credit_percent=50)
		self.payout(30, "Cash")

	def test_bank_files_hold_only_the_money(self):
		self.s.add("Consignor Payout", name="A", consignor_name="Ash", payment_method="e-Transfer", payout_amount=100,
		           payout_as_store_credit=0, store_credit_amount=40)
		self.s.add("Consignor Payout", name="B", consignor_name="Birch", payment_method="e-Transfer", payout_amount=70)  # from before
		export = importlib.import_module("retail_consignor_management.payout_export")
		self.assertEqual([r.money for r in export.load_payouts(["A", "B"], submitted_only=False)], [60, 70])

	def test_batch_uses_the_consignors_own_part(self):
		batch = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout"
		)
		self.s.singles[("Consignor Settings", "enable_store_credit")] = 1
		self.consignor.update(payment_method="EFT", store_credit_percent=40)
		doc = Doc(self.s, consignors=[
			D(consignor="CONS-1", payout_amount=100),
			D(consignor="CONS-1", payout_amount=50, payment_method="Cash"),
			D(consignor="CONS-1", payout_amount=10, payment_method="Store Credit"),
		])
		batch.ConsignorBatchPayout.set_payment_methods(doc)
		batch.ConsignorBatchPayout.calculate_totals(doc)
		self.assertEqual([(r.payment_method, r.store_credit_percent) for r in doc.consignors],
		                 [("Direct Deposit", 40), ("Cash", 0), ("Store Credit", 100)])
		self.assertEqual((doc.total_cash_payout, doc.total_store_credit, doc.total_bonus_amount, doc.total_payout_amount), (110, 50, 5, 160))
		self.s.singles[("Consignor Settings", "enable_store_credit")] = 0
		self.assertEqual(batch.get_own_choice("CONS-1").store_credit_percent, 0)

	def test_customer_with_the_same_email_is_used_unless_it_is_shared(self):
		self.s.add("Customer", name="Fern K", email_id="fern@example.com", disabled=0)
		self.assertEqual(self.credit.ensure_customer("CONS-1"), "Fern K")
		self.s.add("Store Consignor", name="CONS-2", brand_name="Moss", email_id="fern@example.com")
		self.assertNotEqual(self.credit.ensure_customer("CONS-2"), "Fern K")
		self.s.add("Customer", name="Walk-in", email_id="till@example.com", disabled=0)
		self.s.add("Store Consignor", name="CONS-3", brand_name="Oak", email_id="till@example.com")
		self.assertNotEqual(self.credit.ensure_customer("CONS-3"), "Walk-in")

	def test_old_credit_moves_once(self):
		self.consignor.store_credit = 12.5
		customer = self.credit.ensure_customer("CONS-1")
		self.credit.ensure_customer("CONS-1")
		self.assertEqual([e.amount for e in self.s.find("Store Credit Entry", {"customer": customer})], [12.5])
		self.assertEqual(self.consignor.store_credit, 12.5)

	def save(self, before, **values):
		doc = Doc(self.s, name="CONS-1", _before=before and D(before), **values)
		object.__setattr__(doc, "is_new", lambda: before is None)
		self.credit.set_balance_field(doc)
		return doc

	def test_balance_cannot_be_typed(self):
		self.assertEqual(self.save(dict(customer=None, store_credit=5), customer=None, store_credit=500).store_credit, 5)
		self.assertEqual(self.save(None, customer=None, store_credit=500).store_credit, 0)
		self.assertEqual(self.save(dict(customer="A", store_credit=5), customer="A", store_credit=500).store_credit, 0)
		self.assertEqual(self.save(dict(customer="A", store_credit=5), customer=None, store_credit=5).store_credit, 0)

	def test_linking_a_customer_by_hand(self):
		with self.assertRaisesRegex(ValidationError, "walk-in"):
			self.save(dict(customer=None, store_credit=0), customer="Walk-in")
		self.s.add("Store Consignor", name="CONS-2", customer="Taken")
		with self.assertRaisesRegex(ValidationError, "already belongs"):
			self.save(dict(customer=None, store_credit=0), customer="Taken")
		self.consignor.store_credit = 8
		doc = self.save(dict(customer=None, store_credit=8), customer="Own")
		self.consignor.customer = "Own"
		self.credit.after_consignor_saved(doc)
		self.assertEqual((doc.store_credit, self.consignor.store_credit), (8, 8))


class StoreConsignorFieldTests(OfflineTest):
	def test_consignor_can_change_contact_details_only(self):
		path = "retail_consignor_management.retail_consignor_management.doctype.store_consignor.store_consignor"
		module = importlib.import_module(path)
		folder = ROOT / "retail_consignor_management/retail_consignor_management/doctype/store_consignor"
		fields = [D(f) for f in json.loads((folder / "store_consignor.json").read_text())["fields"]]
		self.assertFalse(module.CONSIGNOR_FIELDS - {f.fieldname for f in fields})

		def check(changed):
			doc = D(meta=D(fields=fields), rented_spaces=[D(space="Shelf", monthly_amount=30)])
			# Read from the database again, so the same rows are other objects.
			doc.get_doc_before_save = lambda: D(rented_spaces=[D(space="Shelf", monthly_amount=30 if changed != "rented_spaces" else 60)])
			doc.is_new = lambda: False
			doc.has_value_changed = lambda field: field == changed
			module.check_manager_fields(doc)

		self.f.get_meta = lambda doctype: D(fields=[D(fieldname="space"), D(fieldname="monthly_amount")])
		self.f.user_roles = ["Consignor"]
		check("phone_number")
		for field in ("rent_plan", "rented_spaces", "account_balance", "store_credit", "customer", "consignor_rate", "portal_user", "contract_status", "enabled"):
			with self.assertRaises(PermissionError_):
				check(field)
		self.f.user_roles = ["Consignor Manager"]
		check("account_balance")


class RentTests(OfflineTest):
	"""Today is 2027-02-01."""

	SETTINGS = dict(charge_rent=1, rent_per_location=25, rent_trial_days=90, rent_period_months=3, rent_gst_percent=0)

	def setUp(self):
		super().setUp()
		self.rent = importlib.import_module("retail_consignor_management.rent")
		self.fees = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_fee.consignor_fee"
		)
		self.settings = D(self.SETTINGS)
		self.f.get_single = lambda dt: self.settings
		self.f.get_traceback = lambda: "traceback"
		self.f.db.commit = self.f.db.rollback = lambda: None
		self.f.utils.nowdate = lambda: "2027-02-01"
		self.f._dict = D
		self.set_today("2027-02-01")
		Fee = self.fees.ConsignorFee

		def submit(doc):
			if doc.doctype != "Consignor Fee":
				return original(doc)
			Fee.validate(doc)
			doc.docstatus = 1
			Fee.on_submit(doc)

		original = Doc.submit
		for name in ("set_totals", "create_ledger_entry", "get_description"):
			patch = mock.patch.object(Doc, name, getattr(Fee, name), create=True)
			patch.start()
			self.addCleanup(patch.stop)
		patch = mock.patch.object(Doc, "submit", submit)
		patch.start()
		self.addCleanup(patch.stop)

	def set_today(self, date):
		for module in (self.rent, self.stock):
			patch = mock.patch.object(module, "nowdate", lambda: date)
			patch.start()
			self.addCleanup(patch.stop)

	def add(self, name="CONS-1", **values):
		return self.s.add("Store Consignor", **{"name": name, "brand_name": name, "enabled": 1, "account_balance": 0,
		                  "contract_start_date": "2026-11-03", "locations": [D(location="West"), D(location="South")], **values})

	def charges(self):
		return [(f.consignor, str(f.period_start), str(f.period_end), f.total_amount) for f in self.s.find("Consignor Fee")]

	def test_starting_values_match_the_settings_page(self):
		folder = ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_settings"
		fields = {f["fieldname"]: f for f in json.loads((folder / "consignor_settings.json").read_text())["fields"]}
		self.assertEqual({k: int(fields[k]["default"]) for k in self.rent.STARTING_VALUES}, self.rent.STARTING_VALUES)
		self.assertEqual(fields["charge_rent"]["default"], "0")

	def test_migrate_fills_missing_settings_and_keeps_saved_ones(self):
		self.rent.set_starting_values()
		self.assertEqual(self.s.singles, {})  # or Frappe would stop using the other defaults
		self.s.singles[("Consignor Settings", "company")] = "C"
		self.s.singles[("Consignor Settings", "rent_per_location")] = 0
		self.rent.set_starting_values()
		self.assertEqual(self.s.singles[("Consignor Settings", "rent_per_location")], 0)
		self.assertEqual(self.s.singles[("Consignor Settings", "rent_period_months")], 1)
		self.assertNotIn(("Consignor Settings", "charge_rent"), self.s.singles)

	def test_nothing_is_charged_while_rent_is_off(self):
		self.settings.charge_rent = 0
		consignor = self.add(rent_next_date="2027-02-01")
		self.rent.charge_rent()
		self.assertEqual((self.charges(), consignor.account_balance), ([], 0))

	def test_first_charge_after_the_trial_and_only_once(self):
		consignor = self.add(account_balance=200)  # 2026-11-03 + 90 days = 2027-02-01
		self.rent.charge_rent()
		self.rent.charge_rent()
		self.assertEqual(self.charges(), [("CONS-1", "2027-02-01", "2027-04-30", 150)])
		self.assertEqual(consignor.account_balance, 50)
		self.assertEqual(str(consignor.rent_next_date), "2027-05-01")
		entry = self.s.find("Consignor Ledger Entry")[0]
		self.assertEqual((entry.entry_type, entry.qty, entry.amount), ("Fee", 0, -150))
		self.assertEqual(self.f.errors, [])

	def test_low_balance_goes_below_zero_and_cancelling_gives_it_back(self):
		consignor = self.add(account_balance=10)
		self.rent.charge_rent()
		self.assertEqual(consignor.account_balance, -140)
		self.assertIn("-$140.00", self.f.messages[-1])
		fee = self.s.find("Consignor Fee")[0]
		fee.docstatus = 2
		self.fees.ConsignorFee.on_cancel(fee)
		self.assertEqual(consignor.account_balance, 10)
		self.assertEqual([e.amount for e in self.s.find("Consignor Ledger Entry")], [-150, 150])
		self.assertTrue(self.s.find("Consignor Ledger Entry")[1].remarks.startswith("Cancelled:"))
		self.rent.charge_rent()  # a fee that was given back is not charged again
		self.assertEqual(len(self.charges()), 1)

	def test_turning_rent_on_never_charges_a_period_that_started(self):
		old = self.add(contract_start_date="2022-01-10")
		passed = self.add("CONS-2", rent_next_date="2026-12-15")
		later = self.add("CONS-3", rent_next_date="2027-08-01")
		self.rent.start_charging(self.settings)
		self.rent.charge_rent()
		self.assertEqual(self.charges(), [])
		self.assertEqual([str(c.rent_next_date) for c in (old, passed, later)], ["2027-04-10", "2027-03-15", "2027-08-01"])

	def test_periods_that_ended_while_the_scheduler_was_off_are_not_charged(self):
		consignor = self.add(rent_next_date="2026-06-15")
		self.rent.charge_rent()
		self.assertEqual(self.charges(), [("CONS-1", "2026-12-15", "2027-03-14", 150)])
		self.assertEqual(str(consignor.rent_next_date), "2027-03-15")

	def test_who_is_not_charged_and_changing_it_later_does_not_charge_the_past(self):
		none = self.add(rent_plan="No rent", rent_next_date="2027-02-01")
		for number, values in enumerate(({"enabled": 0}, {"contract_status": "Terminated"}, {"contract_end_date": "2027-01-31"})):
			self.add(f"OTHER-{number}", rent_next_date="2027-02-01", **values)
		self.rent.charge_rent()
		none.rent_plan = "Standard rent"
		self.rent.charge_rent()
		self.assertEqual(self.charges(), [])
		self.assertEqual(str(none.rent_next_date), "2027-05-01")

	def test_own_amount_and_rented_spaces(self):
		self.add(rent_plan="Own amount", rent_monthly_amount=40, rented_spaces=[
			D(space="Shelf", monthly_amount=30),
			D(space="Wall", monthly_amount=10, to_date="2027-03-01"),
			D(space="Window", monthly_amount=99, from_date="2027-05-01"),
		])
		self.rent.charge_rent()
		fee = self.s.find("Consignor Fee")[0]
		self.assertEqual([(r.description, r.qty, r.amount) for r in fee["items"]], [("Rent", 3, 120), ("Shelf", 3, 90), ("Wall", 2, 20)])
		self.assertEqual((fee.net_amount, fee.gst_amount, fee.total_amount), (230, 0, 230))

	def test_same_days_are_not_charged_twice(self):
		self.add()
		manual = Doc(self.s, doctype="Consignor Fee", consignor="CONS-1", fee_type="Rent", posting_date="2027-02-01",
		             period_start="2027-02-01", period_end="2027-04-30", gst_percent=0,
		             items=[D(description="Rent", qty=3, rate=50)])
		manual.insert()
		manual.submit()
		self.rent.charge_rent()
		self.assertEqual(len(self.charges()), 1)
		again = Doc(self.s, **{**manual, "name": None, "docstatus": 0})
		again.insert()
		with self.assertRaisesRegex(ValidationError, "already charges rent"):
			again.submit()

	def test_one_problem_does_not_stop_the_other_consignors(self):
		self.add(contract_start_date="not a date")
		self.add("CONS-2")
		self.rent.charge_rent()
		self.assertEqual([c[0] for c in self.charges()], ["CONS-2"])
		self.assertEqual(len(self.f.errors), 1)

	def test_month_ends_leave_no_gap(self):
		self.assertEqual(str(self.rent.get_period_end("2027-01-31", 1)), "2027-02-27")
		self.assertEqual(str(self.rent.roll_forward("2026-01-31", 3, "2027-05-01")), "2027-07-31")

	def test_preview_changes_nothing_and_is_for_managers(self):
		self.settings.charge_rent = 0
		consignor = self.add()
		self.add("CONS-2", rent_plan="No rent")
		self.add("CONS-3", locations=[])
		rows = self.rent.preview_rent()
		self.assertEqual([r["consignor"] for r in rows if r.get("missing_locations")], ["CONS-3"])
		rows = [r for r in rows if not r.get("missing_locations")]
		self.assertEqual([(r["consignor"], r["date"], r["total"]) for r in rows], [("CONS-1", "2027-02-01", 150)])
		self.assertIsNone(consignor.rent_next_date)
		self.f.user_roles = ["Store Manager"]
		with self.assertRaises(PermissionError_):
			self.rent.preview_rent()

	def test_next_rent_date_cannot_be_moved_into_the_past(self):
		doc = D(rent_next_date="2027-01-31", has_value_changed=lambda field: True)
		with self.assertRaisesRegex(ValidationError, "past"):
			self.rent.validate_consignor_rent(doc)
		doc.has_value_changed = lambda field: False
		self.rent.validate_consignor_rent(doc)

	def test_payout_shows_only_fees_after_the_previous_payout(self):
		self.s.add("Consignor Payout", name="PAY-1", consignor="CONS-1", docstatus=1)
		for creation, kind, amount, ref in ((1, "Fee", -50, "F1"), (2, "Payout", -20, "PAY-1"), (3, "Fee", -30, "F2"), (4, "Fee", 10, "F3")):
			self.s.add("Consignor Ledger Entry", consignor="CONS-1", creation=creation, entry_type=kind, amount=amount, reference_name=ref)
		self.assertEqual(self.fees.get_fees_since_last_payout("CONS-1", "PAY-2"), 20)
		self.assertEqual(self.fees.get_fees_since_last_payout("CONS-1", "PAY-1"), 70)

	def test_monthly_report_lists_fees_and_reversals_beside_the_share_of_sales(self):
		self.add()
		for amount in (-150, -21, 21):
			self.stock.create_ledger_entry("CONS-1", "Fee", amount=amount, remarks="Rent")
		with mock.patch.object(self.rent.frappe, "get_all", lambda *args, **kwargs: self.s.find("Consignor Ledger Entry")):
			fees = self.rent.get_month_fees("CONS-1", "2027-02-01", "2027-02-28")
		report = Doc(self.s, total_payment_to_consignor=100)

		def totals():
			return (report.total_fees, report.carried_from_before, report.total_after_fees, report.carried_forward)

		self.rent.set_report_fees(report, fees)
		self.assertEqual([f.amount for f in report.fees], [150, 21, -21])
		self.assertEqual(totals(), (150, 0, 0, 50))  # more rent than sales is carried forward
		self.rent.set_report_fees(report, [], carried=50)
		self.assertEqual((report.total_payment_to_consignor, *totals()), (100, 0, 50, 50, 0))
		downloads = importlib.import_module("retail_consignor_management.downloads")
		self.assertEqual([row[1] for row in downloads.get_rent_rows(report)], [0, 50, 50])
		self.rent.set_report_fees(report, [])
		self.assertEqual((totals(), downloads.get_rent_rows(report)), ((0, 0, 100, 0), []))

	def test_carried_amount_counts_only_money_owed_by_the_consignor(self):
		for date, kind, amount in (("2027-01-01", "Fee", -150), ("2027-01-05", "Sale", 40), ("2027-01-06", "Drop-off", 900), ("2027-02-01", "Sale", 500)):
			self.s.add("Consignor Ledger Entry", consignor="CONS-1", posting_date=date, entry_type=kind, amount=amount)
		self.assertEqual(self.rent.get_carried_amount("CONS-1", "2027-02-01"), 110)
		self.assertEqual(self.rent.get_carried_amount("CONS-1", "2027-03-01"), 0)

	def test_gst_is_added_only_when_it_is_set(self):
		self.settings.rent_gst_percent = 5
		self.add()
		self.rent.charge_rent()
		self.assertEqual(self.charges()[0][3], 157.5)

	def test_monthly_deduction(self):
		self.settings.rent_period_months = 1
		self.add()
		self.rent.charge_rent()
		self.assertEqual(self.charges(), [("CONS-1", "2027-02-01", "2027-02-28", 50)])

	def test_fees_page_shows_the_charge_and_the_next_one(self):
		from jinja2 import DictLoader, Environment

		page = (ROOT / "retail_consignor_management/www/consignor_fees.html").read_text()
		page = re.sub(r"{%[^%]*(extends|include)[^%]*%}", "", page)
		self.add(rented_spaces=[D(space="Shelf <b>", monthly_amount=30)])
		self.rent.charge_rent()
		fee = self.s.find("Consignor Fee")[0]
		text = Environment(loader=DictLoader({"page": page})).get_template("page").render(
			can_see_ledger=True, consignor_name="C1", fees=[fee], next_charge=self.rent.get_next_charge(self.s.find("Store Consignor")[0], self.settings),
			get_line_label=self.rent.get_line_label, store_name="Crafted", store_gst_number="123",
			frappe=D(utils=D(formatdate=lambda value, fmt=None: str(value))),
		)
		for part in ("$240.00", "2027-05-01", "Shelf &lt;b&gt;", "Rent, West", "Rent, South", "2027-07-31"):
			self.assertIn(part, text)
		self.assertNotIn("GST", text)


class LocationTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.locations = importlib.import_module("retail_consignor_management.locations")
		self.wh = self.company()
		self.s.add("Warehouse", name="South - TST", warehouse_name="South", company="Test Company", is_group=0, disabled=0, lft=4, rgt=5)
		self.s.add("Warehouse", name="Transit - TST", warehouse_name="Transit", company="Test Company", is_group=0, disabled=0, lft=101, rgt=102)

	def chosen(self, doc):
		return [(row.location, row.location_name) for row in doc.locations]

	def test_ticked_names_become_locations_and_unknown_names_are_left_for_staff(self):
		self.assertEqual(self.locations.get_location_names(), ["Stores", "South"])
		doc = Doc(self.s, location_choices="south\nSomewhere, Transit")
		self.locations.set_chosen_locations(doc)
		self.locations.validate_locations(doc)
		self.assertEqual(self.chosen(doc), [("South - TST", "South")])

	def test_only_stores_once_each_and_closed_stores_do_not_block(self):
		doc = Doc(self.s, locations=[D(location=self.wh), D(location=self.wh)])
		self.locations.validate_locations(doc)
		self.assertEqual(self.chosen(doc), [(self.wh, "Stores")])
		other = Doc(self.s, locations=[D(location="Transit - TST")])
		with self.assertRaisesRegex(ValidationError, "not one of the stores"):
			self.locations.validate_locations(other)
		other._before = Doc(self.s, locations=[D(location="Transit - TST")])
		self.locations.validate_locations(other)


class AccountingTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.accounting = importlib.import_module("retail_consignor_management.accounting")
		self.company()
		company = self.s.find("Company")[0]
		company.update(default_expense_account="Cost", default_bank_account="Bank", default_cash_account="Till")
		self.s.add("Account", name="Clearing", company="Test Company", account_name="Consignment Stock Clearing", is_group=0, root_type="Liability", disabled=0)
		self.set(record_in_accounts=1, enable_stock_posting=1)

	def set(self, **values):
		for field, value in values.items():
			self.s.singles[("Consignor Settings", field)] = value

	def payout(self, method="e-Transfer", **values):
		return self.s.add("Consignor Payout", consignor="C", payout_amount=80, payout_date="2027-02-05", payment_method=method, **values)

	def fee(self, **values):
		return self.s.add("Consignor Fee", consignor="C", total_amount=50, posting_date="2027-02-01", **values)

	def entries(self):
		return [(e.accounts[0].account, e.accounts[1].account, e.accounts[0].debit_in_account_currency, e.docstatus) for e in self.s.find("Journal Entry")]

	def test_rent_lowers_the_cost_and_payouts_leave_the_bank(self):
		payout, fee = self.payout(), self.fee()
		self.accounting.record_payout(payout)
		self.accounting.record_payout(self.payout("Cash"))
		self.accounting.record_fee(fee)
		self.assertEqual(self.entries(), [("Clearing", "Bank", 80, 1), ("Clearing", "Till", 80, 1), ("Clearing", "Cost", 50, 1)])
		self.assertEqual(self.s.find("Journal Entry")[0].posting_date, "2027-02-05")
		self.accounting.cancel_entry(fee)
		self.assertEqual(self.s.find("Journal Entry", fee.journal_entry)[0].docstatus, 2)
		self.accounting.cancel_entry(self.payout())  # from before entries were made

	def test_without_stock_posting_the_payout_is_the_cost(self):
		self.set(enable_stock_posting=0)
		self.accounting.record_payout(self.payout())
		self.accounting.record_fee(self.fee())
		self.assertEqual(self.entries(), [("Cost", "Bank", 80, 1)])

	def test_only_the_bonus_is_added_for_store_credit(self):
		self.accounting.record_payout(self.payout("Store Credit", payout_as_store_credit=1, store_credit_bonus=8))
		self.assertEqual(self.entries(), [("Cost", "Clearing", 8, 1)])

	def test_split_payout_has_one_entry_for_the_money_and_the_bonus(self):
		split = {"store_credit_amount": 30, "store_credit_bonus": 3}
		payout = self.payout(**split)
		self.accounting.record_payout(payout)
		entry = self.s.find("Journal Entry")[0]
		self.assertEqual([(a.account, a.get("debit_in_account_currency"), a.get("credit_in_account_currency")) for a in entry.accounts],
		                 [("Clearing", 50, None), ("Bank", None, 50), ("Cost", 3, None), ("Clearing", None, 3)])
		self.accounting.cancel_entry(payout)
		self.assertEqual(entry.docstatus, 2)
		self.set(enable_stock_posting=0)
		self.accounting.record_payout(self.payout("Cash", **split))
		self.assertEqual(self.entries()[1:], [("Cost", "Till", 50, 1)])

	def adjustment(self, amount, **values):
		fields = {"consignor": "C", "consignor_amount": amount, "date": "2027-02-06", "inventory_count": "COUNT-1"}
		fields.update(values)
		return self.s.add("Consignor Adjustment", **fields)

	def test_adjustment_loss_and_gain_journal_entries(self):
		loss = self.adjustment(48, stock_change="Remove")
		gain = self.adjustment(-48, stock_change="Add")
		damage = self.adjustment(24, inventory_count=None, stock_change="Remove")
		unpaid = self.adjustment(0, stock_change="Remove")
		for doc in (loss, gain, damage, unpaid):
			self.accounting.record_adjustment(doc)
		self.assertEqual(
			self.entries(),
			[("Cost", "Clearing", 48, 1), ("Clearing", "Cost", 48, 1), ("Cost", "Clearing", 24, 1)],
		)
		self.assertIsNone(unpaid.get("journal_entry"))
		self.accounting.cancel_entry(loss)
		self.accounting.cancel_entry(gain)
		self.assertEqual(self.s.find("Journal Entry", loss.journal_entry)[0].docstatus, 2)
		self.assertEqual(self.s.find("Journal Entry", gain.journal_entry)[0].docstatus, 2)
		# Nothing posted when stock posting is off, record_in_accounts is off, or document is historical.
		before = len(self.s.find("Journal Entry"))
		self.accounting.record_adjustment(self.adjustment(48, name="HIST-ADJ-1"))
		self.set(enable_stock_posting=0)
		self.accounting.record_adjustment(self.adjustment(48))
		self.set(enable_stock_posting=1, record_in_accounts=0)
		self.accounting.record_adjustment(self.adjustment(48))
		self.assertEqual(len(self.s.find("Journal Entry")), before)

	def test_nothing_is_recorded_when_off_or_for_old_documents(self):
		self.accounting.record_payout(self.payout(name="HIST-PAY-1"))
		self.set(record_in_accounts=0)
		self.accounting.record_payout(self.payout())
		self.accounting.record_fee(self.fee())
		self.assertEqual(self.entries(), [])

	def test_missing_account_names_the_setting(self):
		self.s.find("Company")[0].default_bank_account = None
		with self.assertRaisesRegex(ValidationError, "Bank Account for Payouts in Consignor Settings"):
			self.accounting.record_payout(self.payout())
		self.set(payout_bank_account="Chequing")
		self.accounting.record_payout(self.payout())
		self.assertEqual(self.entries(), [("Clearing", "Chequing", 80, 1)])

	def test_payouts_only_from_a_bank_account(self):
		for name, root_type, account_type in (("Chequing", "Asset", "Bank"), ("Store Credit", "Liability", "Bank"), ("Stock", "Asset", "Stock")):
			self.s.add("Account", name=name, company="Test Company", is_group=0, root_type=root_type, account_type=account_type, disabled=0)
		self.accounting.validate_accounts(D(payout_bank_account="Chequing"), "Test Company")
		for name in ("Store Credit", "Stock"):
			with self.assertRaisesRegex(ValidationError, "enabled Asset Bank account"):
				self.accounting.validate_accounts(D(payout_bank_account=name), "Test Company")


class WarehouseStockTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.wh = self.consignment(stock=5)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 1
		self.product = self.s.find("Consignor Product", "SKU-1")[0]

	def entries(self):
		return [
			(se.purpose, line.qty, line.get("t_warehouse") or line.get("s_warehouse"), se.docstatus)
			for se in self.s.find("Stock Entry") for line in se["items"]
		]

	def test_adjustment_and_count_move_warehouse_stock(self):
		portal = importlib.import_module("retail_consignor_management.portal")
		self.f.user_roles = ["Consignor Manager"]
		with mock.patch.object(portal, "require_consignor_user", lambda: "artist@example.com"):
			portal.create_inventory_adjustment([{"product": "SKU-1", "qty_delta": 2}], "Found", warehouse=self.wh)
			portal.create_inventory_count([{"product": "SKU-1", "counted": 3}], warehouse=self.wh)
			portal.create_inventory_count([{"product": "SKU-1", "counted": 3}], warehouse=self.wh)
			with self.assertRaises(ValidationError):
				portal.create_inventory_adjustment([{"product": "SKU-1", "qty_delta": 1}], "x", warehouse="Elsewhere")
		self.assertEqual(self.entries(), [("Material Receipt", 2, self.wh, 1), ("Material Issue", 4, self.wh, 1)])

	def count_line(self, counted, expected, available=None, **values):
		available = expected if available is None else available
		return D(item_code=self.product.item, item_name="Mug", owner_name="artist@example.com", counted=1, counted_qty=counted,
		         expected_qty=expected, available_qty=available, new_qty=max(available + counted - expected, 0),
		         counted_at="2027-02-01 10:00:00", **values)

	def test_store_count_creates_an_adjustment_that_waits(self):
		handler = importlib.import_module("retail_consignor_management.inventory_count")
		self.product.has_variants = 0
		self.assertEqual(handler.claim(["SKU-1", "OTHER"]), {self.product.item: "artist@example.com"})
		self.assertIsNone(handler.get_blocked(self.wh))
		self.assertIn("outlets", handler.get_blocked("Elsewhere"))
		count = D(name="COUNT-1", title="Year end", warehouse=self.wh)
		before = self.product.qty_on_hand
		result = handler.post(count, [self.count_line(3, 5)])
		doc = self.s.find("Consignor Adjustment")[0]
		self.assertEqual(result[self.product.item]["voucher_no"], doc.name)
		self.assertEqual((doc.inventory_count, doc.stock_change, doc.responsibility, doc.custom_source_warehouse),
		                 ("COUNT-1", "Remove", "Store", self.wh))
		self.assertEqual([(r["product_name"], r["quantity"]) for r in doc.products], [("SKU-1", 2)])
		self.assertEqual((self.product.qty_on_hand, self.entries(), self.s.find("Consignor Ledger Entry")), (before, [], []))
		# Counted as expected: nothing to approve.
		self.s.rows["Consignor Adjustment"] = []
		self.assertNotIn("voucher_no", handler.post(count, [self.count_line(5, 5)]).get(self.product.item, {}))
		self.assertEqual(self.s.find("Consignor Adjustment"), [])

	def test_store_count_shows_a_record_that_already_differed(self):
		handler = importlib.import_module("retail_consignor_management.inventory_count")
		self.product.update(has_variants=0, qty_on_hand=9)
		count = D(name="COUNT-1", title="Year end", warehouse=self.wh)
		note = handler.post(count, [self.count_line(4, 5)])[self.product.item]["note"]
		self.assertIn("9", note)
		row = self.s.find("Consignor Adjustment")[0].count_comparison[0]
		self.assertEqual((row["counted"], row["expected"], row["difference"], row["consignor_stock"]), (4, 5, -1, 9))
		self.assertEqual(row["record_difference"], 9 - row["item_stock"])

	def test_nothing_is_posted_while_posting_is_off(self):
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		self.assertEqual(self.drop.post_quantity_changes([(self.product, 2)], self.wh), [])
		self.assertEqual(self.entries(), [])

	def test_opening_stock_posts_only_what_is_missing(self):
		self.s.singles[("Consignor Settings", "company")] = "Test Company"
		self.s.add("Warehouse", name="South - TST", warehouse_name="South", company="Test Company", is_group=0, disabled=0, lft=4, rgt=5)
		item = self.s.find("Item", "SKU-1")[0]
		item.update(is_stock_item=1, disabled=0)
		product = self.product
		self.s.rows["Bin"] = []
		self.s.move_stock("SKU-1", self.wh, 2)
		product.qty_on_hand = 5
		split = lambda *rows: product.update(quantity_per_outlet=[D(outlet_id=o, quantity_in_stock=q) for o, q in rows])
		with mock.patch.object(self.f, "only_for", lambda roles: None, create=True):
			post = self.drop.post_opening_stock
			for rows, reason in (
				([("South", 4), ("Stores", -1)], "negative"),
				([("Wharehouse", 3)], "not one of the stores"),
				([("South", 2)], "add up"),
			):
				split(*rows)
				result = post()
				self.assertIn(reason, result["check"][0]["reason"])
				self.assertEqual((result["received"], self.entries()), (0, []))
			split(("South", 2), ("Stores", 1))
			self.assertEqual(post(preview=1)["per_store"], {"South - TST": 2, self.wh: 1})
			self.assertEqual(self.entries(), [])
			self.assertEqual(post()["received"], 1)
			self.assertEqual(sorted(e[1:3] for e in self.entries()), [(1, self.wh), (2, "South - TST")])
			self.assertEqual(post()["received"], 0)
			split()
			product.qty_on_hand = 8
			self.assertEqual(post(self.wh)["per_store"], {self.wh: 3})
			product.qty_on_hand = 7
			self.assertEqual(post()["higher_in_warehouses"], [{"product": "SKU-1", "difference": -1}])
			product.qty_on_hand, item.disabled = 9, 1
			self.assertIn("disabled", post()["check"][0]["reason"])

	def test_missing_item_prices_are_added_once(self):
		self.product.update(has_variants=0, approval_status="Approved")
		pricing = importlib.import_module("retail_consignor_management.pricing")
		self.s.rows["Item Price"] = []
		self.s.singles[("Selling Settings", "selling_price_list")] = "Standard Selling"
		with mock.patch.object(self.f, "only_for", lambda roles: None, create=True):
			self.assertEqual(pricing.add_missing_item_prices(preview=1)["added"], 1)
			self.assertEqual(self.s.find("Item Price"), [])
			self.assertEqual(pricing.add_missing_item_prices()["added"], 1)
			self.assertEqual(pricing.add_missing_item_prices()["added"], 0)
		self.assertEqual([p.price_list_rate for p in self.s.find("Item Price")], [40])


class OutletTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.wh = self.consignment(stock=5)
		self.s.add("Warehouse", name="South - TST", warehouse_name="South", company="Test Company", is_group=0, disabled=0, lft=4, rgt=5)
		self.outlets = importlib.import_module("retail_consignor_management.outlets")
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.product = self.s.find("Consignor Product", "SKU-1")[0]
		patch = mock.patch.object(self.portal, "require_consignor_user", lambda: "artist@example.com")
		patch.start()
		self.addCleanup(patch.stop)

	def held(self):
		return self.outlets.get_holdings(["SKU-1"])["SKU-1"]

	def test_each_outlet_has_its_own_count(self):
		self.portal.create_inventory_adjustment([{"product": "SKU-1", "qty_delta": 4}], "Found", warehouse="South - TST")
		self.assertEqual((self.held(), self.product.qty_on_hand), ({self.wh: 5, "South - TST": 4}, 9))
		self.portal.create_inventory_count([{"product": "SKU-1", "counted": 1}], warehouse="South - TST")
		self.assertEqual((self.held(), self.product.qty_on_hand), ({self.wh: 5, "South - TST": 1}, 6))
		self.assertEqual([e.outlet for e in self.s.find("Consignor Ledger Entry")], ["South - TST"] * 2)
		lines = self.outlets.describe(self.held(), 8)
		self.assertEqual([(line["label"], line["qty"]) for line in lines], [("South", 1), ("Stores", 5), ("No outlet yet", 2)])

	def test_an_outlet_must_be_chosen_and_hold_enough(self):
		with self.assertRaisesRegex(ValidationError, "Choose the store"):
			self.portal.create_return([{"product": "SKU-1", "qty": 1}])
		with self.assertRaisesRegex(ValidationError, "not one of the stores"):
			self.portal.create_return([{"product": "SKU-1", "qty": 1}], outlet="Elsewhere")
		for call in (
			lambda: self.portal.create_return([{"product": "SKU-1", "qty": 1}], outlet="South - TST"),
			lambda: self.portal.create_return([{"product": "SKU-1", "qty": 3}] * 2, outlet=self.wh),
		):
			with self.assertRaisesRegex(ValidationError, "can't be taken out"):
				call()
		name = self.portal.create_return([{"product": "SKU-1", "qty": 5}], outlet=self.wh)["name"]
		self.assertEqual(self.s.find("Consignor Return", name)[0].return_warehouse, self.wh)

	def test_transfer_keeps_the_total(self):
		move = lambda qty, to="South - TST": self.portal.transfer_stock(
			json.dumps([{"product": "SKU-1", "qty": qty}]), self.wh, to)["stock_entry"]
		entry = self.s.find("Stock Entry", move("2"))[0]
		self.outlets.record_transfer(entry)
		self.assertEqual((self.held(), self.product.qty_on_hand), ({self.wh: 3, "South - TST": 2}, 5))
		entry.docstatus = 2
		self.outlets.record_transfer(entry)
		ledger = [(e.entry_type, e.qty, e.outlet) for e in self.s.find("Consignor Ledger Entry")]
		self.assertEqual(ledger, [("Transfer", -2, self.wh), ("Transfer", 2, "South - TST"),
		                          ("Transfer", 2, self.wh), ("Transfer", -2, "South - TST")])
		for qty, to in (("9", "South - TST"), ("1.5", "South - TST"), ("0", "South - TST"), ("1", self.wh)):
			with self.assertRaises(ValidationError):
				move(qty, to)
		self.f.user_roles = ["Consignor"]
		with self.assertRaises(PermissionError_):
			move("1")

	def test_only_stores_under_the_group_are_offered(self):
		self.s.add("Warehouse", name="Finished - TST", company="Test Company", is_group=0, disabled=0, lft=101, rgt=102)
		names = lambda: [o.name for o in self.outlets.get_outlets()]
		retail = self.s.find("Warehouse", "Retail - TST")[0]
		self.assertEqual(names(), [self.wh, "South - TST"])
		retail.warehouse_name = "Shops"
		self.assertEqual(names(), [])  # no other warehouse steps in
		with self.assertRaisesRegex(ValidationError, "no stores yet"):
			self.portal.create_return([{"product": "SKU-1", "qty": 1}])
		self.s.singles[("Consignor Settings", "outlet_warehouse_group")] = "Retail - TST"
		self.assertEqual(names(), [self.wh, "South - TST"])
		self.s.find("Warehouse", "South - TST")[0].disabled = 1
		self.assertEqual(names(), [self.wh])

	def test_desk_forms_refuse_other_warehouses_and_missing_stock(self):
		self.s.add("Warehouse", name="Finished - TST", company="Test Company", is_group=0, disabled=0, lft=101, rgt=102)
		def back(warehouse, qty=1, **values):
			return Doc(self.s, consignor="artist@example.com", name="RET-1", status="Pending Approval", return_warehouse=warehouse,
			           items=[D(product="SKU-1", qty=qty)], **values)
		def save(doc):
			doc._validate_items = lambda: None
			doc.is_new = lambda: False
			doc._validate_stock = lambda: self.returns.ConsignorReturn._validate_stock(doc)
			self.returns.ConsignorReturn.validate(doc)
		save(back(self.wh, 5))
		with self.assertRaisesRegex(ValidationError, "not one of the stores"):
			save(back("Finished - TST"))
		with self.assertRaisesRegex(ValidationError, "only 0 at South.*Other stores have Stores: 5"):
			save(back("South - TST"))
		with self.assertRaisesRegex(ValidationError, "Choose the store"):
			save(back(None))
		rejected = back("South - TST", 9)
		rejected.status = "Rejected"
		save(rejected)
		with self.assertRaisesRegex(ValidationError, "not one of the stores"):
			self.drop.set_default_dropoff_warehouse(Doc(self.s, name="D-1", custom_target_warehouse="Finished - TST"))
		self.drop.set_default_dropoff_warehouse(Doc(self.s, name="HIST-1", custom_target_warehouse="Finished - TST"))

	def test_approval_checks_the_store_again(self):
		adjustment = self.adjustment("South - TST")
		with self.assertRaisesRegex(ValidationError, "only 0 at South"):
			adjustment.submit()
		self.assertEqual(self.product.qty_on_hand, 5)

	def test_open_till_sales_count_as_gone(self):
		self.s.add("POS Invoice", name="POS-1", docstatus=1)
		self.s.add("POS Invoice", name="POS-2", docstatus=1, consolidated_invoice="SINV-1")
		for parent in ("POS-1", "POS-2"):
			self.s.add("POS Invoice Item", parent=parent, item_code="SKU-1", warehouse=self.wh, qty=2, stock_qty=2)
		self.assertEqual(self.held(), {self.wh: 3})

	def test_without_stock_posting_there_is_only_a_total(self):
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		self.assertEqual((self.outlets.get_outlets(), self.held(), self.outlets.describe({}, 5)), ([], {}, []))
		self.portal.create_inventory_count([{"product": "SKU-1", "counted": 3}])
		self.assertEqual(self.product.qty_on_hand, 3)


class DeskAccessTests(OfflineTest):
	def test_consignor_roles_lose_desk_access(self):
		self.s.add("Role", name="Consignor", desk_access=1)
		self.s.add("Role", name="Consignor Manager", desk_access=1)
		with mock.patch.object(Doc, "save", lambda doc, ignore_permissions=False: None, create=True), \
			mock.patch.object(self.f, "get_doc", self.get_role(self.f.get_doc)):
			self.install.ensure_roles()
		access = {r.name: r.desk_access for r in self.s.find("Role")}
		self.assertEqual((access["Consignor"], access["Consignor User"], access["Consignor Manager"]), (0, 0, 1))

	def get_role(self, original):
		return lambda *args: self.s.find("Role", args[1])[0] if args[0] == "Role" else original(*args)


class PricingTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.pricing = importlib.import_module("retail_consignor_management.pricing")
		self.f.utils.today = lambda: "2026-12-28"
		self.pricing.today = self.f.utils.today

	def price(self, **values):
		product = D(**{"original_price": 40, "product_sell_price": 40, "use_manual_pricing": 1, **values})
		self.pricing.apply_manual_price(product)
		return product.product_sell_price, product.discount_percent

	def test_manual_price(self):
		self.assertEqual(self.price(manual_price_override=30), (30, 25))
		self.assertEqual(self.price(manual_discount_percent=10), (36, 10))
		self.assertEqual(self.price(manual_discount_percent=10, manual_discount_expiry="2026-12-28"), (36, 10))
		self.assertEqual(self.price(manual_price_override=30, use_manual_pricing=0), (40, None))
		ended = {"manual_price_override": 30, "manual_discount_expiry": "2026-12-27", "product_sell_price": 30}
		self.assertEqual(self.price(**ended, discount_tier_applied="Manual"), (40, 0))
		with self.assertRaises(ValidationError):
			self.price(manual_discount_percent=120)

	def test_age_discount_leaves_a_manual_price_alone(self):
		self.consignment()
		product = self.s.find("Consignor Product", "SKU-1")[0]
		product.update(dropoff_date="2026-10-01", original_price=40, product_sell_price=30,
		               discount_tier_applied="Manual", days_on_floor=0)
		with mock.patch.object(self.f.db, "set_value", lambda dt, name, values: product.update(values)):
			self.tasks.update_product_pricing_and_expiry(
				product, D(discount_notification=0), [D(days_on_floor=30, discount_percent=50)], datetime.date(2026, 12, 28)
			)
		self.assertEqual(product.product_sell_price, 30)

	def test_item_price_is_updated_or_created(self):
		self.s.singles[("Selling Settings", "selling_price_list")] = "Standard Selling"
		existing = D(name="IP-1", price_list_rate=40, save=lambda **kwargs: None)
		with mock.patch.object(self.f, "get_all", lambda *args, **kwargs: ["IP-1"]), \
			mock.patch.object(self.f, "get_doc", lambda *args: existing):
			self.pricing.sync_item_price("SKU-1", 35)
		self.assertEqual(existing.price_list_rate, 35)
		with mock.patch.object(self.f, "get_all", lambda *args, **kwargs: []):
			self.pricing.sync_item_price("SKU-1", 35)
			self.pricing.sync_item_price("SKU-1", 0)
		self.assertEqual([p.price_list_rate for p in self.s.find("Item Price")], [35])


class DiscountAndRateTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.portal = importlib.import_module("retail_consignor_management.portal")
		pricing = importlib.import_module("retail_consignor_management.pricing")
		self.controller = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		)
		self.consignment()
		self.item = self.s.find("Consignor Product", "SKU-1")[0]
		self.item.update(original_price=40, product_sell_price=40)
		object.__setattr__(self.item, "save", lambda **kwargs: pricing.apply_manual_price(self.item))
		for patch in (
			mock.patch.object(Doc, "save", lambda doc, **kwargs: pricing.apply_manual_price(doc), create=True),
			mock.patch.object(self.portal, "require_consignor_user", lambda: "artist@example.com"),
			mock.patch.object(pricing, "today", lambda: "2027-02-01"),
		):
			patch.start()
			self.addCleanup(patch.stop)

	def as_role(self, role):
		self.f.user_roles = [role]

	def test_consignor_discount_waits_for_a_manager(self):
		self.as_role("Consignor")
		self.assertFalse(self.portal.set_product_discount("SKU-1", 25, "2027-02-10")["applied"])
		self.assertEqual((self.item.product_sell_price, self.item.discount_request), (40, 25))
		with self.assertRaises(PermissionError_):
			self.portal.respond_to_discount("SKU-1", "approve")
		self.as_role("Consignor Manager")
		self.portal.respond_to_discount("SKU-1", "approve")
		self.assertEqual((self.item.product_sell_price, self.item.discount_request), (30, 0))
		self.assertEqual(self.item.manual_discount_expiry, "2027-02-10")
		self.as_role("Consignor")
		self.portal.end_product_discount("SKU-1")
		self.assertEqual(self.item.product_sell_price, 30)  # only a manager ends a running discount
		self.as_role("Consignor Manager")
		self.portal.end_product_discount("SKU-1")
		self.assertEqual(self.item.product_sell_price, 40)

	def test_declined_or_invalid_discount_changes_no_price(self):
		self.as_role("Consignor")
		self.portal.set_product_discount("SKU-1", 25)
		self.as_role("Consignor Manager")
		self.portal.respond_to_discount("SKU-1", "decline")
		self.assertEqual((self.item.product_sell_price, self.item.discount_request), (40, 0))
		for percent, expiry in ((0, None), (100, None), (-5, None), (10, "2027-01-31")):
			with self.assertRaises(ValidationError):
				self.portal.set_product_discount("SKU-1", percent, expiry)
		self.as_role("Store Associate")
		with self.assertRaises(PermissionError_):
			self.portal.set_product_discount("SKU-1", 10)

	def test_only_consignor_managers_set_a_rate(self):
		for role in ("Consignor", "Store Associate", "Store Manager"):
			self.as_role(role)
			with self.assertRaises(PermissionError_):
				self.portal.set_product_rate("SKU-1", 70)
		self.as_role("Store Manager")
		with self.assertRaises(PermissionError_):
			self.controller.check_rate_change(Doc(self.s, consignor_rate=70, _before=D(consignor_rate=0)))
		self.as_role("Consignor Manager")
		self.assertEqual(self.portal.set_product_rate("SKU-1", 70)["rate"], 70)
		self.assertEqual(self.portal.set_product_rate("SKU-1", "")["rate"], 50)
		for rate in (1, 0.5, 101, -1):
			with self.assertRaises(ValidationError):
				self.controller.check_rate_change(Doc(self.s, consignor_rate=rate))

	def test_only_managers_can_mark_a_product_as_imported(self):
		product = Doc(self.s, external_product_id="abc", is_new=lambda: True)
		self.as_role("Consignor")
		self.assertFalse(self.controller.keeps_sku(product))
		self.controller.check_manager_changes(product)
		self.assertIsNone(product.external_product_id)
		self.as_role("Consignor Manager")
		self.assertTrue(self.controller.keeps_sku(Doc(self.s, external_product_id="abc")))
		self.assertFalse(self.controller.keeps_sku(Doc(self.s)))

	def test_only_consignor_managers_set_stock_on_the_product(self):
		check = self.controller.check_manager_changes
		held = lambda qty, before=4, **kw: Doc(self.s, qty_on_hand=qty, _before=D(qty_on_hand=before), **kw)
		self.as_role("Store Manager")
		check(held(4, product_name="New name"))
		for doc in (held(77), Doc(self.s, qty_on_hand=50), Doc(self.s, quantity_in_stock=50)):
			with self.assertRaises(PermissionError_):
				check(doc)
		check(Doc(self.s, product_name="Ring"))
		self.as_role("Consignor Manager")
		check(held(77))

	def test_rate_change_leaves_past_sales_alone(self):
		report = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		self.item.update(consignor_rate=70, qty_on_hand=5)
		invoice = Doc(self.s, doctype="POS Invoice", name="POS-1", docstatus=1, posting_date="2027-02-01",
		              items=[D(item_code="SKU-1", qty=1, amount=40, net_amount=30)])
		self.pos.on_pos_invoice_submit(invoice)
		self.item.consignor_rate = 50
		row = D(invoice="POS-1", consignor="artist@example.com", item_code="SKU-1", quantity=1.0, consignor_rate=50)
		report.add_recorded_shares([row])
		self.assertEqual((row.consignor_share, row.consignor_rate), (28, 70))

	def sell(self, amount, qty=1, **invoice):
		"""The share of one sale, and take it back out of the ledger."""
		self.pos.on_pos_invoice_submit(Doc(self.s, doctype="POS Invoice", name="POS-9", docstatus=1,
			posting_date="2027-02-01", items=[D(item_code="SKU-1", qty=qty, amount=amount, net_amount=amount)], **invoice))
		return self.s.rows["Consignor Ledger Entry"].pop().amount

	def save(self):
		pricing = importlib.import_module("retail_consignor_management.pricing")
		pricing.apply_manual_price(self.item)
		pricing.set_consignor_price(self.item)

	def test_store_discount_leaves_the_consignor_paid_in_full(self):
		self.assertEqual(self.sell(40), 20)
		self.assertEqual(self.sell(30), 20)  # at the till
		self.assertEqual(self.sell(0), 20)
		self.assertEqual(self.sell(60), 30)  # sold for more
		self.as_role("Consignor Manager")
		self.portal.set_product_discount("SKU-1", 25)
		self.save()
		self.assertEqual((self.item.product_sell_price, self.item.consignor_price), (30, 40))
		self.assertEqual(self.sell(30), 20)
		self.assertEqual(self.sell(60, qty=2), 40)

	def test_consignor_discount_is_split(self):
		self.as_role("Consignor Manager")
		self.portal.set_product_discount("SKU-1", 25, offered_by="Consignor")
		self.save()
		self.assertEqual((self.item.product_sell_price, self.item.consignor_price), (30, 30))
		self.assertEqual(self.sell(30), 15)
		self.assertEqual(self.sell(20), 15)  # the store's discount at the till comes on top
		self.portal.end_product_discount("SKU-1")
		self.save()
		self.assertEqual(self.sell(40), 20)
		with self.assertRaises(ValidationError):
			self.portal.set_product_discount("SKU-1", 25, offered_by="Somebody")

	def test_age_discount_is_the_stores(self):
		self.item.update(product_sell_price=20, discount_percent=50, discount_tier_applied="30 days - 50%")
		self.assertEqual(self.sell(20), 20)

	def test_tax_in_the_price_is_not_the_consignors(self):
		self.item.update(original_price=42, product_sell_price=42)
		taxes = [D(charge_type="On Net Total", included_in_print_rate=1, rate=5)]
		self.assertEqual(self.sell(40, taxes=taxes), 20)
		self.assertEqual(self.sell(30, taxes=taxes), 20)

	def test_price_waiting_for_approval_does_not_count(self):
		before = Doc(self.s, **dict(self.item))
		self.item._before = before
		self.item.update(product_sell_price=1000, original_price=1000, approval_status="Pending Manager Approval")
		self.save()
		self.assertEqual(self.item.consignor_price, 40)
		self.assertEqual(self.sell(40), 20)
		self.item.approval_status = "Approved"
		self.save()
		self.assertEqual(self.item.consignor_price, 1000)

	def test_report_shows_the_discount_the_store_paid(self):
		report = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		row = D(sale_doctype="POS Invoice", consignor_rate=50, consignor_share=20, retail_amount=30, quantity=1)
		self.assertEqual(report.get_store_discount(row), 10)
		self.assertEqual(report.get_store_discount(D(row, retail_amount=40.01)), 0)
		self.assertEqual(report.get_store_discount(D(row, retail_amount=39.99)), 0)
		self.assertEqual(report.get_store_discount(D(row, retail_amount=-30, consignor_share=-20, quantity=-1)), -10)
		self.assertEqual(report.get_store_discount(D(row, sale_doctype="Consignor Product Sale")), 0)

	def test_patch_keeps_only_rates_that_differ(self):
		self.s.add("Consignor Product", name="OWN", email_id="artist@example.com", consignor_rate=70)
		self.item.consignor_rate = 50
		patch = importlib.import_module("retail_consignor_management.patches.product_rates_and_contracts")
		rows = {"Consignor Product": self.s.find("Consignor Product"), "Store Consignor": self.s.find("Store Consignor")}
		with mock.patch.object(
			self.f, "get_all", lambda dt, filters=None, **kwargs: [] if "contract" in (filters or {}) else rows[dt]
		):
			patch.execute()
		self.assertEqual([p.consignor_rate for p in rows["Consignor Product"]], [0, 70])


class VariantTests(OfflineTest):
	ME = "artist@example.com"

	def setUp(self):
		super().setUp()
		self.portal = importlib.import_module("retail_consignor_management.portal")
		self.variants = importlib.import_module("retail_consignor_management.variants")
		self.controller = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		)
		self.consignment()
		self.variants.ensure_variant_options()
		self.s.add("Brand", name="Artist")
		self.s.find("Store Consignor", self.ME)[0].update(brand_name="Artist", prefix="ART")
		self.f.msgprint = lambda *args, **kwargs: None
		insert = Doc.insert

		def insert_named(doc, **kwargs):
			if doc.doctype == "Consignor Product":
				doc.name = doc.product_sku
				self.variants.validate_variants(doc)
			elif doc.doctype in ("Item", "Item Attribute"):
				doc.name = doc.item_code or doc.attribute_name
			return insert(doc)

		def save(doc, **kwargs):
			if doc.doctype == "Consignor Product":
				self.update(doc)

		for patch in (
			mock.patch.object(Doc, "insert", insert_named),
			mock.patch.object(Doc, "save", save, create=True),
			mock.patch.object(self.portal, "require_consignor_user", lambda: self.ME),
		):
			patch.start()
			self.addCleanup(patch.stop)

	def update(self, doc):
		"""What saving a changed approval status does."""
		for method in ("create_item", "_create_item_price"):
			object.__setattr__(doc, method, lambda *args, m=method: getattr(self.controller.ConsignorProduct, m)(doc, *args))
		object.__setattr__(doc, "has_value_changed", lambda field: field == "approval_status")
		self.controller.ConsignorProduct.on_update(doc)

	def test_new_products_and_their_items_are_counted_in_units(self):
		get_uom = self.controller.get_uom
		self.s.add("UOM", name="Nos")
		self.s.add("UOM", name="Box")
		self.s.singles[("Stock Settings", "stock_uom")] = "Nos"
		self.assertEqual(get_uom(Doc(self.s, email_id=self.ME)), "Unit")
		self.assertEqual([u.uom_name for u in self.s.find("UOM") if u.get("uom_name")], ["Unit"])  # was missing
		self.assertEqual(get_uom(Doc(self.s, uom="Box")), "Box")
		self.assertEqual(get_uom(Doc(self.s, uom="Gone")), "Unit")
		# Items that already exist keep their unit, and variants must have the unit of the main Item.
		self.s.add("Item", name="OLD", stock_uom="Nos")
		self.s.add("Consignor Product", name="OLD", item="OLD", uom="Unit")
		self.assertEqual(get_uom(Doc(self.s, item="OLD", uom="Unit")), "Nos")
		self.assertEqual(get_uom(Doc(self.s, variant_of="OLD", uom="Unit")), "Nos")
		self.s.add("Consignor Product", name="NEW", uom="Box")
		self.assertEqual(get_uom(Doc(self.s, variant_of="NEW", uom="Unit")), "Box")

	def ring(self):
		self.f.user_roles = ["Consignor"]
		self.portal.create_product(
			"Ring", "ART-RING", retail_price=20, description="A ring", options='["Size", "Color"]',
			variants=json.dumps([
				{"values": ["S", "Red"], "sku": "ART-RING-S", "price": "20", "barcode": "4006381333931"},
				{"values": ["M", "Red"], "sku": "ART-RING-M", "price": "25", "barcode": "ABC-1"},
			]),
		)
		return self.product("ART-RING")

	def product(self, name):
		return self.s.find("Consignor Product", name)[0]

	def approve(self, name):
		self.f.user_roles = ["Consignor Manager"]
		self.portal.approve_product(name)

	def test_approval_creates_a_template_and_its_variants(self):
		size = self.s.add("Item Attribute", name="Size", attribute_name="Size",
		                  item_attribute_values=[{"attribute_value": "Small", "abbr": "S"}])
		self.s.singles[("Selling Settings", "selling_price_list")] = "Standard Selling"
		self.ring()
		self.approve("ART-RING")
		items = {i.name: i for i in self.s.find("Item") if i.name.startswith("ART-RING")}
		self.assertEqual((items["ART-RING"].has_variants, items["ART-RING-S"].variant_of), (1, "ART-RING"))
		self.assertEqual([a.attribute for a in items["ART-RING"].attributes], ["Size", "Color"])
		self.assertEqual([a.attribute_value for a in items["ART-RING-S"].attributes], ["Small", "Red"])
		self.assertEqual([v.attribute_value for v in size.item_attribute_values], ["Small", "M"])
		self.assertEqual([(b.barcode, b.barcode_type) for i in ("ART-RING-S", "ART-RING-M") for b in items[i].barcodes],
		                 [("4006381333931", "EAN"), ("ABC-1", "")])
		self.assertEqual({p.item_code: p.price_list_rate for p in self.s.find("Item Price")}, {"ART-RING-S": 20, "ART-RING-M": 25})
		self.assertEqual({self.product(n).approval_status for n in items}, {"Approved"})

	def test_variant_sale_credits_the_consignor_at_the_right_rate(self):
		self.ring()
		self.approve("ART-RING")
		self.product("ART-RING").consignor_rate = 60
		self.product("ART-RING-M").consignor_rate = 70
		self.stock.adjust_product_stock("ART-RING-S", 3)
		self.stock.adjust_product_stock("ART-RING-M", 3)
		self.pos.on_pos_invoice_submit(Doc(self.s, doctype="POS Invoice", name="POS-1", docstatus=1,
			posting_date="2027-02-01", items=[D(item_code="ART-RING-S", qty=1, amount=20), D(item_code="ART-RING-M", qty=1, amount=25)]))
		self.assertEqual([e.amount for e in self.s.find("Consignor Ledger Entry")], [12, 17.5])
		self.assertEqual((self.product("ART-RING-S").qty_on_hand, self.product("ART-RING-M").qty_on_hand), (2, 2))

	def test_only_variants_hold_stock(self):
		self.ring()
		with self.assertRaisesRegex(ValidationError, "has variants"):
			self.stock.adjust_product_stock("ART-RING", 1)
		match_rows = importlib.import_module("retail_consignor_management.order_import").match_rows
		self.approve("ART-RING")
		self.assertIn("SKU of the variant", match_rows([["SKU", "Qty"], ["ART-RING", "1"]], self.ME, "Dropoff")[1][0])
		self.assertEqual(match_rows([["SKU", "Qty"], ["ring-s", "2"]], self.ME, "Dropoff"),
		                 ([{"product": "ART-RING-S", "qty": 2}], []))

	def test_added_variant_waits_and_must_be_new(self):
		self.ring()
		with self.assertRaisesRegex(ValidationError, "before its variants"):
			self.approve("ART-RING-S")
		self.approve("ART-RING")
		self.f.user_roles = ["Consignor"]
		add = self.portal.add_variant
		self.assertEqual(add("ART-RING", '["L", "Red"]', "ART-RING-L", 30)["approval_status"], "Pending Manager Approval")
		for values, sku, price, barcode in (
			('["l", "RED"]', "ART-RING-L2", 30, None), ('["XL"]', "ART-RING-XL", 30, None), ('["XL", ""]', "ART-RING-XL", 30, None),
			('["XL", "Red"]', "ART-RING-L", 30, None), ('["XL", "Red"]', "ART-RING-XL", 0, None),
			('["XL", "Red"]', "ART-RING-XL", 30, "ABC-1"),
		):
			with self.assertRaises(ValidationError):
				add("ART-RING", values, sku, price, barcode)
		self.approve("ART-RING-L")
		self.assertTrue(self.s.find("Item", "ART-RING-L"))

	def test_options_and_parent_are_fixed(self):
		main = self.ring()
		variant = self.product("ART-RING-S")
		check = self.variants.validate_variants
		with self.assertRaises(ValidationError):
			check(Doc(self.s, **{**variant, "variant_of": "OTHER", "_before": variant}))
		with self.assertRaises(ValidationError):
			check(Doc(self.s, **{**main, "has_variants": 0, "_before": main}))
		with self.assertRaises(ValidationError):
			check(Doc(self.s, name="NEW", has_variants=1))
		self.s.add("Store Consignor", name="other@example.com")
		with self.assertRaises(ValidationError):
			check(Doc(self.s, **{**variant, "name": "X", "email_id": "other@example.com"}))

	def test_discount_on_the_product_reaches_every_variant(self):
		self.ring()
		self.portal.set_product_discount("ART-RING", 10)
		self.assertEqual([self.product(n).discount_request for n in ("ART-RING", "ART-RING-S", "ART-RING-M")], [10, 10, 10])
		self.f.user_roles = ["Consignor Manager"]
		self.portal.respond_to_discount("ART-RING", "approve")
		self.assertEqual([self.product(n).manual_discount_percent for n in ("ART-RING-S", "ART-RING-M")], [10, 10])
		self.portal.end_product_discount("ART-RING")
		self.assertEqual([self.product(n).use_manual_pricing for n in ("ART-RING-S", "ART-RING-M")], [0, 0])

	def test_options_come_from_the_list(self):
		match, error = self.variants.match_options({"size": "xl", "DESIGN": "Bee"})
		self.assertEqual((match, error), ({"Size": "XL", "Design": "Bee"}, None))
		for options in ({"Metal": "Gold"}, {"Size": "S", "Color": "Red", "Design": "Bee"}):
			self.assertTrue(self.variants.match_options(options)[1])
		self.variants.ensure_variant_options()
		self.assertEqual(len(self.s.find("Consignor Variant Option")), len(self.variants.DEFAULT_OPTIONS))
		# A product whose option has left the list can still be saved and get variants.
		self.s.add("Consignor Product", name="ART-OLD", product_name="Old", email_id=self.ME, has_variants=1,
		           variant_options=[{"option_name": "Metal"}])
		self.f.user_roles = ["Consignor Manager"]
		self.assertEqual(self.portal.add_variant("ART-OLD", '["Tin"]', "OLD-TIN", 5)["name"], "ART-OLD-TIN")

	def test_color_uses_the_attribute_erpnext_has(self):
		self.s.add("Item Attribute", name="Colour", attribute_name="Colour",
		           item_attribute_values=[{"attribute_value": "Red", "abbr": "RED"}])
		doc = Doc(self.s, variant_of="X", variant_options=[{"option_name": "Color", "option_value": "red"}])
		self.assertEqual(self.variants.get_item_attributes(doc), [{"attribute": "Colour", "attribute_value": "Red"}])

	def test_barcode_saved_by_desk(self):
		drawing = '<svg data-barcode-value="4006381333931"></svg>'
		self.assertEqual(self.variants.get_barcode(D(product_barcode=drawing)), "4006381333931")
		self.assertEqual([self.variants.is_ean(c) for c in ("4006381333931", "4006381333932", "96385074", "12")],
		                 [True, False, True, False])


class SkuCodeTests(OfflineTest):
	def test_code_is_added_once(self):
		add_code = importlib.import_module("retail_consignor_management.sku").add_code
		for sku, expected in (("RING01", "FS-RING01"), ("FS-RING01", "FS-RING01"), ("fs-ring01", "FS-ring01"),
		                      ("FS_RING01", "FS-RING01"), ("FS RING01", "FS-RING01"), ("FSRING", "FS-FSRING"),
		                      ("FS", "FS-FS"), (" 7 ", "FS-7")):
			self.assertEqual(add_code(sku, "FS"), expected)

	def test_every_new_product_gets_the_code(self):
		product_class = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		).ConsignorProduct
		self.s.add("Store Consignor", name="a@example.com", prefix="FS")
		self.s.add("Store Consignor", name="b@example.com")
		doc = Doc(self.s, email_id="a@example.com", product_sku="RING01")
		product_class.before_insert(doc)
		self.assertEqual(doc.product_sku, "FS-RING01")
		with self.assertRaisesRegex(ValidationError, "no consignor code"):
			product_class.before_insert(Doc(self.s, email_id="b@example.com", product_sku="RING01"))

	def test_only_staff_imports_keep_their_sku(self):
		product_class = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_product.consignor_product"
		).ConsignorProduct
		self.s.add("Store Consignor", name="a@example.com", prefix="FS")
		for importing, role, asked, expected in (
			(1, "Consignor Manager", 0, "RING"), (1, "Consignor", 0, "FS-RING"), (0, "Consignor Manager", 0, "FS-RING"),
			(0, "Consignor Manager", 1, "RING"),
		):
			self.f.flags.in_import, self.f.user_roles = importing, [role]
			doc = Doc(self.s, email_id="a@example.com", product_sku="RING")
			doc.flags.keep_sku = asked
			product_class.before_insert(doc)
			self.assertEqual(doc.product_sku, expected)

	def test_orders_accept_a_sku_with_or_without_the_code(self):
		match_rows = importlib.import_module("retail_consignor_management.order_import").match_rows
		self.s.add("Store Consignor", name="a@example.com", prefix="FS")
		for sku in ("FS-NEW", "OLD"):
			self.s.add("Consignor Product", name=sku, product_sku=sku, email_id="a@example.com", approval_status="Approved")
		rows = [["SKU", "Qty"], ["new", 1], ["FS-NEW", 1], ["old", 1], ["fs-old", 1]]
		self.assertEqual(match_rows(rows, "a@example.com", "Dropoff"),
		                 ([{"product": "FS-NEW", "qty": 2}, {"product": "OLD", "qty": 2}], []))


class ProductImportTests(OfflineTest):
	HEADER = ["Name", "SKU", "Price", "Description", "Barcode", "Variant Of", "Options"]

	def setUp(self):
		super().setUp()
		importlib.import_module("retail_consignor_management.variants").ensure_variant_options()
		self.s.add("Store Consignor", name="a@example.com", prefix="FS")
		self.s.add("Consignor Product", name="FS-HAT", product_name="Hat", email_id="a@example.com", has_variants=1,
		           variant_options=[{"option_name": "Size"}])
		self.s.add("Consignor Product", name="FS-MUG", product_name="Mug", email_id="a@example.com", product_barcode="111")

	def test_staff_file_keeps_its_skus(self):
		module = importlib.import_module("retail_consignor_management.product_import")
		products, errors = module.match_products([self.HEADER,
			["Ring", "RING", 24, "x"], ["", "OLD-1", 24, "", "", "RING", "Size: S"],
			["", "77", 24, "", "", "HAT", "Size: S"], ["Mug", "MUG", 5, "x"]], "a@example.com", keep_sku=True)
		self.assertEqual(errors, [])
		self.assertEqual([(p["sku"], [v["sku"] for v in p["variants"]]) for p in products],
		                 [("RING", ["OLD-1"]), ("MUG", []), ("FS-HAT", ["77"])])

	def match(self, *rows, header=None):
		module = importlib.import_module("retail_consignor_management.product_import")
		return module.match_products([header or self.HEADER, *rows], "a@example.com")

	def test_products_and_variants(self):
		products, errors = self.match(
			["Candle", 1001.0, "$1,032.50", "Soy", "222"],
			["", "RING-S", 24, "", "", "RING", "Color: Gold; Size: S"],
			["Ring", "FS-RING", 24, "Stamped"],
			["", "RING-M", 26, "", "", "fs-ring", "size: M; color: Gold"],
			["", "HAT-S", 26, "", "", "HAT", "Size: S"],
			[],
		)
		self.assertEqual(errors, [])
		candle, ring, hat = products
		self.assertEqual((candle["sku"], candle["price"], candle["variants"]), ("FS-1001", 1032.5, []))
		self.assertEqual((ring["options"], [v["values"] for v in ring["variants"]]), (["Color", "Size"], [["Gold", "S"], ["Gold", "M"]]))
		self.assertEqual((hat["existing"], hat["variants"][0]["sku"]), (True, "FS-HAT-S"))

	def test_a_variant_that_is_already_here_is_reported(self):
		self.s.add("Consignor Product", name="FS-HAT-OLD", variant_of="FS-HAT", variant_options=[{"option_name": "Size", "option_value": "S"}])
		self.assertIn("already has the variant S", self.match(["", "HAT-S", 26, "", "", "HAT", "Size: s"])[1][0])

	def test_each_bad_row_is_reported(self):
		_products, errors = self.match(
			["A", "", 1, "x"], ["A", "MUG", 1, "x"], ["A", "B1", "free", "x"], ["A", "B2", 0, "x"], ["", "B3", 1, "x"],
			["A", "B4", 1, "x", "111"], ["A", "b4", 1, "x"], ["", "B5", 1, "", "", "NOPE", "Size: S"],
			["", "B6", 1, "", "", "HAT", "S"], ["", "B7", 1, "", "", "HAT", "Color: Red"],
		)
		self.assertEqual(sorted(int(e.split(":")[0].split()[1]) for e in errors), list(range(2, 12)))
		self.assertIn("column names", self.match(header=["SKU", "Qty"])[1][0])
		self.assertIn("no products", self.match()[1][0])


class ShopifyImportTests(OfflineTest):
	OLD = ["Handle", "Title", "Body (HTML)", "Option1 Name", "Option1 Value", "Option2 Name", "Option2 Value",
	       "Variant SKU", "Variant Price", "Variant Barcode", "Image Src", "Variant Image", "Status", "Variant Inventory Qty"]
	NEW = ["Title", "URL handle", "Description", "Option1 name", "Option1 value", "SKU", "Price", "Barcodes", "Product image URL", "Status"]

	def setUp(self):
		super().setUp()
		importlib.import_module("retail_consignor_management.variants").ensure_variant_options()
		self.s.add("Store Consignor", name="a@example.com", prefix="FS")
		self.shopify = importlib.import_module("retail_consignor_management.shopify_import")

	def read(self, header, *rows):
		self.assertTrue(self.shopify.is_shopify_file([header, *rows]))
		return self.shopify.read_shopify([header, *rows], "a@example.com")

	def test_older_export(self):
		products, skipped = self.read(
			self.OLD,
			["mug", "Mug", "<p>Hand <b>made</b></p><script>x()</script><p>&lt;i&gt;Blue</p>", "Title", "Default Title", "", "", "M1", "12.50", "'111", "https://cdn.shopify.com/a.jpg", "", "active", "9"],
			["mug", "", "", "", "", "", "", "", "", "", "https://cdn.shopify.com/b.jpg", "", "", ""],
			["tee", "Tee", "", "Size", "Small", "Colour", "gray", "T1", "20", "", "https://cdn.shopify.com/t.jpg", "https://cdn.shopify.com/t.jpg", "active", ""],
			["tee", "", "", "", "Medium", "", "Red", "T1", "22", "111", "", "https://cdn.shopify.com/r.jpg", "", ""],
			["old", "Old", "", "Title", "Default Title", "", "", "O1", "5", "", "", "", "draft", ""],
			["ring", "Ring", "", "Metal", "Gold", "", "", "R1", "5", "", "", "", "active", ""],
			["ring", "", "", "", "Silver", "", "", "R2", "5", "", "", "", "", ""],
			["free", "Free", "", "Title", "Default Title", "", "", "F1", "0", "", "", "", "active", ""],
			["again", "Again", "", "Title", "Default Title", "", "", "m1", "5", "", "", "", "active", ""],
		)
		mug, tee = products
		self.assertEqual((mug["sku"], mug["price"], mug["barcode"], len(mug["pictures"])), ("FS-M1", 12.5, "111", 2))
		self.assertEqual(mug["description"], "Hand made\niBlue")
		self.assertEqual((tee["sku"], tee["options"], tee["price"]), ("FS-TEE", ["Size", "Color"], 20))
		self.assertEqual([(v["sku"], v["values"], v["barcode"], v.get("pictures")) for v in tee["variants"]],
		                 [("FS-T1-S-GREY", ["S", "Grey"], "", None), ("FS-T1-M-RED", ["M", "Red"], "", ["https://cdn.shopify.com/r.jpg"])])
		self.assertEqual([s["name"] for s in skipped], ["Old", "Ring", "Free", "Again"])
		self.assertIn("Metal is not an option", skipped[1]["reason"])

	def test_newer_export(self):
		self.s.add("Consignor Product", name="FS-HERE")
		products, skipped = self.read(
			self.NEW,
			["Candle", "candle", "", "Material", "Soy", "", "18", "222; 333", "", "Active"],
			["Here", "here", "", "Title", "Default Title", "HERE", "18", "", "", "Active"],
			["Soap", "soap", "x", "Scent", "Rose", "", "8", "", "", "Active"],
			["", "soap", "", "", "Mint", "", "8", "", "", ""],
			["Boot", "boot", "x", "Size", "44", "B1", "80", "", "", "Active"],
			["", "boot", "", "", "45", "B2", "80", "", "", ""],
		)
		candle, soap, boot = products
		self.assertEqual((candle["sku"], candle["barcode"], candle["options"]), ("FS-CANDLE", "222", []))
		self.assertEqual(candle["description"], "Candle\nMaterial: Soy")
		self.assertEqual([v["sku"] for v in soap["variants"]], ["FS-SOAP-ROSE", "FS-SOAP-MINT"])
		self.assertEqual([s["name"] for s in skipped], ["Here"])
		self.assertEqual([v["values"] for v in boot["variants"]], [["44"], ["45"]])

	def test_staff_upload_keeps_its_skus(self):
		rows = [self.NEW, ["Mug", "mug", "x", "Title", "Default Title", "M 1", "8", "", "", "Active"],
		        ["Cup", "cup", "x", "Title", "Default Title", "", "8", "", "", "Active"]]
		products, _skipped = self.shopify.read_shopify(rows, "a@example.com", keep_sku=True)
		self.assertEqual([p["sku"] for p in products], ["M 1", "FS-CUP"])

	def test_only_shopify_pictures_are_opened(self):
		for url in ("http://cdn.shopify.com/a.jpg", "https://cdn.shopify.com.evil.test/a.jpg", "https://localhost/a.jpg",
		            "https://x@cdn.shopify.com/a.jpg", "https://cdn.shopify.com:8000/a.jpg", ""):
			with mock.patch.dict(sys.modules, {"requests": mock.Mock(), "PIL": mock.Mock()}):
				with self.assertRaisesRegex(ValidationError, "stored by Shopify"):
					self.shopify.download_picture(url)


class SellOnlineTests(OfflineTest):
	def test_consignor_chooses_and_staff_save_the_address(self):
		self.consignment()
		portal = importlib.import_module("retail_consignor_management.portal")
		product = self.s.find("Consignor Product", "SKU-1")[0]
		product.save = lambda ignore_permissions=False: None
		with mock.patch.object(portal, "require_consignor_user", lambda: "artist@example.com"):
			with self.assertRaisesRegex(ValidationError, "chosen for the website"):
				portal.set_online_url("SKU-1", "https://shop.test/mug")
			self.f.user_roles = ["Consignor"]
			portal.set_sell_online("SKU-1", "1")
			self.assertEqual(product.can_be_sold_online, 1)
			with self.assertRaises(PermissionError_):
				portal.set_online_url("SKU-1", "https://shop.test/mug")
			self.f.user_roles = ["Consignor Manager"]
			portal.set_online_url("SKU-1", "https://shop.test/mug")
			self.assertEqual(product.online_url, "https://shop.test/mug")
		with mock.patch.object(portal, "require_consignor_user", lambda: "other@example.com"):
			self.f.user_roles = ["Consignor"]
			with self.assertRaises(PermissionError_):
				portal.set_sell_online("SKU-1", 0)


class ContractTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.contract = importlib.import_module("retail_consignor_management.contract")
		self.url = "/private/files/contract.pdf"
		for name in ("a@example.com", "b@example.com"):
			self.s.add("Store Consignor", name=name, portal_user=name, contract=self.url)
			file = self.s.add("File", name=f"FILE-{name}", file_url=self.url, file_name=f"{name}.pdf",
			                  attached_to_doctype="Store Consignor", attached_to_name=name)
			object.__setattr__(file, "get_content", lambda name=name: name)
		self.f.local = types.SimpleNamespace(response=D())

	def test_consignor_only_gets_their_own_contract(self):
		self.f.session.user, self.f.user_roles = "a@example.com", ["Consignor"]
		self.contract.download_contract("b@example.com")
		self.assertEqual(self.f.local.response.filecontent, "a@example.com")
		self.f.user_roles = ["Consignor Manager"]
		self.contract.download_contract("b@example.com")
		self.assertEqual(self.f.local.response.filecontent, "b@example.com")
		self.f.session.user, self.f.user_roles = "stranger@example.com", []
		with self.assertRaises(self.f.DoesNotExistError):
			self.contract.download_contract("b@example.com")

	def test_consignor_cannot_change_the_contract(self):
		file = self.s.find("File")[0]
		self.f.session.user = "a@example.com"
		for role, allowed in (("Consignor", False), ("Consignor Manager", True)):
			self.f.user_roles = [role]
			self.assertEqual(self.contract.has_file_permission(file, "delete"), allowed)
			self.assertTrue(self.contract.has_file_permission(file, "read"))
		self.f.session.user, self.f.user_roles = "b@example.com", ["Consignor"]
		self.assertFalse(self.contract.has_file_permission(file, "read"))
		self.f.session.user, self.f.user_roles = "stranger@example.com", []
		self.assertFalse(self.contract.has_file_permission(file, "read"))
		self.f.user_roles = ["Store Manager"]
		with self.assertRaises(PermissionError_):
			self.contract.save_contract("a@example.com", self.url)


class SalesChartTests(OfflineTest):
	def test_every_role_of_the_report_can_open_it(self):
		app = ROOT / "retail_consignor_management/retail_consignor_management"
		report = json.loads((app / "report/consignor_sales/consignor_sales.json").read_text())
		doctype = json.loads((app / "doctype/consignor_product_sale/consignor_product_sale.json").read_text())
		allowed = {p["role"] for p in doctype["permissions"] if p.get("read") and p.get("report")}
		self.assertLessEqual({"Consignor Manager", "Store Manager", "Sales Associate"}, allowed)
		self.assertLessEqual({r["role"] for r in report["roles"]} - allowed, {"Consignor User"})  # portal only

	def test_every_period_is_on_the_line(self):
		report = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		rows = [D(sale_date="2026-12-01", retail_amount=10), D(sale_date="2026-12-03", retail_amount=5),
		        D(sale_date="2026-12-03", retail_amount=2.5)]
		self.assertEqual(
			report.sales_over_time(rows, "2026-12-01", "2026-12-04"),
			(["2026-12-01", "2026-12-02", "2026-12-03", "2026-12-04"], [10, 0, 7.5, 0]),
		)
		labels, amounts = report.sales_over_time(rows, "2026-08-15", "2026-12-31")
		self.assertEqual(labels, ["2026-08", "2026-09", "2026-10", "2026-11", "2026-12"])
		self.assertEqual(amounts, [0, 0, 0, 0, 17.5])

	def test_sale_is_recorded_while_an_edited_product_waits_for_approval(self):
		self.consignment(stock=5)
		self.s.find("Consignor Product", "SKU-1")[0]["approval_status"] = "Pending Manager Approval"
		self.assertEqual(self.pos.get_consignor_product_for_item("SKU-1").name, "SKU-1")


class ConsignorLinkTests(OfflineTest):
	"""Page addresses and pickers carry the consignor's code, never the email address that names the record."""

	def setUp(self):
		super().setUp()
		self.sku = importlib.import_module("retail_consignor_management.sku")
		self.s.add("Store Consignor", name="a@example.com", email_id="a@example.com", brand_name="Artist", prefix="ART")
		self.s.add("Store Consignor", name="old@example.com", email_id="old@example.com", brand_name="Old", prefix=None)

	def test_codes_and_older_email_links_find_the_consignor(self):
		codes = self.sku.get_link_codes()
		self.assertEqual(codes["a@example.com"], "ART")
		self.assertNotIn("@", codes["old@example.com"])
		for name, code in codes.items():
			self.assertEqual(self.sku.find_consignor(code), name)
			self.assertEqual(self.sku.find_consignor(name), name)
		for value in ("", None, "NOPE", "ref-", "nobody@example.com"):
			self.assertIsNone(self.sku.find_consignor(value))

	def test_templates_do_not_put_the_record_name_in_values_or_addresses(self):
		app = ROOT / "retail_consignor_management"
		for page in [*app.glob("www/**/*.html"), *app.glob("templates/**/*.html")]:
			text = page.read_text(encoding="utf-8")
			self.assertNotRegex(text, r'value="\{\{ c\.name', page.name)
			self.assertNotRegex(text, r"[?;]consignor=\{\{ \(?(r\.)?consignor(_name)?\b", page.name)

	def test_download_takes_a_code_and_an_unknown_one_finds_nothing(self):
		self.f.local = types.SimpleNamespace(response=D())
		self.f.user_roles = ["Consignor Manager"]
		downloads = importlib.import_module("retail_consignor_management.downloads")
		seen = []
		with mock.patch.object(downloads, "execute", lambda filters: seen.append(filters["consignor"]) or (None, [])):
			for value in ("ART", "a@example.com", "NOPE", None):
				downloads.download_sales("2026-12-01", "2026-12-31", consignor=value)
		self.assertEqual(seen, ["a@example.com", "a@example.com", "NOPE", None])

	def test_sales_csv_names_the_brand_not_the_email(self):
		self.f.local = types.SimpleNamespace(response=D())
		self.f.user_roles = ["Sales Associate"]
		downloads = importlib.import_module("retail_consignor_management.downloads")
		sales = [D(consignor=c, quantity=1) for c in ("a@example.com", "gone@example.com", None)]
		with mock.patch.object(downloads, "execute", lambda filters: (None, sales)):
			downloads.download_sales("2026-12-01", "2026-12-31")
		text = self.f.local.response.filecontent.decode("utf-8-sig")
		self.assertIn("Artist", text)
		self.assertIn("Unknown consignor", text)
		self.assertNotIn("@", text)


class DownloadAndSummaryTests(OfflineTest):
	BASE = "retail_consignor_management.retail_consignor_management.report."

	def setUp(self):
		super().setUp()
		self.f.local = types.SimpleNamespace(response=D())
		self.downloads = importlib.import_module("retail_consignor_management.downloads")

	def rows(self):
		import csv

		return list(csv.reader(io.StringIO(self.f.local.response.filecontent.decode("utf-8-sig"))))

	def report(self, **values):
		return self.s.add(
			"Consignor Sales Report", name="CSR-1", email_id="artist@example.com", consignor_name="Artist",
			month_of_sales="2026-12", total_month_sales=-40, total_payment_to_consignor=-20,
			summary_of_consignor_sales=[D(product_sku="SKU-1", product_name="=HYPERLINK(1)", quantity_sold=-1,
			                              unit_price=40, total_amount=-40, consignor_share=-20, store_share=-20)], **values)

	def test_text_never_becomes_a_formula_but_numbers_stay_numbers(self):
		text = self.downloads.to_csv([["=1+1", "@x", "-5", -5, None, "Caf\u00e9"]]).decode("utf-8-sig").strip()
		self.assertEqual(text, "'=1+1,'@x,'-5,-5,,Caf\u00e9")

	def test_monthly_report_is_only_for_its_consignor_and_staff(self):
		self.report()
		self.s.add("Store Consignor", name="artist@example.com", portal_user="artist@example.com")
		self.s.add("Store Consignor", name="other@example.com", portal_user="other@example.com")
		for user, roles, allowed in (
			("staff@example.com", ["Consignor Manager"], True),
			("artist@example.com", ["Consignor"], True),
			("other@example.com", ["Consignor"], False),
			("someone@example.com", ["Employee"], False),
			("Guest", ["Guest"], False),
		):
			self.f.session.user, self.f.user_roles = user, roles
			self.f.local.response = D()
			if allowed:
				self.downloads.download_monthly_report("CSR-1")
				self.assertEqual(self.rows()[-1], ["SKU-1", "'=HYPERLINK(1)", "-1", "40", "-40", "-20", "-20", "", "", "", ""])
			else:
				with self.assertRaises(PermissionError_):
					self.downloads.download_monthly_report("CSR-1")
				self.assertIsNone(self.f.local.response.filecontent)

	def test_sales_download_has_every_sale_and_hides_the_consignor_column_from_consignors(self):
		sales = [D(sale_date="2026-12-01", invoice_number=f"POS-{n}", consignor="artist@example.com", sku="SKU-1",
		           product_name="Ring", quantity=1, retail_amount=40, consignor_share=20) for n in range(600)]
		with mock.patch.object(self.downloads, "execute", lambda filters: ([], sales)):
			self.downloads.download_sales("2026-12-01", "2026-12-31")
			self.assertEqual(len(self.rows()), 601)
			self.assertIn("Consignor", self.rows()[0])
			with mock.patch.object(self.downloads, "get_allowed_consignor", lambda: "artist@example.com"):
				self.downloads.download_sales("2026-12-01", "2026-12-31")
			self.assertNotIn("Consignor", self.rows()[0])
			self.assertEqual(len(self.rows()[1]), len(self.rows()[0]))

	def test_summary_adds_up_each_consignor(self):
		module = importlib.import_module(self.BASE + "consignor_sales_summary.consignor_sales_summary")
		self.s.add("Store Consignor", name="a@example.com", brand_name="A", account_balance=12.5)
		sales = [D(consignor="a@example.com", quantity=2, retail_amount=80, consignor_share=40),
		         D(consignor="a@example.com", quantity=-1, retail_amount=-40, consignor_share=-20),
		         D(consignor="gone@example.com", quantity=1, retail_amount=99.99, consignor_share=60)]
		with mock.patch.object(module, "get_sales", lambda filters: ([], sales)):
			_columns, data, _message, chart = module.execute({})
			self.assertEqual([r.consignor for r in data], ["gone@example.com", "a@example.com"])
			first = data[1]
			self.assertEqual((first.quantity, first.retail_amount, first.consignor_share, first.store_share,
			                  first.account_balance), (1, 40, 20, 20, 12.5))
			self.assertEqual(chart["data"]["labels"], ["gone@example.com", "A"])
			self.f.user_roles = ["Consignor"]
			with self.assertRaises(PermissionError_):
				module.execute({})

	def test_downloads_only_use_fields_that_exist(self):
		"""A misspelt or renamed field would silently be blank in the file."""
		module = ROOT / "retail_consignor_management/retail_consignor_management/doctype"
		source = (ROOT / "retail_consignor_management/downloads.py").read_text().split("def to_csv")[1]
		for prefix, doctype in (("report", "consignor_sales_report"), ("row", "consignor_sales_report_detail")):
			known = {f["fieldname"] for f in json.loads((module / doctype / f"{doctype}.json").read_text())["fields"]}
			used = set(re.findall(rf"\b{prefix}\.(\w+)", source))
			self.assertTrue(used)
			self.assertFalse(used - known - {"name"}, doctype)

	def test_inventory_values_what_is_in_stock(self):
		module = importlib.import_module(self.BASE + "consignor_inventory.consignor_inventory")
		wh = self.consignment(rate=60, stock=3)
		self.s.find("Consignor Product", "SKU-1")[0].has_variants = 0
		self.s.add("Consignor Product", name="EMPTY", email_id="artist@example.com", has_variants=0, qty_on_hand=0)
		self.assertEqual(len(module.execute({"include_empty": 1})[1]), 2)
		for filters in ({}, {"outlet": wh}):
			(row,) = module.execute(filters)[1]
			self.assertEqual((row.product, row.quantity, row.retail_value, row.consignor_share), ("SKU-1", 3, 120, 72))
			self.assertEqual(row.outlets, "Stores: 3")
		self.assertEqual(module.execute({"outlet": "Elsewhere"})[1], [])
		product = self.s.find("Consignor Product", "SKU-1")[0]
		product.update(product_sell_price=30, original_price=40, discount_percent=25)  # the store's discount
		(row,) = module.execute({})[1]
		self.assertEqual((row.retail_value, row.consignor_share), (90, 72))
		self.s.find("Store Consignor", "artist@example.com")[0].brand_name = "Artist"
		with mock.patch.object(self.f, "has_permission", lambda *args, **kwargs: False):  # a Sales Associate
			self.f.user_roles = ["Sales Associate"]
			for value, count in ((None, 1), ("Artist", 1), ("artist@example.com", 0), ("Nobody", 0)):
				columns, data = module.execute({"consignor": value})[:2]
				self.assertEqual(len(data), count, value)
				self.assertNotIn("@", str([columns, data]))
			self.assertEqual(module.get_consignor_names(), ["Artist"])
		self.f.user_roles = ["Consignor"]
		with self.assertRaises(PermissionError_):
			module.get_consignor_names()
		self.f.user_roles = ["Consignor"]
		with self.assertRaises(PermissionError_):
			module.execute({})


class ReportEmailTests(OfflineTest):
	"""Today is 2027-02-01, so January is the month to send."""

	def setUp(self):
		super().setUp()
		self.emails = importlib.import_module("retail_consignor_management.report_emails")
		self.f.are_emails_muted = lambda: True
		self.f.render_template = lambda path, context: str(context["report"].email_id)
		self.f.sendmail = lambda **kwargs: self.f.emails.append(kwargs) or D(sender="store@example.com")
		self.f.get_traceback = lambda: "traceback"
		self.f.db.commit = self.f.db.rollback = lambda: None
		self.f.db.set_single_value = lambda dt, field, value, **kwargs: self.settings.update({field: value})
		self.settings = Doc(self.s, doctype="Consignor Settings", auto_send_reports=1, auto_send_day=1)
		self.settings["has_value_changed"] = lambda field: True
		self.f.get_single = lambda doctype: self.settings
		self.sales = {}
		for target, value in (("get_month_sales", lambda month: self.sales), ("get_consignors_with_fees", lambda month: set())):
			patcher = mock.patch.object(self.emails, target, value)
			patcher.start()
			self.addCleanup(patcher.stop)

	def add(self, code, month="2027-01", **consignor):
		name = f"{code}@example.com"
		self.s.add("Store Consignor", **{"name": name, "email_id": name, "brand_name": code, "enabled": 1, **consignor})
		self.sales[name] = [D(retail_amount=40, consignor_share=20)]
		return self.s.add(
			"Consignor Sales Report", name=f"CSR-{code}", email_id=name, consignor_name=code, month_of_sales=month,
			total_month_sales=40, total_payment_to_consignor=20, report_status="New", summary_of_consignor_sales=[],
		)

	def recipients(self):
		return [email["recipients"] for email in self.f.emails]

	def test_a_report_goes_to_its_own_consignor_once(self):
		report = self.add("a")
		self.add("b")
		self.emails.send_report("CSR-a")
		self.assertEqual(self.recipients(), [["a@example.com"]])
		self.assertIn(b"CSR", self.f.emails[0]["attachments"][0]["fname"].encode())
		self.assertEqual((report.report_sent, report.report_status, report.sent_to, report.sent_by),
		                 (1, "Sent", "a@example.com", "staff@example.com"))
		with self.assertRaisesRegex(ValidationError, "already been sent"):
			self.emails.send_report("CSR-a")
		self.assertEqual(len(self.f.emails), 1)
		self.emails.send_report("CSR-a", resend=1)
		self.assertEqual(len(self.f.emails), 2)

	def test_send_all_leaves_out_sent_changed_and_unreachable_ones(self):
		for code in ("ok", "changed", "sent", "unchosen"):
			self.add(code)
		self.add("off", enabled=0)
		self.add("bad", email_id="not an address")
		self.sales["changed@example.com"].append(D(retail_amount=10, consignor_share=5))
		self.s.find("Consignor Sales Report", "CSR-sent")[0].report_sent = 1
		names = ["CSR-ok", "CSR-changed", "CSR-sent", "CSR-off", "CSR-bad"]
		result = self.emails.send_reports("2027-01", json.dumps(names))
		self.assertEqual(self.recipients(), [["ok@example.com"]])
		self.assertEqual((result["sent"], result["skipped"], result["failed"]), (1, ["bad", "changed", "off"], []))

	def test_one_failure_does_not_stop_the_others(self):
		self.add("a")
		self.add("b")

		def sendmail(**kwargs):
			if kwargs["recipients"] == ["a@example.com"]:
				return None  # unsubscribed
			self.f.emails.append(kwargs)
			return D(sender="store@example.com")

		self.f.sendmail = sendmail
		result = self.emails.send_reports("2027-01", ["CSR-a", "CSR-b"])
		self.assertEqual((result["sent"], result["failed"]), (1, ["a"]))
		self.assertFalse(self.s.find("Consignor Sales Report", "CSR-a")[0].report_sent)

	def test_only_consignor_managers_and_only_finished_months(self):
		self.add("a", month="2027-02")
		with self.assertRaisesRegex(ValidationError, "isn't over yet"):
			self.emails.send_report("CSR-a")
		for role in ("Consignor", "Store Associate", "Store Manager"):
			self.f.user_roles = [role]
			for call in (lambda: self.emails.send_report("CSR-a"), lambda: self.emails.send_reports("2027-01", []),
			             lambda: self.emails.prepare_reports("2027-01")):
				with self.assertRaises(PermissionError_):
					call()
		self.assertEqual(self.f.emails, [])

	def clock(self, day, hour=12):
		import datetime
		from zoneinfo import ZoneInfo

		now = datetime.datetime(2027, 2, day, hour, tzinfo=ZoneInfo("America/Edmonton"))
		patcher = mock.patch.object(self.emails, "get_store_datetime", lambda: now)
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_automatic_sending_is_on_by_default_can_be_turned_off_and_sends_once(self):
		path = ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_settings/consignor_settings.json"
		fields = {f["fieldname"]: f for f in json.loads(path.read_text())["fields"]}
		self.assertEqual(fields["auto_send_reports"]["default"], "1")
		self.assertEqual(fields["auto_send_day"]["default"], "1")
		report = self.add("a")
		self.settings.auto_send_reports = 0
		self.clock(1)
		self.emails.send_scheduled_reports()
		self.assertEqual(self.f.emails, [])
		self.settings.update(auto_send_reports=1, auto_send_day=3)
		self.clock(2)
		self.emails.send_scheduled_reports()
		self.assertEqual(self.f.emails, [])
		self.clock(3)
		self.emails.send_scheduled_reports()
		self.assertEqual((len(self.f.emails), self.settings.auto_sent_month), (1, "2027-01"))
		report.update(report_sent=0, report_status="New")
		self.emails.send_scheduled_reports()
		self.assertEqual(len(self.f.emails), 1)

	def test_turning_it_on_late_waits_for_next_month(self):
		self.add("a")
		self.clock(1, 4)
		self.emails.validate_settings(self.settings)
		self.assertFalse(self.settings.auto_sent_month)  # before 5:00 AM on the 1st, today's run still sends
		self.clock(1, 12)
		self.emails.validate_settings(self.settings)
		self.assertEqual(self.settings.auto_sent_month, "2027-01")
		self.clock(2)
		self.emails.send_scheduled_reports()
		self.assertEqual(self.f.emails, [])


class PortalStyleTests(unittest.TestCase):
	def test_every_page_uses_the_shared_stylesheet(self):
		app = ROOT / "retail_consignor_management"
		css = (app / "public/css/consignor_portal.css").read_text()
		known = set(re.findall(r"\.(cx-[\w-]+)", css))
		for page in [*app.glob("www/**/*.html"), *app.glob("templates/**/*.html")]:
			text = page.read_text()
			self.assertNotIn("<style", text, page.name)
			self.assertNotRegex(text, r"class=\"(table|btn|form-control)\b", page.name)
			used = {c for group in re.findall(r'class="([^"]*)"', text) for c in re.findall(r"cx-[\w-]+", group)}
			self.assertFalse(used - known, f"{page.name}: {used - known}")


class OrderImportTests(OfflineTest):
	def load(self, text, order_type="Dropoff", filename="order.csv"):
		module = importlib.import_module("retail_consignor_management.order_import")
		rows, error = module.read_rows(filename, io.BytesIO(text.encode("utf-8-sig")))
		return ([], [error]) if error else module.match_rows(rows, "artist@example.com", order_type)

	def setUp(self):
		super().setUp()
		self.consignment(stock=4)
		self.s.add("Consignor Product", name="NEW-1", product_sku="NEW-1", email_id="artist@example.com",
		           approval_status="Pending Manager Approval")
		self.s.add("Consignor Product", name="OTHER", product_sku="OTHER", email_id="other@example.com",
		           approval_status="Approved")

	def test_rows_are_matched_and_repeats_added(self):
		self.assertEqual(self.load("SKU,Qty\r\nsku-1,2\r\n,\r\nSKU-1,1\r\n"), ([{"product": "SKU-1", "qty": 3}], []))
		self.assertEqual(self.load("Quantity;Sku\n2;SKU-1\n"), ([{"product": "SKU-1", "qty": 2}], []))

	def test_each_bad_row_is_reported(self):
		_items, errors = self.load("SKU,Qty\nNOPE,1\nOTHER,1\nNEW-1,1\nSKU-1,1.5\nSKU-1,-2\nSKU-1,\n,3\n")
		self.assertEqual([e.split(":")[0] for e in errors], [f"Row {n}" for n in range(2, 9)])

	def test_file_problems(self):
		self.assertIn("column names", self.load("Code,Count\nSKU-1,1\n")[1][0])
		self.assertIn("no products", self.load("SKU,Qty\n")[1][0])
		self.assertIn("CSV or Excel", self.load("x", filename="order.pdf")[1][0])

	def test_return_cannot_exceed_stock(self):
		self.assertEqual(self.load("SKU,Qty\nSKU-1,4\n", "Return")[1], [])
		self.assertIn("only 4 on hand", self.load("SKU,Qty\nSKU-1,3\nSKU-1,2\n", "Return")[1][0])


class LedgerTests(OfflineTest):
	def test_backdated_entry_corrects_later_holdings(self):
		ledger = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry"
		)
		self.s.add("Consignor Product", name="SKU-A", email_id="a", has_variants=0, qty_on_hand=7)
		self.s.add("Consignor Ledger Entry", name="B", consignor="a", posting_date="2027-01-01", qty=10)
		self.s.add("Consignor Ledger Entry", name="A", consignor="a", posting_date="2027-01-05", qty=-3, qty_holding=-3)
		self.assertEqual(ledger.recalculate_holdings("a"), {"B": 10, "A": 7})
		self.assertEqual([e.qty_holding for e in self.s.find("Consignor Ledger Entry")], [10, 7])

	def test_opening_stock_is_included_in_ledger_holding(self):
		# Migrated stock never wrote a ledger row. Alijuna-style: 144 on hand, ledger movements -23.
		ledger = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry"
		)
		self.s.add("Consignor Product", name="ALI-1", email_id="alijuna", has_variants=0, qty_on_hand=144)
		self.s.add("Consignor Ledger Entry", name="SALE", consignor="alijuna", posting_date="2026-12-10", qty=-23, qty_holding=-23)
		self.assertEqual(ledger.get_opening_holding("alijuna"), 167)
		self.assertEqual(ledger.recalculate_holdings("alijuna"), {"SALE": 144})
		self.assertEqual(self.s.find("Consignor Ledger Entry", "SALE")[0].qty_holding, 144)

	def test_portal_stock_follows_warehouse_bins(self):
		outlets = importlib.import_module("retail_consignor_management.outlets")
		wh = self.consignment(stock=0)
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 1
		examples = (
			("ALI-SurrealB-B", -3, 0),
			("AJFM-WPS", 3, 7),
			("AJFM-GC-44", 0, 2),
		)
		for sku, portal_qty, warehouse_qty in examples:
			self.s.add("Item", name=sku)
			self.s.add(
				"Consignor Product", name=sku, item=sku, email_id="artist@example.com",
				has_variants=0, qty_on_hand=portal_qty, product_sell_price=10,
			)
			if warehouse_qty:
				self.s.move_stock(sku, wh, warehouse_qty)
			row = D(name=sku, item=sku, qty_on_hand=portal_qty)
			outlets.apply_warehouse_stock([row])
			self.assertEqual(row.qty_on_hand, warehouse_qty, sku)
			self.assertEqual(outlets.get_product_holding(sku), warehouse_qty, sku)

	def test_same_day_ledger_rows_sort_by_time_then_creation(self):
		ledger = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_ledger_entry.consignor_ledger_entry"
		)
		rows = [
			D(name="late", posting_date="2026-12-10", posting_time="15:00:00", creation="2026-12-10 15:00:01"),
			D(name="early", posting_date="2026-12-10", posting_time="09:00:00", creation="2026-12-10 16:00:00"),
			D(name="tie-b", posting_date="2026-12-10", posting_time="09:00:00", creation="2026-12-10 09:00:02"),
			D(name="tie-a", posting_date="2026-12-10", posting_time="09:00:00", creation="2026-12-10 09:00:01"),
		]
		self.assertEqual(
			[row.name for row in ledger.sort_ledger_entries(rows)],
			["tie-a", "tie-b", "early", "late"],
		)
		self.assertEqual(
			[row.name for row in ledger.sort_ledger_entries(rows, reverse=True)],
			["late", "early", "tie-b", "tie-a"],
		)


class SalesDisplayTests(OfflineTest):
	def test_outlet_label_prefers_the_readable_name(self):
		outlets = importlib.import_module("retail_consignor_management.outlets")
		self.s.add("Warehouse", name="CFM West - CGS", warehouse_name="CFM West")
		self.s.add("Consignor Product Sale", name="SALE-1", outlet_external_id="OUTLET-998877", outlet_name="CFM South")
		self.assertEqual(outlets.get_sale_outlet_label("CFM West - CGS"), "CFM West")
		self.assertEqual(outlets.get_sale_outlet_label("OUTLET-998877", "CFM South"), "CFM South")
		self.assertEqual(outlets.get_sale_outlet_label("OUTLET-998877"), "CFM South")

	def test_sales_page_shows_store_share_and_home_shows_product_name(self):
		sales = (ROOT / "retail_consignor_management/www/consignor_sales.html").read_text(encoding="utf-8")
		sales += (ROOT / "retail_consignor_management/www/consignor_sales.py").read_text(encoding="utf-8")
		home = (ROOT / "retail_consignor_management/www/consignor/home.html").read_text(encoding="utf-8")
		self.assertIn("Store share", sales)
		self.assertIn("product_label", home)
		report = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales"
		)
		totals = report.get_totals([D(quantity=1, retail_amount=40, consignor_share=20)])
		self.assertEqual(totals["store_share"], 20)

	def test_recent_sale_label_includes_the_product_name(self):
		home = importlib.import_module("retail_consignor_management.www.consignor.home")
		self.s.add("Consignor Product", name="ALI-SurrealB-B", product_name="Surreal Bowl", product_sku="ALI-SurrealB-B")
		label = home.get_recent_sale_label(D(remarks="Sale of ALI-SurrealB-B x 1", reference_doctype="POS Invoice", reference_name="POS-1"))
		self.assertEqual(label, "Surreal Bowl (ALI-SurrealB-B)")


class PublicUrlTests(OfflineTest):
	def test_public_url_prefers_host_name(self):
		from retail_consignor_management.site_url import public_url

		self.f.local = D(conf=D(host_name="https://consign.craftedgoods.ca"))
		self.f.conf = self.f.local.conf
		self.assertEqual(public_url("/update-password?key=abc"), "https://consign.craftedgoods.ca/update-password?key=abc")
		self.assertNotIn("localhost", public_url("/update-password?key=abc"))

	def test_notification_email_has_no_built_in_address(self):
		"""Nothing site-specific is hard-coded: the address is set in Consignor Settings on each site."""
		settings = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_settings/consignor_settings.json").read_text()
		)
		field = next(f for f in settings["fields"] if f["fieldname"] == "applicant_notification_email")
		self.assertNotIn("default", field)
		terms = next(f for f in settings["fields"] if f["fieldname"] == "terms_email_enabled")
		self.assertEqual(terms["default"], "0")
		install = (ROOT / "retail_consignor_management/install.py").read_text()
		self.assertNotIn("craftedgoods.ca", install)

	def test_standard_email_footer_is_replaced_when_it_is_still_erpnext(self):
		from retail_consignor_management.welcome import brand_email_footer

		FOOTER = ensure_seeded(self)["footer"]
		self.assertEqual(FOOTER, seed_data()["previous_email_footer"])

		self.s.singles[("System Settings", "disable_standard_email_footer")] = 0
		self.s.singles[("System Settings", "email_footer_address")] = ""
		self.s.defaults["disable_standard_email_footer"] = "0"
		brand_email_footer()
		self.assertEqual(self.s.singles[("System Settings", "disable_standard_email_footer")], 1)
		self.assertEqual(self.s.defaults["disable_standard_email_footer"], 1)
		self.assertEqual(self.s.singles[("System Settings", "email_footer_address")], FOOTER)
		self.assertEqual(self.s.defaults["email_footer_address"], FOOTER)
		# A previous migrate could write the single and leave the default Frappe reads at 0.
		self.s.singles[("System Settings", "disable_standard_email_footer")] = 1
		self.s.defaults["disable_standard_email_footer"] = "0"
		brand_email_footer()
		self.assertEqual(self.s.defaults["disable_standard_email_footer"], 1)
		self.s.singles[("System Settings", "email_footer_address")] = "Our own footer"
		self.s.singles[("System Settings", "disable_standard_email_footer")] = 0
		self.s.defaults["disable_standard_email_footer"] = "0"
		self.s.defaults["email_footer_address"] = "Our own footer"
		brand_email_footer()
		self.assertEqual(self.s.singles[("System Settings", "email_footer_address")], "Our own footer")
		self.assertEqual(self.s.defaults["email_footer_address"], "Our own footer")

	def test_welcome_email_is_branded_and_uses_the_public_url(self):
		from retail_consignor_management.welcome import send_portal_welcome, welcome_subject

		self.f.local = D(conf=D(host_name="https://consign.craftedgoods.ca"))
		self.f.conf = self.f.local.conf
		user = self.s.add("User", name="new@example.com", email="new@example.com", first_name="Ann")
		user.db_set = lambda key, value=None, update_modified=True: user.update(key if isinstance(key, dict) else {key: value})
		self.assertEqual(welcome_subject(), "Welcome to the Consignor Portal")
		ensure_seeded(self)
		self.assertEqual(welcome_subject(), "Welcome to Crafted Goods")
		send_portal_welcome(user)
		self.assertEqual(len(self.f.emails), 1)
		self.assertIn("Welcome to Crafted Goods", self.f.emails[0]["message"])
		self.assertNotIn("Welcome to Frappe", self.f.emails[0]["message"])
		self.assertIn("https://consign.craftedgoods.ca/update-password?key=", self.f.emails[0]["message"])


class BrandingTests(OfflineTest):
	def test_portal_uses_configured_brand_and_readable_muted_text(self):
		css = (ROOT / "retail_consignor_management/public/css/consignor_portal.css").read_text(encoding="utf-8")
		js = (ROOT / "retail_consignor_management/public/js/consignor_portal.js").read_text(encoding="utf-8")
		portal = (ROOT / "retail_consignor_management/portal.py").read_text(encoding="utf-8")
		self.assertIn("brand_names()", portal)
		self.assertIn("siteBrand.logo", js)
		self.assertNotIn("crafted_logo_full.svg", js)
		self.assertIn("#436581", css)
		self.assertIn("--cx-muted: #436581", css)
		self.assertNotIn("--cx-muted: var(--text-muted)", css)
		self.assertIn("navbar-toggler", css)
		self.assertIn('"Products"', js)
		self.assertIn('"Ledger"', js)
		self.assertTrue((ROOT / "retail_consignor_management/public/images/crafted_logo_full.svg").is_file())
		self.assertTrue((ROOT / "retail_consignor_management/public/images/crafted_logo_full_300.png").is_file())
		self.assertTrue((ROOT / "retail_consignor_management/public/fonts/Syne-700.ttf").is_file())
		self.assertTrue((ROOT / "retail_consignor_management/public/fonts/DMSans-400.ttf").is_file())


class PayoutClaimTests(OfflineTest):
	def test_home_does_not_advertise_a_store_credit_bonus_without_a_request_form(self):
		home = (ROOT / "retail_consignor_management/www/consignor/home.html").read_text(encoding="utf-8")
		payout = (ROOT / "retail_consignor_management/www/consignor_payout.html").read_text(encoding="utf-8")
		self.assertNotIn("bonus", home.lower())
		self.assertNotIn("store_credit_bonus", home)
		self.assertNotIn("request", payout.lower())
		self.assertNotIn("<form", payout.lower())


class TerminatedHomeTests(OfflineTest):
	def test_terminated_home_shows_terminated_state(self):
		home = (ROOT / "retail_consignor_management/www/consignor/home.html").read_text(encoding="utf-8")
		source = (ROOT / "retail_consignor_management/www/consignor/home.py").read_text(encoding="utf-8")
		self.assertIn("is_terminated", source)
		self.assertIn("Terminated", home)
		self.assertIn("active items", home)
		self.assertIn("{% if consignor_name and is_terminated %}", home)
		self.assertNotIn("157 active items", home)
		self.assertIn("{% if can_print_labels %}", home)
		self.assertIn('href="/label-creator"', home)
		self.assertIn("Print labels", home)
		self.assertIn("Labels for your products", home)


class PrintLabelsLinkTests(OfflineTest):
	def test_home_offers_print_labels_only_for_active_consignors_when_labels_app_is_installed(self):
		home = importlib.import_module("retail_consignor_management.www.consignor.home")
		self.consignment()
		self.s.find("Store Consignor", "artist@example.com")[0].update(
			portal_user="artist@example.com", consignor_status="Doing Business"
		)
		self.f.session.user = "artist@example.com"
		self.f.user_roles = ["Consignor"]
		self.f.get_single = lambda dt: D(minimum_payout_amount=0, enable_store_credit=0)

		context = D()
		home.get_context(context)
		self.assertFalse(context.can_print_labels)

		self.f.installed_apps = ["frappe", "erpnext", "hrms", "retail_store", "retail_labels"]
		context = D()
		home.get_context(context)
		self.assertTrue(context.can_print_labels)
		self.assertFalse(context.is_terminated)

		self.s.find("Store Consignor", "artist@example.com")[0].consignor_status = "Terminated"
		context = D()
		home.get_context(context)
		self.assertTrue(context.is_terminated)
		self.assertFalse(context.can_print_labels)

	def test_home_html_print_labels_tile_follows_can_print_labels(self):
		from jinja2 import ChoiceLoader, DictLoader, Environment, FileSystemLoader

		loader = ChoiceLoader([
			DictLoader({"templates/web.html": "{% block page_content %}{% endblock %}"}),
			FileSystemLoader(str(ROOT / "retail_consignor_management")),
		])
		env = Environment(loader=loader, autoescape=True)
		env.filters["json"] = json.dumps
		base = dict(
			consignor_name="artist@example.com",
			consignor_label="Alijuna",
			consignor_greeting="Carolina",
			product_count=1,
			dropoff_count=0,
			return_count=0,
			ledger_count=0,
			account_balance=0,
			sales_this_month=0,
			sales_last_month=0,
			total_inventory_value=0,
			active_products=0,
			minimum_payout=0,
			can_request_payout=False,
			can_create_product=True,
			can_transfer=False,
			can_adjust=False,
			can_see_ledger=True,
			can_see_sales=True,
			is_staff=False,
			expiring_soon=0,
			pending_discounts=0,
			pending_approval=0,
			sales_trend=[],
			recent_sales=[],
			store_credit=0,
			store_credit_enabled=False,
			has_pending_returns=False,
		)
		shown = env.get_template("www/consignor/home.html").render(**base, can_print_labels=True, is_terminated=False)
		self.assertIn('href="/label-creator"', shown)
		self.assertIn("Print labels", shown)
		self.assertIn("Labels for your products", shown)
		hidden = env.get_template("www/consignor/home.html").render(**base, can_print_labels=False, is_terminated=False)
		self.assertNotIn("/label-creator", hidden)
		terminated = env.get_template("www/consignor/home.html").render(
			**base, can_print_labels=False, is_terminated=True, consignor_status_display=D(colour="#8a3b3b", description="Ended")
		)
		self.assertNotIn("/label-creator", terminated)
		self.assertIn("Terminated", terminated)


class LandingPageTests(OfflineTest):
	def test_only_consignor_website_users_land_on_the_portal(self):
		perms = importlib.import_module("retail_consignor_management.permissions")
		self.s.add("User", name="artist@example.com", user_type="Website User")
		self.s.add("User", name="Administrator", user_type="System User")
		for user, roles, home, desk in (
			("artist@example.com", ["Consignor"], "consignor/home", False),
			("Administrator", ["Consignor", "System Manager"], None, True),
		):
			self.f.session.user, self.f.user_roles = user, roles
			self.assertEqual(perms.get_website_user_home_page(user), home)
			self.assertEqual(perms.check_app_permission(), desk)


	def test_consignor_is_sent_from_desk_to_the_portal(self):
		perms = importlib.import_module("retail_consignor_management.permissions")

		class Redirected(Exception):
			def __init__(self, response=None):
				self.response = response

		modules = {
			"werkzeug": types.ModuleType("werkzeug"),
			"werkzeug.exceptions": types.SimpleNamespace(HTTPException=Redirected),
			"werkzeug.utils": types.SimpleNamespace(redirect=lambda url: url),
		}
		self.s.add("User", name="artist@example.com", user_type="Website User")
		self.f.session.user, self.f.user_roles = "artist@example.com", ["Consignor"]

		def visit(path):
			self.f.local = types.SimpleNamespace(request=types.SimpleNamespace(path=path, method="GET"))
			perms.send_consignor_to_portal()

		with mock.patch.dict(sys.modules, modules):
			for path in ("/desk", "/app/", "/desk/consignor", "/apps"):
				with self.assertRaises(Redirected) as caught:
					visit(path)
				self.assertEqual(caught.exception.response, "/consignor/home")
			for path in ("/consignor/home", "/api/method/x", "/application"):
				visit(path)
			self.f.user_roles = ["Consignor Manager"]
			visit("/desk")


class PortalHomeAccessTests(OfflineTest):
	"""Issue #7: /consignor/home must not raise HTTP 500 for users who are not consignors."""

	def setUp(self):
		super().setUp()
		self.f.local = types.SimpleNamespace(flags=D())
		self.home = importlib.import_module("retail_consignor_management.www.consignor.home")

	def test_guest_is_sent_to_login(self):
		self.f.session.user = "Guest"
		self.f.user_roles = []
		with self.assertRaises(self.f.Redirect):
			self.home.get_context(D())
		self.assertEqual(self.f.local.flags.redirect_location, "/login?redirect-to=/consignor/home")

	def test_system_user_without_consignor_role_sees_access_denied(self):
		self.f.session.user = "desk@example.com"
		self.f.user_roles = ["Desk User"]
		context = D()
		self.home.get_context(context)
		self.assertTrue(context.access_denied)
		self.assertIn("Consignor role", context.access_message)
		html = (ROOT / "retail_consignor_management/www/consignor/home.html").read_text()
		self.assertIn("{% if access_denied %}", html)
		self.assertIn("Access denied", html)

	def test_consignor_without_linked_record_sees_access_denied(self):
		self.f.session.user = "artist@example.com"
		self.f.user_roles = ["Consignor"]
		context = D()
		self.home.get_context(context)
		self.assertTrue(context.access_denied)
		self.assertIn("No Store Consignor is linked", context.access_message)

	def test_staff_without_linked_consignor_can_open_home(self):
		for user, roles in (("Administrator", ["System Manager"]), ("manager@example.com", ["System Manager"])):
			self.f.session.user = user
			self.f.user_roles = roles
			context = D()
			self.home.get_context(context)
			self.assertFalse(context.get("access_denied"))
			self.assertTrue(context.is_staff)
			self.assertIsNone(context.consignor_name)
			self.assertEqual(context.product_count, 0)


class PosTests(OfflineTest):
	def invoice(self, doctype="POS Invoice", items=None, **values):
		return self.s.add(
			doctype,
			docstatus=1,
			posting_date="2027-02-01",
			items=items or [D(item_code="SKU-1", qty=2, amount=80)],
			**values,
		)

	def ledger(self):
		return self.s.find("Consignor Ledger Entry")

	def test_consolidated_invoice_is_not_posted_again(self):
		self.consignment(stock=5)
		self.pos.on_pos_invoice_submit(self.invoice())
		merged = self.invoice("Sales Invoice", is_consolidated=1)
		self.pos.on_sales_invoice_submit(merged)
		merged.docstatus = 2
		self.pos.on_sales_invoice_cancel(merged)
		self.assertEqual(len(self.ledger()), 1)
		self.assertEqual(self.s.find("Consignor Product", "SKU-1")[0].qty_on_hand, 3)

	def test_backfilled_sale_credits_nobody(self):
		self.consignment(stock=5)
		doc = self.invoice("Sales Invoice", is_backfilled_sale=1)
		self.pos.on_sales_invoice_submit(doc)
		doc.docstatus = 2
		self.pos.on_sales_invoice_cancel(doc)
		self.assertEqual(self.ledger(), [])
		self.assertEqual(self.s.find("Consignor Product", "SKU-1")[0].qty_on_hand, 5)

	def test_sale_uses_the_consignor_rate(self):
		for rate, share in ((60, 48), (0.6, 48), (0, 0)):
			self.f.reset()
			self.s = self.f.store
			self.consignment(rate=rate, stock=5)
			self.pos.on_sales_invoice_submit(self.invoice("Sales Invoice"))
			self.assertEqual(self.ledger()[0].amount, share)
			self.assertEqual(self.ledger()[0].reference_doctype, "Sales Invoice")

	def test_sale_goes_through_when_our_count_is_too_low(self):
		self.consignment(stock=1)
		product = self.s.find("Consignor Product", "SKU-1")[0]
		doc = self.invoice()
		self.pos.on_pos_invoice_submit(doc)
		self.assertEqual(product.qty_on_hand, -1)
		with self.assertRaisesRegex(ValidationError, "below zero"):
			self.stock.adjust_product_stock("SKU-1", -1)
		product.qty_on_hand = -5
		self.stock.adjust_product_stock("SKU-1", 2)  # a drop-off of a product below zero
		self.assertEqual(product.qty_on_hand, -3)

	def test_cancel_reverses_every_line_once_at_the_original_amount(self):
		self.consignment(rate=60, stock=5)
		self.s.add("Item", name="SKU-2")
		self.s.add(
			"Consignor Product", name="SKU-2", item="SKU-2", email_id="artist@example.com",
			approval_status="Approved", qty_on_hand=4, quantity_in_stock=4,
		)
		doc = self.invoice(items=[D(item_code="SKU-1", qty=2, amount=80), D(item_code="SKU-2", qty=1, amount=10)])
		self.pos.on_pos_invoice_submit(doc)
		self.s.find("Store Consignor")[0].consignor_rate = 40
		doc.docstatus = 2
		self.pos.on_pos_invoice_cancel(doc)
		self.pos.on_pos_invoice_cancel(doc)
		self.assertEqual(len(self.ledger()), 4)
		self.assertEqual(sum(e.amount for e in self.ledger()), 0)
		self.assertEqual([p.qty_on_hand for p in self.s.find("Consignor Product")], [5, 4])


class DailyJobTests(OfflineTest):
	def test_scheduled_method_exists(self):
		hooks = importlib.import_module("retail_consignor_management.hooks")
		for path in hooks.scheduler_events["daily"]:
			module, method = path.rsplit(".", 1)
			self.assertTrue(callable(getattr(importlib.import_module(module), method)))

	def test_pricing_job_hook_uses_the_nested_module(self):
		# Issue #6: the old hooks path named a module that does not exist.
		hooks = importlib.import_module("retail_consignor_management.hooks")
		wanted = "retail_consignor_management.retail_consignor_management.scheduled_tasks.process_consignment_pricing"
		self.assertIn(wanted, hooks.scheduler_events["daily"])
		self.assertNotIn(
			"retail_consignor_management.scheduled_tasks.process_consignment_pricing",
			hooks.scheduler_events["daily"],
		)
		self.assertTrue(
			(ROOT / "retail_consignor_management/retail_consignor_management/scheduled_tasks.py").is_file()
		)
		self.assertFalse((ROOT / "retail_consignor_management/scheduled_tasks.py").exists())
		self.assertTrue(callable(self.tasks.process_consignment_pricing))

	def test_expired_product_creates_a_valid_return(self):
		self.consignment(stock=3)
		product = self.s.find("Consignor Product", "SKU-1")[0]
		product.update(dropoff_date="2026-10-01", expiry_date="2027-01-01", expiry_status="Active", original_price=40)
		self.f.db.set_value = lambda dt, name, values: self.s.find(dt, name)[0].update(values)
		settings = D(expiry_action="Auto Return", expiry_warning_days=14)
		tiers = [D(days_on_floor=30, discount_percent=25)]
		self.tasks.update_product_pricing_and_expiry(product, settings, tiers, datetime.date(2027, 2, 1))
		ret = self.s.find("Consignor Return")[0]
		self.assertEqual((ret.status, ret["items"][0].qty), ("Pending Approval", 3))
		self.assertEqual((product.expiry_status, product.product_sell_price), ("Returned", 40))


class DropoffReturnTests(OfflineTest):
	def test_posting_is_off_by_default(self):
		wh = self.consignment()
		self.s.singles.clear()
		self.assertFalse(self.drop.posting_enabled())
		self.drop.post_dropoff_stock(self.dropoff(wh))
		self.assertEqual(self.s.find("Stock Entry"), [])
		self.f.conf.dropoff_posts_stock = 1
		self.assertTrue(self.drop.posting_enabled())

	def test_approved_dropoff_posts_receipt_once_and_cancels(self):
		wh = self.consignment()
		doc = self.dropoff(wh)
		self.dropoffs.ConsignorDropoff.on_submit(doc)
		self.dropoffs.ConsignorDropoff.on_submit(doc)
		first = self.drop.post_dropoff_stock(doc)
		second = self.drop.post_dropoff_stock(doc)
		self.assertEqual(first, second)
		entries = self.s.find("Stock Entry")
		self.assertEqual(len(entries), 1)
		se = entries[0]
		self.assertEqual((se.company, se.purpose, se.docstatus), ("Test Company", "Material Receipt", 1))
		line = se["items"][0]
		self.assertEqual((line.item_code, line.qty, line.t_warehouse, line.basic_rate), ("SKU-1", 3, wh, 20))
		self.assertEqual(line.expense_account, "2220 - Consignment Stock Clearing - TST")
		product = self.s.find("Consignor Product", "SKU-1")[0]
		self.assertEqual(product.qty_on_hand, 3)

		self.drop.reverse_dropoff_stock(doc)
		self.dropoffs.ConsignorDropoff.on_cancel(doc)
		self.dropoffs.ConsignorDropoff.on_cancel(doc)
		self.assertEqual(se.docstatus, 2)
		self.assertIsNone(doc.custom_stock_entry)
		self.assertEqual(product.qty_on_hand, 0)
		self.assertEqual(sum(e.qty for e in self.s.find("Consignor Ledger Entry")), 0)

	def test_historical_documents_never_move_stock(self):
		wh = self.consignment(stock=5)
		product = self.s.find("Consignor Product", "SKU-1")[0]
		self.stock.create_ledger_entry(
			consignor="artist@example.com", entry_type="Drop-off", qty=3,
			reference_doctype="Consignor Dropoff", reference_name="HIST-old-1",
		)
		doc = self.dropoff(wh)
		doc.name = "HIST-old-1"
		self.dropoffs.ConsignorDropoff.on_submit(doc)
		self.assertIsNone(self.drop.post_dropoff_stock(doc))
		self.dropoffs.ConsignorDropoff.on_cancel(doc)
		adj = self.adjustment(wh)
		adj.name = "HIST-old-2"
		adj.submit()
		self.assertIsNone(self.drop.post_adjustment_stock(adj))
		self.stock.reverse_portal_stock(adj)
		self.assertEqual(product.qty_on_hand, 5)
		self.assertEqual(self.s.find("Stock Entry"), [])
		self.assertEqual(len(self.s.find("Consignor Ledger Entry")), 1)

	def test_rejected_dropoff_does_not_post(self):
		wh = self.consignment()
		doc = self.dropoff(wh, state="Rejected")
		self.dropoffs.ConsignorDropoff.on_submit(doc)
		self.drop.post_dropoff_stock(doc)
		self.assertEqual(self.s.find("Stock Entry"), [])
		self.assertEqual(self.s.find("Consignor Ledger Entry"), [])

	def test_missing_warehouse_and_wrong_owner_fail(self):
		wh = self.consignment()
		with self.assertRaisesRegex(ValidationError, "Receiving Store"):
			self.drop.post_dropoff_stock(self.dropoff(None))
		self.s.find("Consignor Product", "SKU-1")[0].email_id = "other@example.com"
		with self.assertRaisesRegex(ValidationError, "does not belong"):
			self.drop.post_dropoff_stock(self.dropoff(wh))
		self.assertEqual(self.s.find("Stock Entry"), [])

	def test_item_and_price_fallbacks(self):
		self.consignment()
		p = self.s.find("Consignor Product", "SKU-1")[0]
		p.item = None
		p.product_id = "PID-1"
		self.assertEqual(self.drop.resolve_item_code(p), "SKU-1")
		p.product_sell_price = 0
		self.s.add("Item Price", item_code="SKU-1", price_list="Standard Selling", selling=1, price_list_rate=30)
		self.assertEqual(self.drop.get_retail_price(p, "SKU-1"), 30)
		p.consignor_rate = 0.6
		self.assertEqual(self.drop.get_consignor_rate(p), 60)
		p.consignor_rate = 0
		self.s.find("Store Consignor", "artist@example.com")[0].consignor_rate = 0
		self.assertEqual(self.drop.get_consignor_rate(p), 0)

	def test_invalid_clearing_account_fails(self):
		wh = self.consignment()
		self.s.add(
			"Account", name="Wrong", company="Other", is_group=0, root_type="Liability", disabled=0
		)
		self.s.singles[("Consignor Settings", "clearing_account")] = "Wrong"
		with self.assertRaisesRegex(ValidationError, "clearing account"):
			self.drop.post_dropoff_stock(self.dropoff(wh))

	def test_return_posts_issue_once_and_cancels(self):
		wh = self.consignment(stock=5)
		adj = self.adjustment(wh)
		adj.submit()
		self.drop.post_adjustment_stock(adj)
		entries = self.s.find("Stock Entry")
		self.assertEqual(len(entries), 1)
		self.assertEqual(entries[0].purpose, "Material Issue")
		self.assertEqual(entries[0]["items"][0].s_warehouse, wh)
		self.assertEqual(entries[0]["items"][0].qty, 2)
		product = self.s.find("Consignor Product", "SKU-1")[0]
		self.assertEqual(product.qty_on_hand, 3)
		self.drop.reverse_adjustment_stock(adj)
		self.stock.reverse_portal_stock(adj)
		self.assertEqual(entries[0].docstatus, 2)
		self.assertEqual(product.qty_on_hand, 5)

	def test_return_cannot_make_stock_negative(self):
		wh = self.consignment(stock=1)
		with self.assertRaisesRegex(ValidationError, "only 1 at Stores"):
			self.adjustment(wh, qty=2).submit()

	def test_approved_portal_return_creates_one_adjustment(self):
		wh = self.consignment(stock=5)
		ret = self.s.add(
			"Consignor Return",
			consignor="artist@example.com",
			return_date="2027-02-01",
			return_warehouse=wh,
			status="Approved",
			items=[D(product="SKU-1", qty=2, reason="Requested")],
		)
		ret["_create_adjustment"] = lambda: self.returns.ConsignorReturn._create_adjustment(ret)
		ret["_previous"] = D(status="Pending Approval")
		# The controller reads the previous saved document.
		original = getattr(Doc, "get_doc_before_save", None)
		Doc.get_doc_before_save = lambda self: self.get("_previous")
		try:
			self.returns.ConsignorReturn.on_update(ret)
			self.returns.ConsignorReturn.on_update(ret)
			self.returns.ConsignorReturn._create_adjustment(ret)
		finally:
			if original is None:
				del Doc.get_doc_before_save
			else:
				Doc.get_doc_before_save = original
		adjustments = self.s.find("Consignor Adjustment")
		self.assertEqual(len(adjustments), 1)
		self.assertEqual(adjustments[0].docstatus, 1)
		self.assertEqual(ret.consignor_adjustment, adjustments[0].name)
		self.assertEqual(len(self.s.find("Stock Entry")), 1)


def contact(**overrides):
	doc = D(
		doctype="Store Consignor",
		phone_number="(403) 555-0100",
		email_id="artist@example.com",
		postal_code="t2p1j9",
		province="Alberta",
		payment_method="e-transfer",
		e_transfer_email=" artist@example.com ",
		gst="no",
	)
	doc.update(overrides)
	doc["set"] = lambda key, value: doc.__setitem__(key, value)
	doc["is_new"] = lambda: True
	return doc


class ValidationTests(OfflineTest):
	def errors(self, **overrides):
		return self.validation.collect_errors(contact(**overrides))

	def test_valid_contact_is_normalized(self):
		doc = contact(website="example.com", instagram="@artist", gst="yes", gst_number="123456789rt0001")
		self.assertEqual(self.validation.collect_errors(doc), [])
		self.assertEqual(doc.phone_number, "+1-403-555-0100")
		self.assertEqual(doc.mobile_number, "+1-403-555-0100")
		self.assertEqual(doc.postal_code, "T2P 1J9")
		self.assertEqual(doc.e_transfer_email, "artist@example.com")
		self.assertEqual(doc.website, "http://example.com")
		self.assertEqual(doc.gst_number, "123456789 RT0001")

	def test_etransfer_requires_valid_email(self):
		self.assertIn("required", self.errors(e_transfer_email="")[0])
		for bad in ("artist", "artist@example", "artist@exampleXcom", "a b@example.com"):
			with self.subTest(bad=bad):
				self.assertTrue(any("not a valid email" in e for e in self.errors(e_transfer_email=bad)))

	def test_bank_details(self):
		valid = dict(
			payment_method="EFT",
			bank_institution_number="001",
			bank_transit_number="00002",
			bank_account_number="0000000",
		)
		self.assertEqual(self.errors(**valid), [])
		for field, bad in (
			("bank_institution_number", "01"),
			("bank_transit_number", "1234"),
			("bank_account_number", "123"),
			("bank_account_number", "abcdefg"),
		):
			with self.subTest(field=field, bad=bad):
				self.assertEqual(len(self.errors(**{**valid, field: bad})), 1)

	def test_store_credit_needs_no_bank_details(self):
		self.assertEqual(self.errors(payment_method="Store Credit", e_transfer_email=""), [])

	def test_old_details_only_have_to_pass_when_they_change(self):
		doc = contact(phone_number="1", postal_code="", province="AB", gst="yes", gst_number="5", e_transfer_email="")
		doc.is_new = lambda: False
		for changed, problems in (
			((), 0), (("brand_name",), 0), (("gst_number",), 1), (("phone_number", "province"), 2), (("payment_method",), 1),
		):
			doc.has_value_changed = lambda field: field in changed
			with self.subTest(changed=changed):
				if not problems:
					self.validation.validate_document(doc)
					continue
				with self.assertRaises(ValidationError) as ctx:
					self.validation.validate_document(doc)
				self.assertEqual(len(str(ctx.exception).split("<br>")), problems)

	def test_province_codes_become_names(self):
		for typed, name in (("AB", "Alberta"), ("b.c.", "British Columbia"), (" alberta ", "Alberta"), ("YT", "Yukon"),
		                    ("PE", "Prince Edward Island"), ("Texas", "Texas"), ("", ""), (None, None)):
			self.assertEqual(self.validation.normalize_province(typed), name)

	def test_empty_applicant_names_every_missing_field(self):
		doc = contact(
			doctype="Consignor Applicant",
			phone_number="",
			email_id="",
			postal_code="",
			province="",
			instagram="",
			website="",
			first_name="",
			last_name="",
			brand_name="",
			brand_description="",
			address="",
			city="",
			company_name="",
			gst="",
			payment_method="",
			location_choices="",
			locations=[],
			__islocal=1,
		)
		doc.is_new = lambda: True
		errors = self.validation.collect_errors(doc)
		text = " ".join(errors)
		for label in (
			"Brand name",
			"First name",
			"Last name",
			"Email address",
			"Phone number",
			"Address",
			"City/Town",
			"Province",
			"Postal code",
			"Company name",
			"store",
		):
			self.assertIn(label, text)
		self.assertNotIn("Instagram handle cannot be empty", text)
		self.assertNotIn("Website URL cannot be empty", text)

	def test_optional_instagram_and_website_are_checked_only_when_filled(self):
		self.assertEqual(self.validation.collect_errors(contact(instagram="", website="")), [])
		self.assertTrue(any("Instagram" in e for e in self.errors(instagram="bad handle!")))
		self.assertTrue(any("Website" in e for e in self.errors(website="not a site")))

	def test_optional_social_links_normalize_when_filled(self):
		doc = contact(etsy="CraftedShop", facebook="crafted.shop", tiktok="@crafted.shop")
		self.assertEqual(self.validation.collect_errors(doc), [])
		self.assertEqual(doc.etsy, "https://www.etsy.com/shop/CraftedShop")
		self.assertEqual(doc.facebook, "https://www.facebook.com/crafted.shop")
		self.assertEqual(doc.tiktok, "https://www.tiktok.com/@crafted.shop")
		self.assertEqual(self.validation.collect_errors(contact(etsy="", facebook="", tiktok="")), [])
		self.assertTrue(any("Etsy" in e for e in self.errors(etsy="not a shop!")))
		self.assertTrue(any("TikTok" in e for e in self.errors(tiktok="bad handle!")))

	def test_all_errors_are_shown_together(self):
		doc = contact(
			phone_number="",
			postal_code="12345",
			province="Nowhere",
			instagram="bad handle!",
			website="not a site",
			gst="yes",
			gst_number="",
			e_transfer_email="",
		)
		with self.assertRaises(ValidationError) as ctx:
			self.validation.validate_document(doc)
		self.assertEqual(len(str(ctx.exception).split("<br>")), 7)

	def test_schema_matches_validation(self):
		for folder in ("store_consignor", "consignor_applicant"):
			path = ROOT / "retail_consignor_management/retail_consignor_management/doctype" / folder / f"{folder}.json"
			fields = {f["fieldname"]: f for f in json.loads(path.read_text())["fields"]}
			self.assertNotIn("organization_terms", fields)
			self.assertEqual(fields["province"]["fieldtype"], "Select")
			self.assertEqual(
				[p for p in fields["province"]["options"].split("\n") if p],
				list(self.validation.PROVINCES),
			)
			self.assertEqual(fields["payment_method"]["fieldtype"], "Select")
			self.assertIn("e-transfer", fields["payment_method"]["options"].split("\n"))


def template_frappe():
	db = D(
		get_single_value=lambda doctype, field: None,
		get_value=lambda *args: None,
	)
	return D(db=db, utils=D(formatdate=lambda *args: "2027-02-01", today=lambda: "2027-02-01"))


class ApplicantTests(OfflineTest):
	def make(self, **overrides):
		values = dict(contact(**overrides))
		values.pop("set")
		values["doctype"] = "Consignor Applicant"
		values.update(
			first_name="Test",
			last_name="Artist",
			brand_name="Test Brand",
			brand_description="Test description",
			address="111 Test Street",
			city="Calgary",
			company_name="Test Brand",
			application_status="Received",
			locations=overrides.get("locations", [D(location="West", location_name="West")]),
		)
		doc = self.s.add(values.pop("doctype"), **values)
		doc.comments = []
		doc.add_comment = lambda kind, text: doc.comments.append(text)
		doc.is_new = lambda: False
		return doc

	def test_invalid_status_transitions_are_rejected(self):
		self.f.user_roles = ["Consignor Manager"]
		doc = self.make()
		doc._before = D(dict(doc))
		doc.has_value_changed = lambda field: field == "application_status"
		doc.application_status = "Declined Terms"
		with self.assertRaisesRegex(ValidationError, "Cannot change Application Status"):
			self.applicant.validate_status_transition(doc)
		created = self.make()
		created.application_status = "Consignor Created"
		created._before = D(dict(created))
		created.has_value_changed = lambda field: field == "application_status"
		created.application_status = "Contract Received"
		with self.assertRaisesRegex(ValidationError, "Cannot change Application Status"):
			self.applicant.validate_status_transition(created)
		self.f.user_roles = ["System Manager"]
		self.applicant.validate_status_transition(created)

	def test_duplicate_email_uses_a_friendly_message(self):
		self.s.add("Consignor Applicant", name="artist@example.com", email_id="artist@example.com")
		doc = self.make()
		doc.name = "artist@example.com"
		doc.is_new = lambda: True
		with self.assertRaisesRegex(ValidationError, "already have an application from this email"):
			self.applicant.ConsignorApplicant.validate(doc)

	def test_notifications_skip_when_no_outgoing_email(self):
		doc = self.make(locations=[])
		cls = self.applicant.ConsignorApplicant
		cls.validate(doc)
		self.assertEqual(doc.notification_email_available, 0)
		notifications = json.loads((ROOT / "retail_consignor_management/fixtures/notification.json").read_text())
		for n in notifications:
			self.assertFalse(eval(n["condition"], {"__builtins__": {}}, {"doc": doc}))
		self.s.add("Email Account", name="Outgoing", enable_outgoing=1)
		cls.validate(doc)
		self.assertEqual(doc.notification_email_available, 1)
		for n in notifications:
			# Frappe validates conditions against a plain dictionary of the new document.
			result = eval(n["condition"], {"__builtins__": {}}, {"doc": doc})
			if n["event"] == "New":
				self.assertTrue(result, n["name"])

	def signed(self, **overrides):
		doc = self.make(signed_contract="/private/files/TEST-signed.pdf", **overrides)
		self.add_contract_file(doc)
		return doc

	def add_contract_file(self, doc, **overrides):
		values = dict(
			file_url=doc.signed_contract,
			attached_to_doctype="Consignor Applicant",
			attached_to_name=doc.name,
			attached_to_field="signed_contract",
			owner="staff@example.com",
			is_private=1,
			is_folder=0,
		)
		values.update(overrides)
		file = self.s.add("File", **values)

		def copy(doctype, name, attached_to_field=None, ignore_permissions=False):
			return self.s.add(
				"File",
				file_url=file.file_url,
				attached_to_doctype=doctype,
				attached_to_name=name,
				attached_to_field=attached_to_field,
				is_private=1,
			)

		def save(ignore_permissions=False):
			if file.is_private and file.file_url.startswith("/files/"):
				file.file_url = "/private" + file.file_url
			return file

		file.create_attachment_copy = copy
		file.save = save
		file.is_private = values["is_private"]
		return file

	def transition(self, doc, status):
		previous = D(dict(doc))
		doc._before = previous
		doc.application_status = status

		def changed(field):
			return doc._before.get(field) != doc.get(field)

		doc.has_value_changed = changed
		cls = self.applicant.ConsignorApplicant
		doc.get_signed_contract_file = lambda: cls.get_signed_contract_file(doc)
		doc.copy_signed_contract = lambda file, consignor: cls.copy_signed_contract(doc, file, consignor)
		doc.create_consignor = lambda: cls.create_consignor(doc)
		doc.create_consignor_keeping_signature = lambda: cls.create_consignor_keeping_signature(doc)
		doc.send_contract_email = lambda: cls.send_contract_email(doc)
		cls.validate(doc)
		cls.on_update(doc)

	def mail_setup(self):
		from jinja2 import Environment

		self.s.add("Email Account", name="Outgoing", enable_outgoing=1)
		self.s.add("Print Format", name="Consignor Applicant Contract")
		template = json.loads(
			(ROOT / "retail_consignor_management/fixtures/email_template.json").read_text()
		)[0]
		self.s.add("Email Template", **{k: v for k, v in template.items() if k != "doctype"})
		env = Environment()

		def sendmail(**kwargs):
			self.f.emails.append(kwargs)
			return D(name="Email Queue")

		for name, value in {
			"get_print": mock.Mock(return_value="<html></html>"),
			"get_traceback": lambda: "test traceback",
			"render_template": lambda source, context: env.from_string(source).render(
				**({"frappe": template_frappe(), "consignor_branding": lambda: ensure_seeded(self)} | context)
			),
			"sendmail": sendmail,
		}.items():
			patcher = mock.patch.object(self.f, name, value, create=True)
			patcher.start()
			self.addCleanup(patcher.stop)

		self.get_pdf = mock.Mock(return_value=b"%PDF-test")
		pdf_module = types.ModuleType("frappe.utils.pdf")
		pdf_module.get_pdf = self.get_pdf
		patcher = mock.patch.dict(sys.modules, {"frappe.utils.pdf": pdf_module})
		patcher.start()
		self.addCleanup(patcher.stop)

	def test_contract_pdf_downloads_nothing_from_the_site(self):
		with tempfile.TemporaryDirectory() as sites:
			css = Path(sites) / "assets/frappe/print.css"
			css.parent.mkdir(parents=True)
			css.write_text("@font-face{src:url('/assets/a.woff')} p{color:red;background:url(data:image/png;base64,AA)}")
			with mock.patch.object(self.f, "local", D(sites_path=sites), create=True):
				html = self.applicant.inline_page_assets(
					'<link type="text/css" rel="stylesheet" href="/assets/frappe/print.css">'
					'<link rel="stylesheet" href="/assets/frappe/gone.css">'
					'<link rel="stylesheet" href="/assets/../secret.css">'
					'<script src="/assets/frappe/print.js"></script><b>Contract</b>'
				)
		self.assertIn("p{color:red;background:url(data:image/png;base64,AA)}", html)
		self.assertIn("<b>Contract</b>", html)
		self.assertNotIn("/assets/", html)

	def test_rendered_contract_html_has_no_site_http_asset_urls(self):
		from jinja2 import Environment
		from retail_consignor_management.print_assets import site_asset_http_urls

		contract = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/print_format/consignor_applicant_contract/consignor_applicant_contract.json").read_text()
		)
		body = Environment().from_string(contract["html"]).render(
			doc=D(first_name="Test", last_name="Artist", brand_name="Test Brand", email_id="artist@example.com",
			      phone_number="+1-403-555-0100", consignor_rate=50, payment_method="e-transfer", gst="no",
			      address="1 Main", city="Calgary", province="Alberta", postal_code="T2P 1J9",
			      contract_signature=PNG_1PX, contract_signed_name="Test Artist",
			      contract_signed_on="2027-02-01 12:00:00", contract_signed_ip="203.0.113.9"),
			frappe=D(template_frappe(), utils=D(formatdate=lambda *args: "2027-02-01", today=lambda: "2027-02-01", format_datetime=lambda *args, **kwargs: "01-Feb-2027 12:00")),
			instagram_link=lambda value: value or "",
			website_link=lambda value: value or "",
			consignor_branding=lambda: ensure_seeded(self),
			etsy_link=lambda value: value or "",
			facebook_link=lambda value: value or "",
			tiktok_link=lambda value: value or "",
		)
		host = "http://192.168.0.11:8085"
		logo_path = "/assets/retail_consignor_management/images/crafted_logo_full_300.png"
		self.assertIn(logo_path, body)
		self.assertIn("contract-letterhead", body)
		self.assertIn("2624691 ALBERTA LTD. operating as Crafted Goods", body)
		# Frappe expands relative asset URLs with host_name before the PDF tool runs.
		body = body.replace(f'src="{logo_path}"', f'src="{host}{logo_path}"')
		self.assertIn(host + logo_path, body)
		with tempfile.TemporaryDirectory() as sites:
			css = Path(sites) / "assets/frappe/print.css"
			css.parent.mkdir(parents=True)
			css.write_text("body{background:url('/assets/frappe/logo.png')}")
			logo = Path(sites) / "assets/frappe/logo.png"
			logo.write_bytes(b"png")
			brand = Path(sites) / "assets/retail_consignor_management/images/crafted_logo_full_300.png"
			brand.parent.mkdir(parents=True)
			brand.write_bytes((ROOT / "retail_consignor_management/public/images/crafted_logo_full_300.png").read_bytes())
			image = Path(sites) / "files/letterhead.png"
			image.parent.mkdir(parents=True)
			image.write_bytes(b"png")
			html = (
				f'<link rel="stylesheet" href="{host}/assets/frappe/print.css">'
				f'<img src="{host}/files/letterhead.png">'
				+ body
			)
			with mock.patch.object(self.f, "local", D(sites_path=sites, site="test.local"), create=True):
				rendered = self.applicant.inline_page_assets(html)
		self.assertEqual(site_asset_http_urls(rendered, host="192.168.0.11"), [])
		self.assertNotIn(host, rendered)
		self.assertIn("data:image/png;base64,", rendered)
		self.assertIn("Consignment Agreement", rendered)
		self.assertIn('class="contract-logo"', rendered)
		self.assertNotIn(logo_path, rendered)
		self.assertNotRegex(rendered, r"https?://192\.168\.0\.11")
		# The Crafted Goods PNG is inlined, not left as a site URL the renderer would fetch.
		import base64

		png = (ROOT / "retail_consignor_management/public/images/crafted_logo_full_300.png").read_bytes()
		self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))
		self.assertIn("data:image/png;base64," + base64.b64encode(png).decode("ascii"), rendered)

	def _contract_html_with_hosted_logo(self, host):
		from jinja2 import Environment

		contract = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/print_format/consignor_applicant_contract/consignor_applicant_contract.json").read_text()
		)
		body = Environment().from_string(contract["html"]).render(
			doc=D(first_name="Test", last_name="Artist", brand_name="Test Brand", email_id="artist@example.com",
			      phone_number="+1-403-555-0100", consignor_rate=50, payment_method="e-transfer", gst="no",
			      address="1 Main", city="Calgary", province="Alberta", postal_code="T2P 1J9"),
			frappe=D(template_frappe(), utils=D(formatdate=lambda *args: "2027-02-01", today=lambda: "2027-02-01", format_datetime=lambda *args, **kwargs: "01-Feb-2027 12:00")),
			instagram_link=lambda value: value or "",
			website_link=lambda value: value or "",
			consignor_branding=lambda: ensure_seeded(self),
			etsy_link=lambda value: value or "",
			facebook_link=lambda value: value or "",
			tiktok_link=lambda value: value or "",
		)
		logo_path = "/assets/retail_consignor_management/images/crafted_logo_full_300.png"
		return body.replace(f'src="{logo_path}"', f'src="{host}{logo_path}"'), logo_path

	def _inline_logo_sites(self, sites):
		brand = Path(sites) / "assets/retail_consignor_management/images/crafted_logo_full_300.png"
		brand.parent.mkdir(parents=True)
		brand.write_bytes((ROOT / "retail_consignor_management/public/images/crafted_logo_full_300.png").read_bytes())
		return brand

	def test_signing_pdf_inlines_the_contract_logo(self):
		from retail_consignor_management.print_assets import site_asset_http_urls

		host = "http://192.168.0.11:8085"
		html, logo_path = self._contract_html_with_hosted_logo(host)
		captured = {}

		def get_pdf(page):
			captured["html"] = page
			return b"%PDF-logo"

		pdf_module = types.ModuleType("frappe.utils.pdf")
		pdf_module.get_pdf = get_pdf
		doc = self.make()
		with tempfile.TemporaryDirectory() as sites:
			self._inline_logo_sites(sites)
			with mock.patch.dict(sys.modules, {"frappe.utils.pdf": pdf_module}):
				with mock.patch.object(self.applicant, "print_contract", return_value=html):
					with mock.patch.object(self.f, "local", D(sites_path=sites, site="test.local"), create=True):
						pdf = self.applicant.make_contract_pdf(doc)
		self.assertEqual(pdf, b"%PDF-logo")
		rendered = captured["html"]
		self.assertEqual(site_asset_http_urls(rendered, host="192.168.0.11"), [])
		self.assertNotIn(host, rendered)
		self.assertNotIn(logo_path, rendered)
		self.assertIn("data:image/png;base64,", rendered)
		self.assertIn('class="contract-logo"', rendered)
		self.assertNotRegex(rendered, r"https?://192\.168\.0\.11")

	def test_desk_pdf_inlines_the_contract_logo(self):
		from retail_consignor_management.print_assets import site_asset_http_urls

		print_pdf = importlib.import_module("retail_consignor_management.print_pdf")
		host = "http://192.168.0.11:8085"
		html, logo_path = self._contract_html_with_hosted_logo(host)
		captured = {}

		def get_pdf(page):
			captured["html"] = page
			return b"%PDF-desk-logo"

		pdf_module = types.ModuleType("frappe.utils.pdf")
		pdf_module.get_pdf = get_pdf
		print_utils = types.ModuleType("frappe.utils.print_utils")
		print_utils.get_print = lambda *args, **kwargs: html
		doc = self.make()
		with tempfile.TemporaryDirectory() as sites:
			self._inline_logo_sites(sites)
			with mock.patch.dict(sys.modules, {"frappe.utils.pdf": pdf_module, "frappe.utils.print_utils": print_utils}):
				with mock.patch.object(self.f, "local", D(sites_path=sites, site="test.local"), create=True):
					pdf = print_pdf.render_pdf(
						"Consignor Applicant",
						doc.name,
						print_format="Consignor Applicant Contract",
						doc=doc,
					)
		self.assertEqual(pdf, b"%PDF-desk-logo")
		rendered = captured["html"]
		self.assertEqual(site_asset_http_urls(rendered, host="192.168.0.11"), [])
		self.assertNotIn(host, rendered)
		self.assertNotIn(logo_path, rendered)
		self.assertIn("data:image/png;base64,", rendered)
		self.assertIn('class="contract-logo"', rendered)
		self.assertNotRegex(rendered, r"https?://192\.168\.0\.11")

	def test_contract_sent_includes_pdf(self):
		self.mail_setup()
		doc = self.make()
		self.transition(doc, "Contract Sent")
		self.assertEqual(len(self.f.emails), 1)
		email = self.f.emails[0]
		self.assertEqual(email["recipients"], ["artist@example.com"])
		self.assertEqual(email["attachments"][0]["fcontent"], b"%PDF-test")
		self.assertIn("Hello Test", email["message"])
		self.assertIn("thrilled that you have decided to partner with Crafted Goods", email["message"])
		self.assertNotIn("trilled", email["message"])
		self.assertNotIn("partnered", email["message"])
		self.assertEqual(self.f.errors, [])

	def test_contract_without_email_raises(self):
		self.mail_setup()
		self.s.rows["Email Account"] = []
		doc = self.make()
		with self.assertRaisesRegex(ValidationError, "outgoing Email Account"):
			self.transition(doc, "Contract Sent")
		self.assertEqual(self.f.emails, [])

	def test_contract_missing_print_format_raises(self):
		self.mail_setup()
		self.s.rows["Print Format"] = []
		with self.assertRaisesRegex(ValidationError, "Print Format Consignor Applicant Contract is missing"):
			self.transition(self.make(), "Contract Sent")
		self.assertEqual(self.f.emails, [])

	def test_contract_pdf_failure_raises(self):
		self.mail_setup()
		for failure in (RuntimeError("render failed"), None):
			with self.subTest(failure=failure):
				pdf = mock.Mock(side_effect=failure) if failure else mock.Mock(return_value=None)
				with mock.patch.object(sys.modules["frappe.utils.pdf"], "get_pdf", pdf):
					with self.assertRaisesRegex(ValidationError, "Failed to generate the contract PDF"):
						self.transition(self.make(), "Contract Sent")
		self.assertEqual(len(self.f.errors), 2)
		self.assertEqual(self.f.emails, [])

	def test_contract_email_failure_raises(self):
		self.mail_setup()
		for failure in (
			mock.Mock(side_effect=RuntimeError("mail failed")),
			mock.Mock(return_value=[]),
		):
			with mock.patch.object(self.f, "sendmail", failure):
				with self.assertRaisesRegex(ValidationError, "contract email could not be sent"):
					self.transition(self.make(), "Contract Sent")
		with mock.patch.object(self.f, "render_template", side_effect=RuntimeError("bad template")):
			with self.assertRaisesRegex(ValidationError, "contract email could not be sent"):
				self.transition(self.make(), "Contract Sent")
		self.assertEqual(len(self.f.errors), 3)
		self.assertEqual(self.f.emails, [])

	def test_accepted_does_not_create_consignor(self):
		for doc in (self.make(), self.signed()):
			self.transition(doc, "Accepted")
			self.assertEqual(doc.application_status, "Accepted")
		for dt in ("Brand", "Store Consignor", "User"):
			self.assertEqual(self.s.find(dt), [])

	def test_signing_requires_signed_contract(self):
		for status in ("Contract Signed", "Consignor Created"):
			with self.subTest(status=status):
				with self.assertRaisesRegex(ValidationError, "Attach the signed contract"):
					self.transition(self.make(), status)
				self.assertEqual(self.s.find("Store Consignor"), [])

	def test_signed_contract_must_be_attached_to_applicant(self):
		doc = self.make(signed_contract="/private/files/TEST-missing.pdf")
		with self.assertRaisesRegex(ValidationError, "signed contract file was not found"):
			self.transition(doc, "Contract Signed")
		self.add_contract_file(doc, attached_to_name="another-applicant@example.com")
		with self.assertRaisesRegex(ValidationError, "signed contract file was not found"):
			self.transition(doc, "Consignor Created")
		self.assertEqual(self.s.find("Brand"), [])
		self.assertEqual(self.s.find("Store Consignor"), [])

	def test_signing_applicant_creates_consignor_and_portal_user(self):
		doc = self.signed(consignor_rate=None)
		self.transition(doc, "Contract Signed")
		name = doc.consignor_id
		c = self.s.find("Store Consignor", name)[0]
		self.assertEqual(c.consignor_rate, 50)
		self.assertEqual(c.portal_user, "artist@example.com")
		self.assertEqual(c.contract, "/private/files/TEST-signed.pdf")
		self.assertEqual(self.s.find("User", "artist@example.com")[0].send_welcome_email, 0)
		self.assertTrue(self.s.find("Brand", "Test Brand"))
		self.assertEqual(doc.application_status, "Consignor Created")
		self.applicant.ConsignorApplicant.create_consignor(doc)
		self.assertEqual(len(self.s.find("Store Consignor")), 1)
		self.assertEqual(c.prefix, "TB")

	def test_clashing_initials_get_a_unique_prefix(self):
		self.s.add("Store Consignor", name="other@example.com", email_id="other@example.com", prefix="TB")
		doc = self.signed(brand_name="Test Brand")
		self.transition(doc, "Contract Signed")
		prefix = self.s.find("Store Consignor", doc.consignor_id)[0].prefix
		self.assertNotEqual(prefix.lower(), "tb")
		self.assertTrue(prefix)
		self.assertEqual(doc.application_status, "Consignor Created")

	def test_prefix_clash_is_case_insensitive(self):
		self.s.add("Store Consignor", name="other@example.com", email_id="other@example.com", prefix="tb")
		doc = self.signed(brand_name="Test Brand")
		self.transition(doc, "Contract Signed")
		prefix = self.s.find("Store Consignor", doc.consignor_id)[0].prefix
		self.assertNotEqual(prefix.lower(), "tb")
		self.assertEqual(len({row.prefix.lower() for row in self.s.find("Store Consignor")}), 2)

	def test_staff_can_override_the_consignor_prefix(self):
		doc = self.signed(consignor_prefix="oak1")
		self.applicant.validate_staff_prefix(doc)
		self.assertEqual(doc.consignor_prefix, "OAK1")
		self.transition(doc, "Contract Signed")
		self.assertEqual(self.s.find("Store Consignor", doc.consignor_id)[0].prefix, "OAK1")

	def test_staff_prefix_override_must_be_unique(self):
		self.s.add("Store Consignor", name="other@example.com", email_id="other@example.com", prefix="OAK1")
		doc = self.make(consignor_prefix="oak1")
		with self.assertRaisesRegex(ValidationError, "already used"):
			self.applicant.validate_staff_prefix(doc)

	def test_retry_conversion_creates_the_consignor_once(self):
		doc = self.signed()
		doc.application_status = "Contract Signed"
		first = self.applicant.retry_consignor_conversion(doc.name)
		self.assertTrue(first["ok"])
		self.assertEqual(doc.application_status, "Consignor Created")
		again = self.applicant.retry_consignor_conversion(doc.name)
		self.assertTrue(again["already_created"])
		self.assertEqual(len(self.s.find("Store Consignor")), 1)

	def test_manual_consignor_created_creates_consignor(self):
		doc = self.signed()
		self.transition(doc, "Consignor Created")
		self.assertEqual(len(self.s.find("Store Consignor")), 1)
		self.assertEqual(doc.consignor_id, self.s.find("Store Consignor")[0].name)
		self.assertEqual(doc.application_status, "Consignor Created")
		self.assertTrue(self.s.find("User", "artist@example.com"))

	def test_existing_consignor_is_linked(self):
		self.s.add("Store Consignor", name="existing-consignor", email_id="artist@example.com")
		for status in ("Contract Signed", "Consignor Created"):
			with self.subTest(status=status):
				with self.assertRaisesRegex(ValidationError, "Attach the signed contract"):
					self.transition(self.make(), status)
				doc = self.signed()
				self.transition(doc, status)
				self.assertEqual(doc.consignor_id, "existing-consignor")
				self.assertEqual(doc.application_status, "Consignor Created")
		self.assertEqual(len(self.s.find("Store Consignor")), 1)
		self.assertEqual(self.s.find("User"), [])

	def test_public_signed_contract_is_made_private(self):
		doc = self.make(signed_contract="/files/TEST-public.pdf")
		self.add_contract_file(doc, attached_to_doctype=None, attached_to_name=None, is_private=0)
		self.transition(doc, "Contract Signed")
		self.assertEqual(doc.signed_contract, "/private/files/TEST-public.pdf")
		self.assertEqual(self.s.find("Store Consignor")[0].contract, "/private/files/TEST-public.pdf")

	def test_other_statuses_and_legacy_records_do_not_create_consignor(self):
		for status in ("Terms Shared", "Rejected", "Hold"):
			doc = self.make()
			self.transition(doc, status)
			self.assertEqual(doc.application_status, status)
		received = self.make()
		received.application_status = "Contract Sent"
		self.transition(received, "Contract Received")
		self.assertEqual(received.application_status, "Contract Received")
		declined = self.make()
		declined.application_status = "Contract Sent"
		self.transition(declined, "Declined Terms")
		self.assertEqual(declined.application_status, "Declined Terms")
		legacy = self.make()
		legacy.application_status = "Consignor Created"
		self.transition(legacy, "Consignor Created")
		self.assertEqual(self.s.find("Store Consignor"), [])

	def terms_setup(self, **settings):
		from retail_consignor_management import terms

		self.mail_setup()
		terms.add_starting_text()
		values = {field: value for (dt, field), value in self.s.singles.items() if dt == "Consignor Settings"}
		values.update(settings)
		for field, value in values.items():
			self.s.singles[("Consignor Settings", field)] = value
		self.s.add("Consignor Settings", name="Consignor Settings", **values)
		return terms

	def test_terms_email_is_off_until_staff_turn_it_on(self):
		self.terms_setup()
		doc = self.make()
		self.transition(doc, "Terms Shared")
		self.assertEqual(doc.application_status, "Terms Shared")
		self.assertEqual(self.f.emails, [])
		self.assertIn("terms email is off", self.f.messages[-1])
		self.assertIn("Send the Terms Email", self.f.messages[-1])
		self.assertIn("Consignor Settings", self.f.messages[-1])

	def test_terms_are_emailed_only_the_first_time(self):
		terms = self.terms_setup(terms_email_enabled=1)
		doc = self.make(first_name="<b>Ann</b>", brand_name="A & B {{ first_name }}")
		doc.first_name, doc.brand_name = "<b>Ann</b>", "A & B"
		self.transition(doc, "Terms Shared")
		self.assertEqual(len(self.f.emails), 1)
		self.assertEqual(self.f.emails[0]["recipients"], ["artist@example.com"])
		self.assertEqual(self.f.emails[0]["subject"], "A & B Consignor Terms")
		self.assertIn("&lt;b&gt;Ann", self.f.emails[0]["message"])
		self.assertNotIn("{{", self.f.emails[0]["message"])
		self.assertTrue(doc.terms_email_sent_on)
		self.transition(doc, "Hold")
		self.transition(doc, "Terms Shared")
		self.assertEqual(len(self.f.emails), 1)
		terms.send_terms_email(doc)
		self.assertEqual(len(self.f.emails), 2)

	def test_terms_need_a_manager(self):
		self.terms_setup(terms_email_enabled=1)
		self.f.user_roles = ["Store Associate"]
		with self.assertRaises(PermissionError_):
			self.transition(self.make(), "Terms Shared")
		self.assertEqual(self.f.emails, [])
		self.f.user_roles = ["Store Manager"]
		self.transition(self.make(), "Terms Shared")
		self.assertEqual(len(self.f.emails), 1)

	def test_import_and_migration_send_no_terms(self):
		self.terms_setup(terms_email_enabled=1)
		for flag in ("in_import", "in_patch", "in_migrate"):
			self.f.flags = D({flag: True})
			doc = self.make()
			self.transition(doc, "Terms Shared")
			self.assertTrue(doc.terms_shared_on)
		self.assertEqual(self.f.emails, [])

	def test_terms_failure_undoes_the_step(self):
		self.terms_setup(terms_email_enabled=1)
		with mock.patch.object(self.f, "sendmail", mock.Mock(return_value=None)):
			with self.assertRaisesRegex(ValidationError, "could not be sent"):
				self.transition(self.make(), "Terms Shared")
		self.s.rows["Email Account"] = []
		with self.assertRaisesRegex(ValidationError, "outgoing Email Account"):
			self.transition(self.make(), "Terms Shared")

	def test_terms_email_needs_a_complete_text(self):
		from retail_consignor_management import terms

		good = {"terms_email_enabled": 1, "terms_email_subject": "Hi {{first_name}}", "terms_email_message": "<p>Terms</p>"}
		terms.check_settings(good)
		terms.check_settings({})
		for change in (
			{"terms_email_message": "<p><br></p>"},
			{"terms_email_subject": ""},
			{"terms_email_message": "{{ frappe.db }}"},
			{"terms_email_message": "{% if x %}"},
		):
			with self.assertRaises(ValidationError):
				terms.check_settings(good | change)

	def test_starting_terms_never_replace_the_text_of_staff(self):
		terms = self.terms_setup(terms_email_message="<p>Ours</p>")
		terms.add_starting_text()
		self.assertEqual(self.s.singles[("Consignor Settings", "terms_email_message")], "<p>Ours</p>")
		self.assertFalse(self.s.singles.get(("Consignor Settings", "terms_email_enabled")))

	def test_photos_are_checked_on_the_server(self):
		from retail_consignor_management import application_photos as photos

		for value in ("data:text/html;base64,PGI+", "/private/files/other.jpg", "https://example.com/a.jpg", None):
			with self.assertRaisesRegex(ValidationError, "Photo 1 is not a picture"):
				photos.read_photo(value, 1)
		with self.assertRaisesRegex(ValidationError, "larger than 5 MB"):
			photos.read_photo("data:image/png;base64," + "A" * (photos.MAX_BYTES * 2), 1)
		with mock.patch.object(photos, "clean_photo", return_value=None):
			with self.assertRaisesRegex(ValidationError, "could not be read"):
				photos.read_photo("data:image/png;base64,AAAA", 1)
		rows = [D(image=f"data:image/png;base64,AAA{i}") for i in range(11)]
		self.f.session.user = "Guest"
		with self.assertRaisesRegex(ValidationError, "up to 10"):
			photos.take_submitted_photos(self.make(product_photos=rows))
		with self.assertRaisesRegex(ValidationError, "Upload photo 1"):
			photos.check_photos(self.make(product_photos=rows[:1]))

	def add_notification(self):
		notifications = json.loads(
			(ROOT / "retail_consignor_management/fixtures/notification.json").read_text()
		)
		n = notifications[0]
		return self.s.add("Notification", **{k: v for k, v in n.items() if k != "doctype"})

	def test_new_application_notifies_only_configured_addresses(self):
		self.mail_setup()
		notification = self.add_notification()
		notification.send_system_notification = 0
		self.s.singles[("Consignor Settings", "applicant_notification_email")] = (
			"one@example.com, two@example.com, ONE@example.com"
		)
		doc = self.make(notification_email_available=1, brand_name="Test Brand")
		self.applicant.ConsignorApplicant.after_insert(doc)
		self.assertEqual(len(self.f.emails), 1)
		self.assertEqual(self.f.emails[0]["recipients"], ["one@example.com", "two@example.com"])
		self.assertIn("Test Brand", self.f.emails[0]["subject"])
		self.assertEqual(self.f.errors, [])
		# The fixture itself must not send another email, including on upgraded sites.
		self.assertEqual(notification.recipients, [])

	def test_new_application_without_setting_logs_error(self):
		self.mail_setup()
		self.add_notification()
		for value in (None, "", " , "):
			self.s.singles[("Consignor Settings", "applicant_notification_email")] = value
			self.applicant.ConsignorApplicant.after_insert(self.make(notification_email_available=1))
		self.assertEqual(self.f.emails, [])
		self.assertEqual(len(self.f.errors), 3)
		self.assertIn("Applicant Notification Email", self.f.errors[0][1]["message"])

	def test_new_application_falls_back_to_consignor_managers(self):
		self.mail_setup()
		self.add_notification()
		self.s.singles[("Consignor Settings", "applicant_notification_email")] = ""
		self.s.add("User", name="manager@example.com", email="manager@example.com", enabled=1)
		self.s.add("Has Role", parent="manager@example.com", parenttype="User", role="Consignor Manager")
		self.s.add("User", name="store@example.com", email="store@example.com", enabled=1)
		self.s.add("Has Role", parent="store@example.com", parenttype="User", role="Store Manager")
		doc = self.make(notification_email_available=1, brand_name="Test Brand")
		self.applicant.ConsignorApplicant.after_insert(doc)
		self.assertEqual(self.f.emails[0]["recipients"], ["manager@example.com"])
		logs = self.s.find("Notification Log")
		self.assertEqual([row.for_user for row in logs], ["manager@example.com"])
		self.assertEqual(self.f.errors, [])

	def test_new_application_falls_back_to_store_managers_when_needed(self):
		self.mail_setup()
		self.add_notification()
		self.s.add("User", name="store@example.com", email="store@example.com", enabled=1)
		self.s.add("Has Role", parent="store@example.com", parenttype="User", role="Store Manager")
		self.applicant.ConsignorApplicant.after_insert(self.make(notification_email_available=1))
		self.assertEqual(self.f.emails[0]["recipients"], ["store@example.com"])

	def test_disabled_or_unrelated_application_notification_does_not_send(self):
		self.mail_setup()
		notification = self.add_notification()
		self.s.singles[("Consignor Settings", "applicant_notification_email")] = "one@example.com"
		accepted = self.make(notification_email_available=1)
		accepted.application_status = "Accepted"
		self.applicant.ConsignorApplicant.after_insert(accepted)
		notification.enabled = 0
		self.applicant.ConsignorApplicant.after_insert(self.make(notification_email_available=1))
		self.assertEqual(self.f.emails, [])
		self.assertEqual(self.f.errors, [])

	def test_new_application_notification_failure_is_logged(self):
		self.mail_setup()
		self.add_notification()
		self.s.singles[("Consignor Settings", "applicant_notification_email")] = "one@example.com"
		with mock.patch.object(self.f, "sendmail", side_effect=RuntimeError("mail failed")):
			self.applicant.ConsignorApplicant.after_insert(self.make(notification_email_available=1))
		self.assertEqual(len(self.f.errors), 1)

	def test_packaged_applicant_records_match_schema(self):
		app = ROOT / "retail_consignor_management"
		module = app / "retail_consignor_management"
		meta = json.loads((module / "doctype/consignor_applicant/consignor_applicant.json").read_text())
		fields = {f["fieldname"]: f for f in meta["fields"]}
		webdir = module / "web_form/consignor_applicant"
		web = json.loads((webdir / "consignor_applicant.json").read_text())
		self.assertEqual((web["name"], web["route"]), ("consignor-applicant", "consignor-applicant"))
		self.assertEqual(web["is_standard"], 1)
		self.assertEqual(web["success_url"], "/consignor-applicant-thanks")
		self.assertEqual(web["hide_footer"], 1)
		self.assertEqual(
			[f.get("label") for f in web["web_form_fields"] if f.get("fieldtype") == "Column Break"],
			["Contact Information"],
		)
		self.assertIn("Thank you for your application", web["success_message"])
		self.assertNotIn("Thanks for you application", web["success_message"])
		self.assertIn("/consignor-applicant-thanks", web["client_script"])
		self.assertNotIn('window.location.href = "/"', web["client_script"])
		self.assertTrue((ROOT / "retail_consignor_management/www/consignor_applicant_thanks.html").is_file())
		self.assertEqual(web["doc_type"], meta["name"])
		self.assertEqual(web["module"], meta["module"])
		for f in web["web_form_fields"]:
			if f["fieldtype"] in ("Section Break", "Column Break", "Tab Break", "Page Break", "HTML"):
				# A required section stops the browser from submitting the form.
				self.assertFalse(f.get("reqd"), f.get("label"))
				continue
			self.assertIn(f["fieldname"], fields)
			self.assertEqual(f["fieldtype"], fields[f["fieldname"]]["fieldtype"])
			if f["fieldtype"] == "Select":
				allowed = set(fields[f["fieldname"]]["options"].split("\n"))
				self.assertTrue(set(f["options"].split("\n")) <= allowed)
		self.assertNotIn("signed_contract", [f.get("fieldname") for f in web["web_form_fields"]])
		self.assertTrue((webdir / "consignor_applicant.py").exists())
		review = json.loads((module / "print_format/consignor_applicant/consignor_applicant.json").read_text())
		self.assertEqual(review["name"], "Consignor Applicant")
		self.assertIn("product_photos", review["html"])
		self.assertIn("instagram_link", review["html"])
		self.assertIn("etsy_link", review["html"])
		self.assertIn("facebook_link", review["html"])
		self.assertIn("tiktok_link", review["html"])
		self.assertEqual(meta["default_print_format"], "Consignor Applicant")
		self.assertEqual(fields["product_photos"].get("hidden"), 1)
		self.assertEqual(fields["product_photos_view"]["fieldtype"], "HTML")

		contract = json.loads(
			(module / "print_format/consignor_applicant_contract/consignor_applicant_contract.json").read_text()
		)
		self.assertEqual(contract["name"], "Consignor Applicant Contract")
		self.assertEqual(contract["standard"], "Yes")
		self.assertIn("cb.print_logo", contract["html"])
		self.assertNotIn("crafted_logo_full_300.png", contract["html"])
		self.assertIn("contract-letterhead", contract["html"])
		self.assertIn("page-break-inside: avoid", contract["html"])
		# YYYY is the year of the week: the last days of December would show the next year.
		self.assertNotIn("YYYY", contract["html"])
		self.assertEqual(contract["module"], meta["module"])
		self.assertEqual(contract["doc_type"], meta["name"])
		self.assertEqual(contract["custom_format"], 1)
		from jinja2 import Environment

		doc = D({name: "" for name in fields})
		doc.update(consignor_rate=50, payment_method="e-transfer", gst="no")
		links = {
			"consignor_branding": lambda: ensure_seeded(self),
			"instagram_link": lambda value: value or "",
			"website_link": lambda value: value or "",
			"etsy_link": lambda value: value or "",
			"facebook_link": lambda value: value or "",
			"tiktok_link": lambda value: value or "",
		}
		rendered = Environment().from_string(contract["html"]).render(doc=doc, frappe=template_frappe(), **links)
		self.assertIn("2624691 ALBERTA LTD. operating as Crafted Goods", rendered)
		self.assertIn('class="contract-logo"', rendered)
		self.assertIn("crafted_logo_full_300.png", rendered)
		linked = Environment().from_string(contract["html"]).render(
			consignor_branding=lambda: ensure_seeded(self),
			doc=D({**{name: "" for name in fields}, "instagram": "crafted.shop", "website": "craftedgoods.ca", "consignor_rate": 50, "payment_method": "e-transfer", "gst": "no"}),
			frappe=template_frappe(),
			instagram_link=lambda value: '<a href="https://instagram.com/crafted.shop">@crafted.shop</a>' if value else "",
			website_link=lambda value: '<a href="http://craftedgoods.ca">craftedgoods.ca</a>' if value else "",
			etsy_link=lambda value: value or "",
			facebook_link=lambda value: value or "",
			tiktok_link=lambda value: value or "",
		)
		self.assertIn("https://instagram.com/crafted.shop", linked)
		self.assertIn("http://craftedgoods.ca", linked)

		import ast

		tree = ast.parse((app / "hooks.py").read_text())
		fixtures = next(
			ast.literal_eval(n.value)
			for n in tree.body
			if isinstance(n, ast.Assign)
			and any(isinstance(t, ast.Name) and t.id == "fixtures" for t in n.targets)
		)
		entry = next(f for f in fixtures if f["dt"] == "Email Template")
		self.assertEqual(entry["filters"], [["name", "=", "Contract to New Consignor"]])
		emails = json.loads((app / "fixtures/email_template.json").read_text())
		self.assertEqual([e["name"] for e in emails], ["Contract to New Consignor"])
		rejected = next(n for n in json.loads((app / "fixtures/notification.json").read_text()) if n["name"] == "Consignor Applicant Rejected")
		self.assertEqual(rejected["subject"], "{{ doc.brand_name }} Consignor Application Update")
		self.assertNotEqual(rejected["subject"], "{{ brand_name }} Consignor Terms")
		staff = next(n for n in json.loads((app / "fixtures/notification.json").read_text()) if n["name"] == "New Consignor Application")
		from jinja2 import Environment
		from urllib.parse import quote

		env = Environment()
		env.filters["urlencode"] = lambda value: quote(str(value), safe="")
		empty = env.from_string(staff["message"]).render(
			doc=D(name="APP-1", brand_name="Clay", first_name="Ann", last_name="Artist", instagram="", website="", etsy="", facebook="", tiktok="", email_id="ann@example.com", phone_number="403", address="1 St", city="Calgary", province="AB", postal_code="T1T 1T1", brand_description="Mugs")
		)
		self.assertNotIn("Instagram:", empty)
		self.assertNotIn("None", empty)
		filled = env.from_string(staff["message"]).render(
			doc=D(name="APP-1", brand_name="Clay", first_name="Ann", last_name="Artist", instagram="clay.shop", website="clay.example", etsy="ClayShop", facebook="clay.shop", tiktok="@clay.shop", email_id="ann@example.com", phone_number="403", address="1 St", city="Calgary", province="AB", postal_code="T1T 1T1", brand_description="Mugs")
		)
		for label in ("Instagram:", "Web:", "Etsy:", "Facebook:", "TikTok:"):
			self.assertIn(label, filled)
		self.assertIn("clay.shop", filled)
		for record in (web, contract, emails[0]):
			for key in ("owner", "modified_by", "creation", "modified", "_user_tags"):
				self.assertNotIn(key, record)

	def test_migrate_stops_without_retail_store(self):
		install = importlib.import_module("retail_consignor_management.install")
		with mock.patch.object(install.frappe, "get_installed_apps", lambda: ["frappe", "erpnext"], create=True):
			with self.assertRaisesRegex(Exception, "retail_store"):
				install.before_migrate()
		apps = ["frappe", "erpnext", "hrms", "retail_store"]
		with mock.patch.object(install.frappe, "get_installed_apps", lambda: apps, create=True):
			install.before_migrate()


PNG_1PX = (
	"data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)


class ContractSigningTests(OfflineTest):
	make = ApplicantTests.make
	transition = ApplicantTests.transition
	mail_setup = ApplicantTests.mail_setup
	def setUp(self):
		super().setUp()
		self.signing = importlib.import_module("retail_consignor_management.contract_signing")
		self.mail_setup()
		self.f.local = D(request_ip="203.0.113.9", request=D(headers={"User-Agent": "TEST-Browser"}))
		self.f.session.user = "Guest"
		self.saved_files = []

		def save_file(fname, content, dt, dn, folder=None, decode=False, is_private=0, df=None):
			file = self.s.add(
				"File",
				file_name=fname,
				file_url=("/private" if is_private else "") + "/files/" + fname,
				attached_to_doctype=dt,
				attached_to_name=dn,
				attached_to_field=df,
				is_private=is_private,
				is_folder=0,
				owner="Guest",
				content=content,
			)

			def copy(doctype, name, attached_to_field=None, ignore_permissions=False):
				return self.s.add(
					"File", file_url=file.file_url, attached_to_doctype=doctype, attached_to_name=name,
					attached_to_field=attached_to_field, is_private=1,
				)

			file.create_attachment_copy = copy
			file.save = lambda ignore_permissions=False: file
			self.saved_files.append(file)
			return file

		patcher = mock.patch.object(self.signing, "save_file", save_file)
		patcher.start()
		self.addCleanup(patcher.stop)

		# The fake get_print returns the page and get_pdf its bytes; remember the doc it rendered.
		self.rendered = []

		def get_print(**kwargs):
			self.rendered.append(kwargs)
			doc = kwargs.get("doc")
			if doc is not None:
				doc.flags.in_print = True  # as Frappe does; saving it is then silently ignored
			signed = "signed" if doc is not None and doc.get("contract_signature") else "unsigned"
			return "%PDF-" + signed

		patcher = mock.patch.object(self.f, "get_print", get_print)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.get_pdf.side_effect = lambda page: page.encode()

	def sent(self):
		doc = self.make()
		doc.reload = lambda: doc
		doc.save = lambda ignore_permissions=False: doc if doc.flags.get("in_print") else self.save(doc)
		self.transition(doc, "Contract Sent")
		return doc

	def save(self, doc):
		before = doc.get("_before")
		cls = self.applicant.ConsignorApplicant
		doc.get_signed_contract_file = lambda: cls.get_signed_contract_file(doc)
		doc.copy_signed_contract = lambda file, consignor: cls.copy_signed_contract(doc, file, consignor)
		doc.create_consignor = lambda: cls.create_consignor(doc)
		doc.create_consignor_keeping_signature = lambda: cls.create_consignor_keeping_signature(doc)
		doc.send_contract_email = lambda: cls.send_contract_email(doc)
		cls.validate(doc)
		cls.on_update(doc)
		doc._before = D({k: v for k, v in dict(doc).items() if k != "_before"})
		return doc

	def test_the_emailed_link_opens_a_page(self):
		hooks = importlib.import_module("retail_consignor_management.hooks")
		routes = {r["from_route"]: r["to_route"] for r in hooks.website_route_rules}
		page = routes[self.signing.SIGN_ROUTE]
		self.assertTrue((ROOT / "retail_consignor_management/www" / f"{page}.html").is_file())

	def token_of(self, doc):
		return doc.contract_signing_token

	def test_contract_sent_issues_token_link_and_expiry(self):
		doc = self.sent()
		token = self.token_of(doc)
		self.assertEqual(len(token), 64)
		self.assertRegex(token, r"^[0-9a-f]+$")
		self.assertEqual(doc.contract_signing_token_hash, self.signing.hash_token(token))
		self.assertNotEqual(doc.contract_signing_token_hash, token)
		self.assertEqual(doc.contract_signing_expires_on, datetime.datetime(2027, 3, 3, 12, 0, 0))
		email = self.f.emails[-1]
		self.assertIn("/consignor-contract-sign?token=" + token, email["message"])
		self.assertEqual(email["attachments"][0]["fcontent"], b"%PDF-unsigned")
		self.assertEqual(self.f.errors, [])

	def test_expiry_days_are_configurable(self):
		self.s.singles[("Consignor Settings", "contract_link_expiry_days")] = 7
		doc = self.sent()
		self.assertEqual(doc.contract_signing_expires_on, datetime.datetime(2027, 2, 8, 12, 0, 0))
		self.assertIn("expires in 7 days", self.f.emails[-1]["message"])
		self.s.singles[("Consignor Settings", "contract_link_expiry_days")] = 0
		self.assertEqual(self.signing.expiry_days(), 30)

	def test_resending_issues_new_token_and_invalidates_old(self):
		doc = self.sent()
		old = self.token_of(doc)
		self.f.session.user = "staff@example.com"
		self.signing.resend_contract(doc.name)
		new = self.token_of(doc)
		self.assertNotEqual(old, new)
		self.assertEqual(len(self.f.emails), 2)
		self.assertIn(new, self.f.emails[-1]["message"])
		self.assertEqual(self.signing.page_state(old)["state"], "invalid")
		self.assertEqual(self.signing.page_state(new)["state"], "ok")
		# Moving away and back to Contract Sent also issues a new link.
		self.transition(doc, "Hold")
		self.transition(doc, "Contract Sent")
		self.assertNotEqual(self.token_of(doc), new)
		self.assertEqual(self.signing.page_state(new)["state"], "invalid")

	def test_invalid_expired_and_unavailable_tokens(self):
		doc = self.sent()
		token = self.token_of(doc)
		for bad in (None, "", "abc", "z" * 64, "0" * 64, token.upper()):
			with self.subTest(bad=bad):
				self.assertEqual(self.signing.page_state(bad)["state"], "invalid")
				result = self.signing.sign_contract(bad, "Test Artist", PNG_1PX, 1)
				self.assertFalse(result["ok"])
				self.assertEqual(result["state"], "invalid")
		self.assertEqual(self.signing.page_state(token)["state"], "ok")
		self.assertIn("contract_html", self.signing.page_state(token))

		doc.contract_signing_expires_on = datetime.datetime(2027, 1, 1, 0, 0, 0)
		self.assertEqual(self.signing.page_state(token)["state"], "expired")
		result = self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)
		self.assertEqual(result["state"], "expired")
		self.assertEqual(doc.application_status, "Contract Sent")

		doc.contract_signing_expires_on = datetime.datetime(2027, 3, 3, 12, 0, 0)
		doc.application_status = "Declined Terms"
		self.assertEqual(self.signing.page_state(token)["state"], "declined")
		self.assertEqual(self.s.find("Store Consignor"), [])
		self.assertEqual(self.saved_files, [])

	def test_signing_records_audit_fields_hash_and_creates_consignor(self):
		import hashlib

		doc = self.sent()
		token = self.token_of(doc)
		self.f.emails.clear()
		self.s.singles[("Consignor Settings", "applicant_notification_email")] = "manager@example.com"
		result = self.signing.sign_contract(token, "  Test   Q Artist ", PNG_1PX, "1")
		self.assertTrue(result["ok"])
		self.assertFalse(result["already_signed"])
		self.assertEqual(doc.contract_signed_name, "Test Q Artist")
		self.assertEqual(doc.contract_signature, PNG_1PX)
		self.assertEqual(doc.contract_signed_on, datetime.datetime(2027, 2, 1, 12, 0, 0))
		self.assertEqual(doc.contract_signed_ip, "203.0.113.9")
		self.assertEqual(doc.contract_signed_user_agent, "TEST-Browser")
		self.assertEqual(doc.contract_document_hash, hashlib.sha256(b"%PDF-signed").hexdigest())
		self.assertEqual(len(self.saved_files), 1)
		self.assertEqual(self.saved_files[0].is_private, 1)
		self.assertTrue(doc.signed_contract.startswith("/private/files/"))
		self.assertFalse(doc.contract_signing_token)
		self.assertEqual(doc.application_status, "Consignor Created")
		self.assertEqual(len(self.s.find("Store Consignor")), 1)
		self.assertEqual(self.s.find("Store Consignor")[0].contract, doc.signed_contract)
		self.assertTrue(self.s.find("User", "artist@example.com"))
		# Welcome for the new portal user, confirmation to the applicant, and notice to staff.
		self.assertEqual(
			[e["recipients"] for e in self.f.emails],
			[["artist@example.com"], ["artist@example.com"], ["manager@example.com"]],
		)
		self.assertIn("Welcome to Crafted Goods", self.f.emails[0]["message"])
		for e in self.f.emails[1:]:
			self.assertEqual(e["attachments"][0]["fcontent"], b"%PDF-signed")
		self.assertEqual(self.f.errors, [])
		self.assertEqual(self.f.session.user, "Guest")

	def test_signature_ip_uses_forwarded_client_address(self):
		self.f.local = D(
			request_ip="172.20.0.6",
			request=D(headers={"X-Forwarded-For": "198.51.100.20, 172.20.0.6", "User-Agent": "TEST-Browser"}),
		)
		self.assertEqual(self.signing.request_ip(), "198.51.100.20")
		self.f.local = D(request_ip="172.20.0.6", request=D(headers={"X-Real-IP": "198.51.100.21"}))
		self.assertEqual(self.signing.request_ip(), "198.51.100.21")
		self.f.local = D(request_ip="203.0.113.9", request=D(headers={}))
		self.assertEqual(self.signing.request_ip(), "203.0.113.9")

	def test_applicant_can_decline_with_the_signing_token(self):
		doc = self.sent()
		token = self.token_of(doc)
		self.s.add("User", name="manager@example.com", email="manager@example.com", enabled=1)
		self.s.add("Has Role", parent="manager@example.com", parenttype="User", role="Consignor Manager")
		self.f.emails.clear()
		with self.assertRaisesRegex(ValidationError, "confirm"):
			self.signing.decline_contract(token, 0)
		result = self.signing.decline_contract(token, 1)
		self.assertTrue(result["ok"])
		self.assertEqual(doc.application_status, "Declined Terms")
		self.assertFalse(doc.contract_signing_token)
		self.assertEqual(self.signing.page_state(token)["state"], "declined")
		self.assertEqual(self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)["state"], "declined")
		self.assertTrue(any("declined" in (e.get("subject") or "").lower() for e in self.f.emails))

	def test_a_signature_that_was_not_saved_is_an_error(self):
		doc = self.sent()
		token = self.token_of(doc)
		doc.save = lambda ignore_permissions=False: doc
		stored = dict(doc)
		doc.reload = lambda: doc.update(contract_signed_on=stored.get("contract_signed_on"), application_status="Contract Sent")
		self.f.emails.clear()
		with self.assertRaisesRegex(ValidationError, "Nothing was signed"):
			self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)
		self.assertEqual(self.f.emails, [])

	def test_thank_you_only_mentions_an_email_that_was_sent(self):
		doc = self.sent()
		self.s.rows["Email Account"] = []
		result = self.signing.sign_contract(self.token_of(doc), "Test Artist", PNG_1PX, 1)
		self.assertTrue(result["ok"])
		self.assertNotIn("emailed", result["message"])

	def test_second_submit_is_idempotent(self):
		doc = self.sent()
		token = self.token_of(doc)
		self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)
		counts = {dt: len(self.s.find(dt)) for dt in ("Store Consignor", "Brand", "User", "File")}
		emails = len(self.f.emails)
		again = self.signing.sign_contract(token, "Someone Else", PNG_1PX, 1)
		self.assertTrue(again["ok"])
		self.assertTrue(again["already_signed"])
		self.assertEqual({dt: len(self.s.find(dt)) for dt in counts}, counts)
		self.assertEqual(len(self.f.emails), emails)
		self.assertEqual(doc.contract_signed_name, "Test Artist")
		self.assertEqual(self.signing.page_state(token)["state"], "signed")

	def test_signing_requires_name_signature_and_agreement(self):
		doc = self.sent()
		token = self.token_of(doc)
		for args in (
			("", PNG_1PX, 1),
			("Test Artist", "", 1),
			("Test Artist", "data:image/jpeg;base64,AAAA", 1),
			("Test Artist", "data:image/png;base64,QUJD", 1),
			("Test Artist", PNG_1PX, 0),
		):
			with self.subTest(args=args):
				with self.assertRaises(ValidationError):
					self.signing.sign_contract(token, *args)
		self.assertEqual(doc.application_status, "Contract Sent")
		self.assertEqual(self.saved_files, [])
		self.assertEqual(self.s.find("Store Consignor"), [])

	def test_signing_keeps_the_signature_when_conversion_fails(self):
		doc = self.sent()
		token = self.token_of(doc)

		def boom(self):
			raise ValidationError("Consignor Prefix must be unique")

		with mock.patch.object(self.applicant.ConsignorApplicant, "create_consignor", boom):
			result = self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)
		self.assertTrue(result["ok"])
		self.assertIn("We'll be in touch", result["message"])
		self.assertNotIn("Prefix", result["message"])
		self.assertEqual(doc.contract_signed_name, "Test Artist")
		self.assertTrue(doc.contract_signed_on)
		self.assertEqual(doc.application_status, "Contract Signed")
		self.assertEqual(self.s.find("Store Consignor"), [])
		self.assertTrue(self.f.errors)

	def test_pdf_failure_leaves_contract_unsigned(self):
		doc = self.sent()
		token = self.token_of(doc)
		with mock.patch.object(self.f, "get_print", side_effect=RuntimeError("render failed")):
			with self.assertRaisesRegex(ValidationError, "Nothing was signed"):
				self.signing.sign_contract(token, "Test Artist", PNG_1PX, 1)
		self.assertEqual(len(self.f.errors), 1)
		self.assertEqual(self.saved_files, [])

	def test_users_cannot_forge_signature_fields(self):
		doc = self.sent()
		doc.contract_signed_name = "Forged"
		doc.contract_signing_token = "0" * 64
		self.applicant.protect_signing_fields(doc)
		self.assertFalse(doc.contract_signed_name)
		self.assertNotEqual(doc.contract_signing_token, "0" * 64)

	def test_contract_lists_the_chosen_locations_and_their_rent(self):
		from jinja2 import Environment

		contract = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/print_format/consignor_applicant_contract/consignor_applicant_contract.json").read_text()
		)
		template = Environment().from_string(contract["html"])

		def rent(names, **values):
			doc = D(consignor_rate=50, contract_rent_per_location=25, locations=[D(location_name=n) for n in names], **values)
			text = template.render(
				doc=doc,
				frappe=template_frappe(),
				instagram_link=lambda value: value or "",
				website_link=lambda value: value or "",
				consignor_branding=lambda: ensure_seeded(self),
				etsy_link=lambda value: value or "",
				facebook_link=lambda value: value or "",
				tiktok_link=lambda value: value or "",
			)
			return re.sub(r"<[^>]+>", "", re.search(r"<h2>Rent</h2>\s*(.*?)</p>", text, re.S)[1])

		start = "After the first 90 days, we deduct rent from the Consignor's sales each month: $25 per location "
		end = ". The Consignor is paid what remains after rent. If the rent is more than the month's sales, the rest is deducted from later sales. No GST is added."
		self.assertEqual(rent(["CFM South"]), start + "(CFM South)" + end)
		self.assertEqual(rent(["CFM South", "CFM West"]), start + "(CFM South and CFM West), or $50 for both" + end)
		self.assertEqual(rent(["A", "B", "C <b>"]), start + "(A, B and C &lt;b&gt;), or $75 for all 3" + end)
		self.assertIn("$150 + GST", rent(["CFM South"], contract_has_old_rent=1))  # sent or signed before

	def test_signed_print_format_shows_signature_block(self):
		from jinja2 import Environment

		contract = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/print_format/consignor_applicant_contract/consignor_applicant_contract.json").read_text()
		)
		env = Environment()
		base = D(first_name="Test", last_name="Artist", consignor_rate=50, payment_method="e-transfer", gst="no")
		tf = template_frappe()
		tf.utils.format_datetime = lambda value, fmt=None: "01-Feb-2027 12:00"
		links = {
			"consignor_branding": lambda: ensure_seeded(self),
			"instagram_link": lambda value: value or "",
			"website_link": lambda value: value or "",
			"etsy_link": lambda value: value or "",
			"facebook_link": lambda value: value or "",
			"tiktok_link": lambda value: value or "",
		}
		unsigned = env.from_string(contract["html"]).render(doc=base, frappe=tf, **links)
		self.assertIn("Date: ______________________", unsigned)
		self.assertNotIn("Electronically signed", unsigned)
		signed_doc = D(dict(base))
		signed_doc.update(
			contract_signature=PNG_1PX,
			contract_signed_name="Test Q Artist",
			contract_signed_on="2027-02-01 12:00:00",
			contract_signed_ip="203.0.113.9",
		)
		signed = env.from_string(contract["html"]).render(doc=signed_doc, frappe=tf, **links)
		self.assertIn(PNG_1PX, signed)
		self.assertIn("Test Q Artist", signed)
		self.assertIn("01-Feb-2027 12:00", signed)
		self.assertIn("IP address: 203.0.113.9", signed)

	def test_signing_page_and_api_are_public_and_rate_limited(self):
		page = (ROOT / "retail_consignor_management/www/consignor_contract_sign.html").read_text()
		for text in ("Full legal name", "I have read and agree", ">Sign<", ">Decline<", "canvas"):
			self.assertIn(text, page)
		self.assertNotIn("cdn", page.lower())
		source = (ROOT / "retail_consignor_management/contract_signing.py").read_text()
		self.assertIn("@frappe.whitelist(allow_guest=True, methods=[\"POST\"])", source)
		self.assertIn("submit_decline", source)
		self.assertIn("@rate_limit(", source)
		for text in (page, source):
			self.assertNotRegex(text, r"(?i)vendor|supplier|lightspeed|\bvend\b")


class BackfilledReturnTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.consignment(rate=50, stock=5)
		self.s.add("Store Consignor", name="original@example.com", consignor_rate=70, account_balance=100)
		self.s.find("Store Consignor", "artist@example.com")[0].account_balance = 100
		self.product = self.s.find("Consignor Product", "SKU-1")[0]
		self.columns = {
			("Sales Invoice", "is_backfilled_sale"),
			("Sales Invoice Item", "custom_external_line_id"),
		}
		self.f.db.has_column = lambda doctype, column: (doctype, column) in self.columns

	def imported_sale(self, qty=3, amount=60, line_id="line-1", item_code="SKU-1",
	                  consignor="original@example.com", rate=75, original=None, date="2026-12-10"):
		if original is None:
			original = self.s.add("Sales Invoice", name="IMPORTED-1", docstatus=1, is_backfilled_sale=1,
			                      posting_date=date, items=[])
		row = self.s.add(
			"Sales Invoice Item", parent=original.name, parenttype="Sales Invoice", item_code=item_code,
			qty=qty, custom_external_line_id=line_id,
		)
		sale = self.s.add(
			"Consignor Product Sale", notes=self.pos.EXTERNAL_POS_LINE_NOTE_PREFIX + line_id,
			quantity=qty, external_product_id="SKU-1" if item_code == "SKU-1" else item_code,
			sku="HISTORICAL-SKU", consignor_external_id=consignor,
		)
		self.s.add(
			"Consignor Ledger Entry", entry_type="Sale" if qty > 0 else "Sale Return",
			reference_doctype="Consignor Product Sale", reference_name=sale.name,
			consignor=consignor, consignor_rate=rate, qty=-qty, amount=amount,
			remarks=f"Sale of HISTORICAL-SKU x {qty}", posting_date=date,
		)
		return original, row, sale

	def return_sale(self, qty=1, original="IMPORTED-1", submit=True, lines=None, **values):
		values.setdefault("docstatus", 1)
		doc = self.s.add(
			"Sales Invoice", is_return=1, return_against=original, posting_date="2027-02-01",
			items=lines or [D(item_code="SKU-1", qty=-qty, amount=-90 * qty)], **values,
		)
		# Frappe stores the invoice's child rows in their own table.
		for line in doc["items"]:
			self.s.add("Sales Invoice Item", parent=doc.name, parenttype="Sales Invoice", **dict(line))
		if submit:
			self.pos.on_sales_invoice_submit(doc)
		return doc

	def new_returns(self):
		return [
			e for e in self.s.find("Consignor Ledger Entry")
			if e.reference_doctype == "Sales Invoice" and e.entry_type == "Sale Return"
		]

	def summary(self):
		return [(e.consignor, e.qty, e.amount, e.consignor_rate) for e in self.new_returns()]

	def test_return_uses_original_imported_consignor_and_amount(self):
		self.imported_sale()
		self.product.update(product_sell_price=90, consignor_rate=20)
		ret = self.return_sale(qty=2)
		self.assertEqual(self.summary(), [("original@example.com", 2, -40, 75)])
		self.assertEqual(self.new_returns()[0].original_invoice, "IMPORTED-1")
		self.assertEqual(self.new_returns()[0].reference_name, ret.name)
		self.assertEqual(self.s.find("Store Consignor", "original@example.com")[0].account_balance, 60)
		self.assertEqual(self.s.find("Store Consignor", "artist@example.com")[0].account_balance, 100)
		self.assertEqual(self.product.qty_on_hand, 7)

	def test_return_still_reaches_original_consignor_without_current_consignor(self):
		self.imported_sale()
		self.product.email_id = None
		ret = self.return_sale()
		self.assertEqual(self.summary(), [("original@example.com", 1, -20, 75)])
		ret.docstatus = 2
		self.pos.on_sales_invoice_cancel(ret)
		self.assertEqual(self.product.qty_on_hand, 5)
		self.assertEqual(self.s.find("Store Consignor", "original@example.com")[0].account_balance, 100)

	def test_zero_historical_rate_is_preserved(self):
		self.imported_sale(amount=0, rate=0)
		self.return_sale()
		self.assertEqual(self.summary(), [("original@example.com", 1, 0, 0)])

	def test_direct_invoice_ledger_keeps_priority(self):
		self.imported_sale()
		self.s.add(
			"Consignor Ledger Entry", entry_type="Sale", reference_doctype="Sales Invoice",
			reference_name="IMPORTED-1", consignor="artist@example.com", consignor_rate=50,
			qty=-1, amount=30, remarks="Sale of SKU-1 x 1",
		)
		self.return_sale()
		self.assertEqual(self.summary(), [("artist@example.com", 1, -30, 50)])

	def test_only_positive_sales_of_the_same_item_and_line_match(self):
		original, row, sale = self.imported_sale()
		ret = self.return_sale(submit=False)
		item = ret["items"][0]
		self.assertTrue(self.pos.get_original_sale(ret, item))

		# A similar but different external line ID must not match.
		sale.notes = self.pos.EXTERNAL_POS_LINE_NOTE_PREFIX + "line-10"
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		sale.notes = self.pos.EXTERNAL_POS_LINE_NOTE_PREFIX + "line-1"

		sale.quantity = -3
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		sale.quantity = 3

		row.qty = -3
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		row.qty = 3

		original.is_return = 1
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		original.is_return = 0

		self.s.add("Consignor Product", name="OTHER", item="OTHER", email_id="artist@example.com")
		sale.external_product_id = "OTHER"
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		sale.external_product_id = "SKU-1"

		self.assertIsNone(self.pos.get_original_sale(ret, D(item_code="OTHER", qty=-1)))

		ledger = self.s.find("Consignor Ledger Entry")[0]
		ledger.entry_type = "Sale Return"
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		ledger.entry_type = "Sale"
		self.assertTrue(self.pos.get_original_sale(ret, item))

	def test_optional_fields_and_non_backfilled_invoice_keep_fallback(self):
		original, _, _ = self.imported_sale()
		ret = self.return_sale(submit=False)
		item = ret["items"][0]
		original.is_backfilled_sale = 0
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		original.is_backfilled_sale = 1

		with mock.patch.object(self.f.db, "has_column", return_value=False):
			self.assertIsNone(self.pos.get_original_sale(ret, item))
		self.columns.remove(("Sales Invoice Item", "custom_external_line_id"))
		self.assertIsNone(self.pos.get_original_sale(ret, item))
		self.pos.on_sales_invoice_submit(ret)
		self.assertEqual([e.consignor for e in self.new_returns()], ["artist@example.com"])

	def test_cap_counts_imported_and_later_returns_and_cancellation(self):
		self.imported_sale(qty=3)
		historical = self.return_sale(qty=1, is_backfilled_sale=1)
		self.assertEqual(self.new_returns(), [])
		self.assertTrue(historical.is_backfilled_sale)

		# Draft and cancelled returns do not consume quantity.
		self.return_sale(qty=1, submit=False, docstatus=0)
		self.return_sale(qty=1, submit=False, docstatus=2)

		self.return_sale(qty=1)
		capped = self.return_sale(qty=3)
		# A return submitted after everything was returned must not deduct from anyone.
		ret = self.return_sale(submit=False, docstatus=0)
		lookup = self.pos.get_original_sale(ret, ret["items"][0])
		self.assertTrue(lookup.backfilled)
		self.assertEqual(lookup.allocations, [])
		self.assertEqual(
			self.summary(),
			[("original@example.com", 1, -20, 75), ("original@example.com", 1, -20, 75)],
		)
		self.assertEqual(self.product.qty_on_hand, 7)

		capped.docstatus = 2
		self.pos.on_sales_invoice_cancel(capped)
		self.assertEqual(self.product.qty_on_hand, 6)
		self.assertEqual(self.s.find("Store Consignor", "original@example.com")[0].account_balance, 80)

		again = self.return_sale(qty=1)
		last = self.new_returns()[-1]
		self.assertEqual((last.reference_name, last.qty, last.amount), (again.name, 1, -20))

	def test_exhausted_sale_does_not_fall_back_to_current_consignor(self):
		self.imported_sale(qty=1)
		self.return_sale(qty=1, is_backfilled_sale=1)
		self.return_sale(qty=1)
		self.assertEqual(self.new_returns(), [])
		self.assertEqual(self.product.qty_on_hand, 5)

	def test_multiple_lines_in_one_return_share_the_cap(self):
		self.imported_sale(qty=3)
		self.return_sale(lines=[
			D(item_code="SKU-1", qty=-2, amount=-180),
			D(item_code="SKU-1", qty=-2, amount=-180),
		])
		self.assertEqual(
			self.summary(),
			[("original@example.com", 2, -40, 75), ("original@example.com", 1, -20, 75)],
		)

	def test_separate_lines_keep_their_own_consignors(self):
		original, first, _ = self.imported_sale(qty=1, amount=20)
		_, second, _ = self.imported_sale(
			qty=1, amount=30, line_id="line-2", consignor="artist@example.com", rate=60, original=original,
		)
		self.return_sale(lines=[D(item_code="SKU-1", qty=-1, amount=-90, sales_invoice_item=second.name)])
		self.return_sale(qty=1)
		self.assertEqual(
			self.summary(),
			[("artist@example.com", 1, -30, 60), ("original@example.com", 1, -20, 75)],
		)

	def test_pending_policy_still_deducts_returns_from_before_december(self):
		self.imported_sale(date="2026-11-30")
		self.return_sale()
		self.assertEqual(self.summary(), [("original@example.com", 1, -20, 75)])
		self.assertTrue(self.pos.CHARGE_CONSIGNOR_FOR_RETURNS_BEFORE_CUTOFF)
		self.assertTrue(self.pos.get_imported_return_charge_policy("2026-11-30"))


class IssueRegressionTests(OfflineTest):
	def test_workspace_number_cards_and_charts_use_standard_subdirectories(self):
		base = ROOT / "retail_consignor_management/retail_consignor_management"
		ws = json.loads((base / "workspace/consignor/consignor.json").read_text())
		self.assertEqual(ws["app"], "retail_consignor_management")
		for entry in ws["number_cards"]:
			slug = entry["number_card_name"].lower().replace(" ", "_")
			path = base / "number_card" / slug / f"{slug}.json"
			self.assertTrue(path.is_file(), f"Missing standard Number Card path: {path}")
			data = json.loads(path.read_text())
			self.assertEqual(data["name"], entry["number_card_name"])
			self.assertEqual(data["module"], "Retail Consignor Management")
			self.assertEqual(data.get("is_standard"), 1)
			self.assertEqual(data.get("is_public"), 1)
			json.loads(data["filters_json"])
			json.loads(data["dynamic_filters_json"])
		for entry in ws["charts"]:
			slug = entry["chart_name"].lower().replace(" ", "_")
			path = base / "dashboard_chart" / slug / f"{slug}.json"
			self.assertTrue(path.is_file(), f"Missing standard Dashboard Chart path: {path}")
			data = json.loads(path.read_text())
			self.assertEqual(data["name"], entry["chart_name"])
			self.assertEqual(data["module"], "Retail Consignor Management")
			self.assertEqual(data.get("is_standard"), 1)
			self.assertEqual(data.get("is_public"), 1)
			json.loads(data["filters_json"])
			json.loads(data["dynamic_filters_json"])

	def test_no_internal_hdm_sales_or_cosignor_label_typo(self):
		for path in (ROOT / "retail_consignor_management").rglob("*"):
			if path.is_file() and path.suffix in {".py", ".js", ".html", ".json"}:
				content = path.read_text(errors="ignore")
				self.assertNotIn("HDM-Sales", content, f"Internal script wording left in {path}")
				self.assertNotIn("In Cosignor Portal", content, f"Misspelled label left in {path}")

	def test_fresh_install_and_sample_data_scripts_pass(self):
		install = subprocess.run(
			[sys.executable, str(ROOT / "scripts/verify_fresh_install.py")],
			cwd=ROOT,
			capture_output=True,
			text=True,
		)
		self.assertEqual(install.returncode, 0, install.stdout + install.stderr)
		sample = subprocess.run(
			[sys.executable, str(ROOT / "scripts/validate_sample_data.py")],
			cwd=ROOT,
			capture_output=True,
			text=True,
		)
		self.assertEqual(sample.returncode, 0, sample.stdout + sample.stderr)

	def test_home_controller_uses_ledger_amount_and_remarks(self):
		home_py = (ROOT / "retail_consignor_management/www/consignor/home.py").read_text()
		home_html = (ROOT / "retail_consignor_management/www/consignor/home.html").read_text()
		ledger = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_ledger_entry/consignor_ledger_entry.json").read_text()
		)
		fields = {f["fieldname"] for f in ledger["fields"]}
		self.assertIn("amount", fields)
		self.assertIn("remarks", fields)
		self.assertNotIn("credit", fields)
		self.assertNotIn("description", fields)
		self.assertIn('fields=["amount"]', home_py)
		self.assertIn('fields=["posting_date", "remarks", "amount", "reference_doctype", "reference_name"]', home_py)
		self.assertNotRegex(home_py, r'fields=\[[^\]]*"credit"')
		self.assertNotRegex(home_py, r'fields=\[[^\]]*"description"')
		self.assertIn("sale.amount", home_html)
		self.assertIn("sale.remarks", home_html)
		self.assertNotIn("sale.credit", home_html)
		self.assertNotIn("sale.description", home_html)

	def test_sales_pages_and_portal_calls_use_current_app_module(self):
		sales_py = (ROOT / "retail_consignor_management/www/consignor_sales.py").read_text()
		monthly = (ROOT / "retail_consignor_management/monthly_reports.py").read_text()
		self.assertIn(
			"retail_consignor_management.retail_consignor_management.report.consignor_sales.consignor_sales",
			sales_py,
		)
		# Monthly reports are built from the consignor ledger, not from the sales report.
		self.assertIn("retail_consignor_management.ledger_sales", monthly)
		self.assertNotIn("retail_consignor_management.consignor.report", sales_py)
		self.assertNotIn("retail_consignor_management.consignor.report", monthly)
		old_method = re.compile(r"""(?:method\s*[:=]\s*|frappe\.call\(\s*\{\s*method\s*:\s*)['"]consignor\.""")
		for path in (ROOT / "retail_consignor_management").rglob("*"):
			if path.is_file() and path.suffix in {".py", ".js", ".html"}:
				content = path.read_text(errors="ignore")
				self.assertIsNone(old_method.search(content), f"Legacy consignor API call left in {path}")
				self.assertNotIn("retail_consignor_management.consignor.", content, f"Old nested module path left in {path}")

	def test_payout_export_uses_real_fields_and_payment_methods(self):
		payout_py = (
			ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_payout/consignor_payout.py"
		).read_text()
		payout_json = json.loads(
			(
				ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_payout/consignor_payout.json"
			).read_text()
		)
		fields = {f["fieldname"] for f in payout_json["fields"]}
		methods = next(f["options"] for f in payout_json["fields"] if f["fieldname"] == "payment_method").split("\n")
		self.assertIn("payout_amount", fields)
		self.assertIn("etransfer_email", fields)
		self.assertNotIn("period", fields)
		self.assertNotIn("amount", fields)
		self.assertNotIn("etransfer_code", fields)
		self.assertEqual(methods[:2], ["e-Transfer", "Direct Deposit"])
		# The export itself lives in payout_export.py and the seeded Payout Export Formats.
		export_py = payout_py + (ROOT / "retail_consignor_management/payout_export.py").read_text() + (ROOT / "retail_consignor_management/patches/setup_payout_export.py").read_text()
		self.assertIn('"payout_amount"', export_py)
		self.assertIn('"etransfer_email"', export_py)
		self.assertIn('"payment_method": "e-Transfer"', export_py)
		self.assertIn('"payment_method": "Direct Deposit"', export_py)
		self.assertNotIn('"period"', export_py)
		self.assertNotIn('"etransfer_code"', export_py)
		self.assertNotRegex(export_py, r'payment_method.*=.*"e-transfer"')
		self.assertNotRegex(export_py, r'==.*"EFT"')

	def test_product_approval_uses_stock_settings_item_group(self):
		product_py = (
			ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_product/consignor_product.py"
		).read_text()
		self.assertIn('frappe.db.get_single_value("Stock Settings", "item_group")', product_py)
		self.assertNotIn("item_naming_by", product_py)

	def test_legacy_consignor_home_redirects_to_portal_home(self):
		html = (ROOT / "retail_consignor_management/www/consignor_home.html").read_text()
		self.assertNotIn("{{ product_count }}", html)
		self.assertNotIn("{{ dropoff_count }}", html)
		self.assertNotIn("{{ return_count }}", html)
		self.f.local = types.SimpleNamespace(flags=D())
		home = importlib.import_module("retail_consignor_management.www.consignor_home")
		with self.assertRaises(self.f.Redirect):
			home.get_context(D())
		self.assertEqual(self.f.local.flags.redirect_location, "/consignor/home")

	def test_batch_payout_fetch_requires_create_permission(self):
		batch = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout"
		)
		source = (
			ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_batch_payout/consignor_batch_payout.py"
		).read_text()
		self.assertIn('frappe.has_permission("Consignor Batch Payout", "create")', source)
		with mock.patch.object(self.f, "has_permission", return_value=False):
			with self.assertRaises(PermissionError_):
				batch.fetch_eligible_consignors()
		with mock.patch.object(self.f, "has_permission", return_value=True), mock.patch.object(
			self.f, "get_all", return_value=[]
		):
			self.assertEqual(batch.fetch_eligible_consignors(), [])

	def test_app_is_registered_on_the_v16_desk_launcher(self):
		hooks = (ROOT / "retail_consignor_management/hooks.py").read_text()
		self.assertIn("add_to_apps_screen", hooks)
		self.assertIn('"route": "/desk/consignor"', hooks)
		self.assertIn("retail_consignor_management.permissions.check_app_permission", hooks)
		self.assertTrue((ROOT / "retail_consignor_management/public/images/retail_consignor_management.svg").is_file())
		ws = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/workspace/consignor/consignor.json").read_text()
		)
		self.assertEqual(ws["app"], "retail_consignor_management")

	def test_dropoff_form_calls_current_warehouse_apis(self):
		js = (ROOT / "retail_consignor_management/public/js/consignment_warehouse_default.js").read_text()
		self.assertIn("retail_consignor_management.consignment_dropoff.get_warehouse_options", js)
		self.assertIn("retail_consignor_management.consignment_dropoff.get_default_store_warehouse", js)
		self.assertNotIn("consignor.consignment_dropoff.", js)
		drop = (ROOT / "retail_consignor_management/consignment_dropoff.py").read_text()
		self.assertIn("def get_warehouse_options", drop)
		self.assertIn("def get_default_store_warehouse", drop)

	def test_portal_dropoff_starts_as_created(self):
		portal_py = (ROOT / "retail_consignor_management/portal.py").read_text()
		self.assertIn('"status": "Created"', portal_py)
		self.assertNotRegex(portal_py, r'"doctype": "Consignor Dropoff"[\s\S]{0,200}"status": "Pending"')

	def test_dropoff_default_status_and_draft_sync_patch(self):
		cd = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_dropoff/consignor_dropoff.json").read_text()
		)
		status_field = next(f for f in cd["fields"] if f["fieldname"] == "status")
		self.assertEqual(status_field["default"], "Created")

		from retail_consignor_management.patches import sync_dropoff_draft_status

		updates = []
		fake_drafts = [
			D(name="DROP-1", status="Pending", workflow_state="Received"),
			D(name="DROP-2", status="Received", workflow_state="Received"),
			D(name="DROP-3", status="Pending", workflow_state=None),
		]
		with mock.patch.object(sync_dropoff_draft_status.frappe.db, "exists", return_value=True), 			mock.patch.object(sync_dropoff_draft_status.frappe, "get_all", return_value=fake_drafts), 			mock.patch.object(sync_dropoff_draft_status.frappe.db, "set_value", side_effect=lambda *a, **kw: updates.append((a, kw))):
			sync_dropoff_draft_status.execute()
		self.assertEqual(len(updates), 2)
		self.assertEqual(updates[0][0], ("Consignor Dropoff", "DROP-1", "status", "Received"))
		self.assertEqual(
			updates[1][0],
			("Consignor Dropoff", "DROP-3", {"workflow_state": "Received", "status": "Received"}),
		)

	def test_sample_data_has_no_vend_reference(self):
		csv_text = (ROOT / "sample_data/04_store_consignor.csv").read_text()
		self.assertNotRegex(csv_text, r"(?i)vend")

	def test_consignment_sidebar_has_distinct_icons_and_stock_has_consignor_product(self):
		sb = json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/sidebar/consignment/consignment.json").read_text()
		)
		icons = [item.get("icon") for item in sb["items"]]
		self.assertTrue(all(icons), "Every sidebar item must define an icon")
		self.assertNotIn("list", icons, "Do not use generic list icon")
		self.assertEqual(len(icons), len(set(icons)), "Every sidebar item must have a distinct icon")

		from retail_consignor_management import sidebar

		stock_base = [
			{"type": "Link", "label": "Home", "link_type": "Workspace", "link_to": "Stock", "child": 0, "icon": "house"},
			{"type": "Link", "label": "Item", "link_type": "DocType", "link_to": "Item", "child": 0, "icon": "package"},
			{"type": "Link", "label": "Warehouse", "link_type": "DocType", "link_to": "Warehouse", "child": 0, "icon": "warehouse"},
		]
		desired = sidebar._desired_arrangement(stock_base, ["Consignor Product", "Store Consignor"], sidebar="Stock")
		self.assertIsNotNone(desired)
		self.assertEqual(desired[2]["link_to"], "Consignor Product")
		self.assertEqual(desired[2]["child"], 0)
		self.assertEqual(desired[2]["icon"], "tag")
		# Idempotent on re-run
		self.assertIsNone(sidebar._desired_arrangement(desired, ["Consignor Product", "Store Consignor"], sidebar="Stock"))


class AdjustmentResponsibilityTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.wh = self.consignment(rate=60, stock=10)
		self.adj_class = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_adjustment.consignor_adjustment"
		).ConsignorAdjustment
		self.product = self.s.find("Consignor Product", "SKU-1")[0]
		self.consignor = self.s.find("Store Consignor", "artist@example.com")[0]

	def make(self, responsibility="Store", qty=2):
		doc = self.adjustment(self.wh, qty=qty)
		doc.responsibility = responsibility
		return doc

	def ledger(self, doc):
		return self.s.find("Consignor Ledger Entry", {"reference_doctype": "Consignor Adjustment", "reference_name": doc.name})

	def cancel(self, doc):
		doc.docstatus = 2
		self.adj_class.on_cancel(doc)

	def run_patch(self):
		import sqlite3
		from retail_consignor_management.patches import consignor_adjustment_responsibility as patch

		self.s.add("DocType", name="Consignor Adjustment")
		db = sqlite3.connect(":memory:")
		try:
			db.execute("create table " + chr(96) + "tabConsignor Adjustment" + chr(96) +
			           " (name text, responsibility text, legacy_stock_return integer, consignor_amount real)")
			for doc in self.s.find("Consignor Adjustment"):
				db.execute("insert into " + chr(96) + "tabConsignor Adjustment" + chr(96) + " values (?, ?, ?, ?)",
				           (doc.name, doc.responsibility, doc.legacy_stock_return or 0, doc.consignor_amount or 0))
			with mock.patch.object(self.f.db, "sql", side_effect=lambda query, *a, **kw: db.execute(query)):
				patch.execute()
			for name, responsibility, legacy, amount in db.execute(
				"select name, responsibility, legacy_stock_return, consignor_amount from " +
				chr(96) + "tabConsignor Adjustment" + chr(96)
			):
				self.s.find("Consignor Adjustment", name)[0].update(
					responsibility=responsibility, legacy_stock_return=legacy, consignor_amount=amount
				)
		finally:
			db.close()

	def test_responsibility_is_required_and_visible_without_extra_permissions(self):
		path = ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_adjustment/consignor_adjustment.json"
		meta = json.loads(path.read_text())
		fields = {f["fieldname"]: f for f in meta["fields"]}
		field = fields["responsibility"]
		self.assertEqual(field["fieldtype"], "Select")
		self.assertEqual(field["reqd"], 1)
		self.assertEqual([o for o in field["options"].split(chr(10)) if o], ["Store", "Consignor"])
		self.assertFalse(field.get("permlevel"))
		self.assertFalse(field.get("read_only"))
		for name in ("responsibility", "consignor_amount"):
			self.assertEqual(fields[name]["in_list_view"], 1)
			self.assertIn(name, meta["field_order"])
		self.assertTrue(fields["consignor_amount"]["read_only"])

	def test_store_credits_the_same_share_as_a_sale(self):
		self.pos.on_pos_invoice_submit(Doc(self.s, doctype="POS Invoice", name="POS-1", docstatus=1,
			posting_date="2027-02-01", items=[D(item_code="SKU-1", qty=2, amount=80)]))
		sale = self.s.find("Consignor Ledger Entry")[0]
		doc = self.make("Store")
		doc.consignor_amount = 9999  # a client cannot choose the amount
		self.adj_class.validate(doc)
		self.assertEqual(doc.consignor_amount, 48)
		self.adj_class.before_submit(doc)
		doc.submit()
		entry = self.ledger(doc)[0]
		self.assertEqual((entry.entry_type, entry.qty, entry.amount), ("Damage", -2, sale.amount))
		self.assertEqual(entry.amount, 48)
		self.assertEqual(entry.outlet, self.wh)
		self.assertEqual(self.consignor.account_balance, 96)
		self.assertEqual((self.product.qty_on_hand, self.product.quantity_in_stock), (6, 6))
		self.assertEqual(len(self.s.find("Stock Entry")), 1)

	def test_amount_uses_prices_and_rates_at_submission_for_every_line(self):
		doc = self.make("Store")
		self.adj_class.validate(doc)
		self.assertEqual(doc.consignor_amount, 48)

		self.s.add("Consignor Product", **{
			**{k: v for k, v in self.product.items() if k not in ("doctype", "name", "flags", "docstatus")},
			"name": "SKU-2", "item": "SKU-2", "product_sell_price": 15, "consignor_rate": 70,
		})
		self.s.add("Item", name="SKU-2")
		self.s.move_stock("SKU-2", self.wh, 10)
		doc.products.append(D(product_name="SKU-2", quantity=3))
		# The store's own discount does not reduce what the consignor is paid.
		self.product.update(product_sell_price=30, original_price=50, discount_percent=40,
		                    discount_offered_by="Store")
		doc.submit()
		self.assertEqual(doc.consignor_amount, 91.5)
		self.assertEqual(self.consignor.account_balance, 91.5)
		self.assertEqual(len(self.ledger(doc)), 1)

	def test_consignor_responsibility_removes_stock_without_payment(self):
		doc = self.make("Consignor")
		self.adj_class.validate(doc)
		doc.submit()
		entry = self.ledger(doc)[0]
		self.assertEqual((entry.entry_type, entry.qty, entry.amount), ("Damage", -2, 0))
		self.assertEqual(doc.consignor_amount, 0)
		self.assertEqual(self.consignor.account_balance or 0, 0)
		self.assertEqual(self.product.qty_on_hand, 8)
		self.cancel(doc)
		self.assertEqual(self.product.qty_on_hand, 10)
		self.assertEqual([(e.entry_type, e.qty, e.amount) for e in self.ledger(doc)],
		                 [("Damage", -2, 0), ("Damage", 2, 0)])
		self.assertEqual(self.consignor.account_balance or 0, 0)

	def test_cancelling_store_adjustment_reverses_the_recorded_amount_once(self):
		self.consignor.account_balance = 10
		doc = self.make("Store")
		doc.submit()
		self.assertEqual(self.consignor.account_balance, 58)
		self.product.product_sell_price = 100
		self.product.consignor_rate = 90
		self.cancel(doc)
		self.cancel(doc)
		self.assertEqual(self.consignor.account_balance, 10)
		self.assertEqual((self.product.qty_on_hand, self.product.quantity_in_stock), (10, 10))
		self.assertEqual([(e.entry_type, e.qty, e.amount) for e in self.ledger(doc)],
		                 [("Damage", -2, 48), ("Damage", 2, -48)])
		self.assertEqual(doc.status, "Cancelled")

	def from_count(self, stock_change, responsibility="Store"):
		self.s.add("Store Inventory Count", name="COUNT-1", title="Year end")
		doc = self.make(responsibility)
		doc.update(inventory_count="COUNT-1", stock_change=stock_change)
		return doc

	def test_missing_pieces_of_a_count(self):
		doc = self.from_count("Remove")
		doc.submit()
		entry = self.ledger(doc)[0]
		self.assertEqual((entry.entry_type, entry.qty, entry.amount, entry.remarks),
		                 ("Inventory Count", -2, 48, "Year end: missing, paid by the store"))
		self.assertEqual((self.product.qty_on_hand, self.consignor.account_balance), (8, 48))
		self.cancel(doc)
		self.assertEqual((self.product.qty_on_hand, self.consignor.account_balance), (10, 0))

	def test_extra_pieces_of_a_count(self):
		doc = self.from_count("Add")
		doc.submit()
		entry_row = self.ledger(doc)[0]
		self.assertEqual(
			(entry_row.entry_type, entry_row.qty, entry_row.amount, entry_row.remarks),
			("Inventory Count", 2, -48, "Year end: extra pieces found, deducted from balance"),
		)
		self.assertEqual((self.product.qty_on_hand, self.consignor.account_balance), (12, -48))
		entry = self.s.find("Stock Entry")[0]
		self.assertEqual((entry.purpose, entry["items"][0].get("t_warehouse"), entry["items"][0].get("s_warehouse")),
		                 ("Material Receipt", self.wh, None))
		self.cancel(doc)
		self.assertEqual((self.product.qty_on_hand, self.consignor.account_balance), (10, 0))
		# Consignor-responsible gain still adds stock without deducting from their balance.
		unpaid = self.from_count("Add", responsibility="Consignor")
		unpaid.submit()
		self.assertEqual((self.product.qty_on_hand, self.consignor.account_balance), (12, 0))
		self.assertEqual(self.ledger(unpaid)[0].amount, 0)

	def test_count_loss_and_gain_post_stock_and_journal_entries_and_cancel_cleanly(self):
		company = self.s.find("Company")[0]
		company.update(default_expense_account="Cost")
		self.s.singles[("Consignor Settings", "record_in_accounts")] = 1
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 1

		loss = self.from_count("Remove")
		loss.submit()
		gain = self.from_count("Add")
		gain.submit()

		jes = self.s.find("Journal Entry")
		self.assertEqual(len(jes), 2)
		self.assertEqual(
			[(j.accounts[0].account, j.accounts[1].account, j.accounts[0].debit_in_account_currency, j.docstatus) for j in jes],
			[
				("Cost", "2220 - Consignment Stock Clearing - TST", 48, 1),
				("2220 - Consignment Stock Clearing - TST", "Cost", 48, 1),
			],
		)
		self.assertEqual(self.consignor.account_balance, 0)  # +48 loss then -48 gain
		self.assertEqual(self.product.qty_on_hand, 10)  # -2 then +2

		self.cancel(loss)
		self.cancel(gain)
		self.assertEqual([j.docstatus for j in jes], [2, 2])
		self.assertEqual(self.consignor.account_balance, 0)

	def test_daily_check_alerts_managers_and_changes_nothing(self):
		check = importlib.import_module("retail_consignor_management.stock_check")
		self.product.has_variants = 0
		self.s.add("User", name="cm@example.com", enabled=1)
		self.s.add("User", name="gone@example.com", enabled=0)
		for user in ("cm@example.com", "gone@example.com", "Administrator"):
			self.s.add("Has Role", role="Consignor Manager", parenttype="User", parent=user)
		self.assertEqual((check.check_daily(), self.s.find("Notification Log")), (0, []))
		self.product.qty_on_hand = 7
		self.assertEqual(check.check_daily(), 1)
		log = self.s.find("Notification Log")
		self.assertEqual([row.for_user for row in log], ["cm@example.com"])
		self.assertIn("record 7, Item stock 10", log[0].email_content.replace("consignor&#x27;s ", ""))
		self.assertEqual((self.product.qty_on_hand, self.s.find("Stock Entry")), (7, []))
		self.s.singles[("Consignor Settings", "enable_stock_posting")] = 0
		self.assertEqual(check.check_daily(), 0)

	def test_missing_or_invalid_responsibility_does_not_move_stock(self):
		for value in (None, "", "Other"):
			doc = self.make(value)
			with self.assertRaisesRegex(ValidationError, "responsible"):
				self.adj_class.validate(doc)
			with self.assertRaisesRegex(ValidationError, "responsible"):
				doc.submit()
		self.assertEqual(self.product.qty_on_hand, 10)
		self.assertEqual(self.s.find("Consignor Ledger Entry"), [])

	def test_missing_price_refuses_a_paid_adjustment_but_allows_an_unpaid_one(self):
		self.product.product_sell_price = 0
		with self.assertRaisesRegex(ValidationError, "no price"):
			self.make("Store").submit()
		self.assertEqual(self.product.qty_on_hand, 10)
		doc = self.make("Consignor")
		doc.submit()
		self.assertEqual(self.ledger(doc)[0].amount, 0)

	def test_explicit_zero_rate_and_item_price_fallback(self):
		self.product.product_sell_price = 0
		self.product.approval_status = "Pending"
		self.s.add("Item Price", item_code="SKU-1", price_list="Standard Selling", selling=1, price_list_rate=25)
		doc = self.make("Store", qty=1)
		doc.submit()
		self.assertEqual(doc.consignor_amount, 15)
		self.consignor.consignor_rate = 0
		zero = self.make("Store", qty=1)
		zero.submit()
		self.assertEqual(self.ledger(zero)[0].amount, 0)

	def test_patch_preserves_existing_submitted_and_draft_adjustments(self):
		submitted = self.adjustment(self.wh)
		submitted.docstatus = 1
		self.stock.adjust_product_stock("SKU-1", -2)
		self.stock.create_ledger_entry(
			consignor=self.consignor.name, entry_type="Return", qty=-2, amount=0,
			reference_doctype="Consignor Adjustment", reference_name=submitted.name,
			remarks="Consignor Stock Return approved",
		)
		draft = self.adjustment(self.wh, qty=1)
		cancelled = self.adjustment(self.wh, qty=1)
		cancelled.docstatus = 2
		for doc in (submitted, draft, cancelled):
			doc.responsibility = None
		before = [dict(e) for e in self.s.find("Consignor Ledger Entry")]

		self.run_patch()
		for doc in (submitted, draft, cancelled):
			self.assertEqual(doc.responsibility, "Consignor")
			self.assertEqual(doc.legacy_stock_return, 1)
		self.assertEqual([dict(e) for e in self.s.find("Consignor Ledger Entry")], before)

		draft["_before"] = D(legacy_stock_return=1)
		self.adj_class.validate(draft)
		draft.submit()
		self.assertEqual([(e.entry_type, e.amount) for e in self.ledger(draft)], [("Return", 0)])

		new = self.make("Store", qty=1)
		new.submit()
		# Running the migration again must not overwrite adjustments created after it.
		with mock.patch.object(self.s, "add", side_effect=lambda *a, **kw: None):
			self.run_patch()
		self.assertEqual(new.responsibility, "Store")
		self.assertFalse(new.legacy_stock_return)

		self.cancel(submitted)
		self.assertEqual([(e.entry_type, e.qty, e.amount) for e in self.ledger(submitted)],
		                 [("Return", -2, 0), ("Return", 2, 0)])
		self.assertEqual(self.consignor.account_balance, 24)
		self.assertEqual(self.product.qty_on_hand, 8)
		self.assertIn(
			"retail_consignor_management.patches.consignor_adjustment_responsibility",
			(ROOT / "retail_consignor_management/patches.txt").read_text().split("[post_model_sync]")[1],
		)

	def test_new_adjustment_cannot_mark_itself_as_an_earlier_stock_return(self):
		doc = self.make("Store")
		doc.legacy_stock_return = 1
		self.adj_class.validate(doc)
		self.assertEqual(doc.legacy_stock_return, 0)
		self.assertEqual(doc.consignor_amount, 48)

	def test_portal_return_remains_a_stock_return(self):
		doc = self.adjustment(self.wh)
		doc.consignor_return = "RET-1"
		self.s.add("Consignor Return", name="RET-1", status="Approved")
		self.adj_class.validate(doc)
		doc.submit()
		self.assertEqual(doc.responsibility, "Consignor")
		self.assertEqual([(e.entry_type, e.qty, e.amount) for e in self.ledger(doc)], [("Return", -2, 0)])
		self.cancel(doc)
		self.assertEqual(self.s.find("Consignor Return", "RET-1")[0].status, "Cancelled")

	def test_historical_adjustment_neither_credits_nor_moves_stock(self):
		doc = self.make("Store")
		doc.name = "HIST-adjustment"
		self.adj_class.validate(doc)
		doc.submit()
		self.cancel(doc)
		self.assertEqual(self.ledger(doc), [])
		self.assertEqual(self.product.qty_on_hand, 10)
		self.assertEqual(self.consignor.account_balance or 0, 0)

	def test_portal_ledger_and_returns_describe_damage_clearly(self):
		paid = self.make("Store")
		unpaid = self.make("Consignor", qty=1)
		paid.submit()
		unpaid.submit()
		ledger = importlib.import_module("retail_consignor_management.www.consignor_ledger")
		with mock.patch.object(ledger, "require_consignor_user", return_value=self.consignor.name), \
		     mock.patch.object(ledger, "apply_portal_context"):
			# The portal reads the ledger only when its DocType exists.
			self.s.add("DocType", name="Consignor Ledger Entry")
			context = D(is_staff=False)
			# Use the real field definition for the activity filter.
			field = next(f for f in json.loads((ROOT / "retail_consignor_management/retail_consignor_management/doctype/consignor_ledger_entry/consignor_ledger_entry.json").read_text())["fields"] if f["fieldname"] == "entry_type")
			metadata = mock.patch.object(self.f, "get_meta", lambda dt: D(get_field=lambda name: D(field)), create=True)
			metadata.start()
			self.addCleanup(metadata.stop)
			ledger.get_context(context)
		self.assertEqual(
			[(e.activity, bool(e.show_amount)) for e in context.entries],
			[("Damaged in store (paid)", True), ("Damaged/defective (not paid)", True)],
		)
		self.cancel(paid)
		self.cancel(unpaid)
		self.assertEqual(self.stock.get_activity_label(self.ledger(paid)[1]), "Damaged in store (paid)")
		self.assertEqual(self.stock.get_activity_label(self.ledger(unpaid)[1]), "Damaged/defective (not paid)")
		self.assertEqual(self.stock.get_activity_label(D(entry_type="Sale", amount=5)), "Sale")

		returns = importlib.import_module("retail_consignor_management.www.consignor_return")
		rows = {r["name"]: r for r in returns.get_returns(self.consignor.name)}
		self.assertEqual(rows[paid.name]["responsibility"], "Store")
		self.assertEqual(rows[paid.name]["consignor_amount"], 48)
		self.assertIn("Cancelled", rows[paid.name]["damage_summary"])

class NegativeBalanceTests(OfflineTest):
	"""Issue #40: negative payouts were a silent write-off, and the monthly report hid a negative balance."""

	def setUp(self):
		super().setUp()
		self.payouts = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		)
		self.batch = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_batch_payout.consignor_batch_payout"
		)
		self.rent = importlib.import_module("retail_consignor_management.rent")
		self.f.get_single = lambda dt: D(enable_store_credit=0, store_credit_bonus_percent=0)

	def consignor(self, name="consignor.one", **values):
		return self.s.add("Store Consignor", **{"name": name, "brand_name": name, "enabled": 1,
		                  "consignor_status": "Doing Business", "account_balance": 0, **values})

	def payout(self, consignor, amount):
		doc = Doc(self.s, doctype="Consignor Payout", consignor=consignor, payout_amount=amount,
		          payment_method="e-Transfer", payout_date="2026-12-20")
		for method in ("calculate_store_credit",):
			object.__setattr__(doc, method, types.MethodType(getattr(self.payouts.ConsignorPayout, method), doc))
		return doc

	def batch_doc(self, rows):
		doc = Doc(self.s, doctype="Consignor Batch Payout", posting_date="2026-12-20", consignors=rows)
		for method in ("set_payment_methods", "validate_payout_lines", "calculate_totals"):
			object.__setattr__(doc, method, types.MethodType(getattr(self.batch.ConsignorBatchPayout, method), doc))
		return doc

	def test_negative_payout_to_disabled_consignor_is_refused_and_balance_stays(self):
		# Tom's case: paid, disabled and Ended, then the item came back, leaving -$19.20.
		c = self.consignor(enabled=0, consignor_status="Ended", account_balance=-19.20)
		with self.assertRaisesRegex(ValidationError, "more than \\$0"):
			self.payouts.ConsignorPayout.validate(self.payout(c.name, -19.20))
		self.assertEqual(c.account_balance, -19.20)

	def test_single_negative_or_zero_payout_is_refused(self):
		self.consignor(account_balance=50)
		for amount in (-5, 0):
			with self.assertRaisesRegex(ValidationError, "more than \\$0"):
				self.payouts.ConsignorPayout.validate(self.payout("consignor.one", amount))

	def test_payout_above_the_balance_is_refused_and_partial_payout_is_allowed(self):
		self.consignor(account_balance=50)
		with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
			self.payouts.ConsignorPayout.validate(self.payout("consignor.one", 50.01))
		self.payouts.ConsignorPayout.validate(self.payout("consignor.one", 50))
		self.payouts.ConsignorPayout.validate(self.payout("consignor.one", 20))

	def test_backfill_allows_historical_payout_above_balance_but_normal_payouts_stay_blocked(self):
		c = self.consignor(account_balance=50)
		batch = self.batch_doc([D(consignor=c.name, payout_amount=100)])

		def assert_normal_payouts_blocked():
			with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
				self.payouts.ConsignorPayout.validate(self.payout(c.name, 100))
			with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
				self.batch.ConsignorBatchPayout.validate(batch)
			with self.assertRaisesRegex(ValidationError, "Insufficient balance"):
				self.payouts.ConsignorPayout.on_submit(self.payout(c.name, 100))

		assert_normal_payouts_blocked()
		with mock.patch.object(self.payouts.frappe, "flags", D(consignor_backfill=True)):
			self.payouts.ConsignorPayout.validate(self.payout(c.name, 100))
			self.batch.ConsignorBatchPayout.validate(batch)
			# Backfills still refuse zero or negative payouts and unknown consignors.
			for amount in (0, -5):
				with self.assertRaisesRegex(ValidationError, "payout must be more than"):
					self.payouts.ConsignorPayout.validate(self.payout(c.name, amount))
				with self.assertRaisesRegex(ValidationError, "Insufficient balance"):
					self.payouts.ConsignorPayout.on_submit(self.payout(c.name, amount))
			with self.assertRaisesRegex(ValidationError, "Choose a consignor"):
				self.payouts.ConsignorPayout.validate(self.payout("missing", 100))

		# Once the backfill flag is gone or cleared, normal payouts above the balance are refused again.
		assert_normal_payouts_blocked()
		with mock.patch.object(self.payouts.frappe, "flags", D(consignor_backfill=False)):
			assert_normal_payouts_blocked()
		self.assertEqual(c.account_balance, 50)

	def test_consignor_who_left_can_get_a_final_positive_payout(self):
		# Leaving consignors are still owed their remaining balance. The amount rules still apply.
		self.consignor("left", enabled=0, account_balance=40)
		self.consignor("ended", consignor_status="Ended", account_balance=40)
		self.consignor("terminated", consignor_status="Terminated", account_balance=40)
		self.consignor("legacy", consignor_status=None, contract_status="Terminated", account_balance=40)
		names = ("left", "ended", "terminated", "legacy")
		for name in names:
			self.payouts.ConsignorPayout.validate(self.payout(name, 40))
			with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
				self.payouts.ConsignorPayout.validate(self.payout(name, 40.01))
			with self.assertRaisesRegex(ValidationError, "more than \\$0"):
				self.payouts.ConsignorPayout.validate(self.payout(name, 0))
		doc = self.batch_doc([D(consignor=name, payout_amount=40) for name in names])
		self.batch.ConsignorBatchPayout.validate(doc)
		self.assertEqual(doc.total_payout_amount, 160)
		with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
			self.batch.ConsignorBatchPayout.validate(
				self.batch_doc([D(consignor="left", payout_amount=20), D(consignor="left", payout_amount=21)])
			)

	def test_submit_never_lets_a_negative_payout_through(self):
		c = self.consignor(account_balance=-19.20)
		doc = self.payout(c.name, -19.20)
		with self.assertRaisesRegex(ValidationError, "Insufficient balance"):
			self.payouts.ConsignorPayout.on_submit(doc)
		self.assertEqual(c.account_balance, -19.20)

	def test_batch_refuses_hand_added_negative_line(self):
		self.consignor(enabled=0, consignor_status="Ended", account_balance=-19.20)
		self.consignor("active", account_balance=30)
		with self.assertRaisesRegex(ValidationError, "more than \\$0"):
			self.batch.ConsignorBatchPayout.validate(
				self.batch_doc([D(consignor="active", payout_amount=30), D(consignor="consignor.one", payout_amount=-19.20)])
			)
		# An active consignor with a negative line is refused too.
		self.consignor("owing", account_balance=-5)
		with self.assertRaisesRegex(ValidationError, "more than \\$0"):
			self.batch.ConsignorBatchPayout.validate(self.batch_doc([D(consignor="owing", payout_amount=-5)]))

	def test_batch_refuses_lines_that_together_exceed_the_balance(self):
		self.consignor("active", account_balance=30)
		with self.assertRaisesRegex(ValidationError, "can't be more than the balance"):
			self.batch.ConsignorBatchPayout.validate(
				self.batch_doc([D(consignor="active", payout_amount=20), D(consignor="active", payout_amount=20)])
			)
		doc = self.batch_doc([D(consignor="active", payout_amount=10), D(consignor="active", payout_amount=20)])
		self.batch.ConsignorBatchPayout.validate(doc)
		self.assertEqual(doc.total_payout_amount, 30)

	def ledger(self, consignor, date, kind, amount):
		self.s.add("Consignor Ledger Entry", consignor=consignor, posting_date=date, entry_type=kind, amount=amount)

	def test_closing_balance_keeps_a_negative_balance_after_a_return(self):
		# Sale +19.20, payout -19.20, return -19.20 in December: the month nets to 0, the balance is -19.20.
		self.consignor(enabled=0, consignor_status="Ended", account_balance=-19.20)
		self.ledger("consignor.one", "2026-12-05", "Sale", 19.20)
		self.ledger("consignor.one", "2026-12-10", "Payout", -19.20)
		self.ledger("consignor.one", "2026-12-20", "Sale Return", -19.20)
		self.assertEqual(self.rent.get_closing_balance("consignor.one", "2026-12-31"), -19.20)
		# Entries after the month are left out, so regenerating later gives the same closing balance.
		self.ledger("consignor.one", "2027-01-03", "Sale", 5)
		self.s.find("Store Consignor", "consignor.one")[0].account_balance = -14.20
		self.assertEqual(self.rent.get_closing_balance("consignor.one", "2026-12-31"), -19.20)

	def test_closing_balance_of_a_normal_consignor_and_rent_carried_forward_unchanged(self):
		self.consignor("normal", account_balance=42.50)
		self.ledger("normal", "2026-12-05", "Sale", 42.50)
		self.assertEqual(self.rent.get_closing_balance("normal", "2026-12-31"), 42.50)
		# Rent logic is unchanged: carried amounts stay positive amounts owed.
		report = Doc(self.s, total_payment_to_consignor=10)
		self.rent.set_report_fees(report, [{"amount": 30}], carried=0)
		self.assertEqual((report.total_after_fees, report.carried_forward), (0, 20))

	def test_closing_balance_is_always_in_the_csv(self):
		downloads = importlib.import_module("retail_consignor_management.downloads")
		report = Doc(self.s, consignor_name="One", month_of_sales="2026-12", total_month_sales=0,
		             total_payment_to_consignor=0, closing_balance=-19.20, summary_of_consignor_sales=[])
		self.assertIn(["Closing balance", -19.20], downloads.get_report_rows(report))
		report.closing_balance = 12
		self.assertIn(["Closing balance", 12], downloads.get_report_rows(report))

	def test_december_closing_balance_matches_ledger_when_account_was_left_at_zero(self):
		# Stored CSRs showed $0.00 while Alijuna and artbyJFM were owed $412.50 and $285.87.
		self.consignor("alijuna", account_balance=0)
		self.ledger("alijuna", "2026-12-05", "Sale", 412.50)
		self.assertEqual(self.rent.get_closing_balance("alijuna", "2026-12-31"), 412.50)
		self.consignor("artbyjfm", account_balance=0)
		self.ledger("artbyjfm", "2026-12-08", "Sale", 285.87)
		self.assertEqual(self.rent.get_closing_balance("artbyjfm", "2026-12-31"), 285.87)

	def test_gst_registered_consignor_is_charged_gst_on_their_share(self):
		reports = importlib.import_module("retail_consignor_management.monthly_reports")
		self.s.add("Store Consignor", name="alijuna", brand_name="Alijuna", gst="yes", consignor_rate=50, payment_method="e-transfer")
		self.s.add("Store Consignor", name="nongst", brand_name="No GST", gst="no", consignor_rate=50, payment_method="e-transfer")
		self.assertEqual(reports.get_report_gst("alijuna", 412.50), 20.63)
		self.assertEqual(reports.get_report_gst("nongst", 412.50), 0)
		self.s.add(
			"Consignor Sales Report", name="CSR-GST", email_id="alijuna", month_of_sales="2026-12",
			total_payment_to_consignor=412.50, total_gst=0, closing_balance=0,
		)
		reports.recompute_monthly_report_balances(name="CSR-GST")
		self.assertEqual(self.s.find("Consignor Sales Report", "CSR-GST")[0].total_gst, 20.63)

	def test_staff_can_recompute_stored_closing_balances(self):
		reports = importlib.import_module("retail_consignor_management.monthly_reports")
		self.consignor("alijuna", account_balance=0)
		self.ledger("alijuna", "2026-12-05", "Sale", 412.50)
		self.s.add(
			"Consignor Sales Report", name="CSR-2026-12-01", email_id="alijuna",
			month_of_sales="2026-12", closing_balance=0, report_status="Sent", report_sent=1,
		)
		result = reports.recompute_monthly_report_balances(month="2026-12")
		self.assertEqual(result["updated"], 1)
		self.assertEqual(self.s.find("Consignor Sales Report", "CSR-2026-12-01")[0].closing_balance, 412.50)

	def test_negative_balances_report_is_a_standard_report_builder_report(self):
		path = ROOT / "retail_consignor_management/retail_consignor_management/report/consignor_negative_balances/consignor_negative_balances.json"
		report = json.loads(path.read_text())
		self.assertEqual(report["name"], "Consignor Negative Balances")
		self.assertEqual(report["report_name"], "Consignor Negative Balances")
		self.assertEqual((report["report_type"], report["ref_doctype"], report["is_standard"]), ("Report Builder", "Store Consignor", "Yes"))
		settings = json.loads(report["json"])
		self.assertEqual(settings["filters"], [["Store Consignor", "account_balance", "<", 0]])
		self.assertEqual(settings["order_by"], "account_balance asc")
		for field in ("enabled", "consignor_status"):
			self.assertIn([field, "Store Consignor"], settings["fields"])
		fields = {f["fieldname"] for f in json.loads(
			(ROOT / "retail_consignor_management/retail_consignor_management/doctype/store_consignor/store_consignor.json").read_text()
		)["fields"]}
		for _dt, field, _op, _value in settings["filters"]:
			self.assertIn(field, fields)
		for field, _dt in settings["fields"]:
			self.assertIn(field, fields)


if __name__ == "__main__":
	unittest.main()
