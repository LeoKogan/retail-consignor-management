"""Consignment receiving (Consignor Dropoff) and returns (Consignor Adjustment).

* Approved Consignor Dropoff -> Material Receipt at supply price
  (retail price x consignor rate), crediting the company's Consignment Stock
  Clearing liability account.
* Approved Consignor Adjustment -> Material Issue at stock valuation, debiting
  the same clearing account.
* Cancelling either document cancels its Stock Entry.
* Company, warehouses and clearing account are resolved from Consignor Settings
  or the site's defaults. Nothing is tied to a specific company or store.
* ERPNext stock posting is enabled in Consignor Settings or by the site_config
  flag dropoff_posts_stock. It is off until one of these is enabled.
"""

import frappe
from frappe import _
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import cint, flt, nowtime

from retail_consignor_management.stock import is_historical

CLEARING_ACCOUNT_NAME = "Consignment Stock Clearing"
CLEARING_PREFERRED_NUMBER = "2220"
DEFAULT_CONSIGNOR_RATE = 50.0
STORE_STAFF_ROLE = "Store Associate"
STORE_MANAGER_ROLE = "Store Manager"
SALES_ROLE = "Sales Associate"
DRAFT_EDITOR_ROLES = (STORE_STAFF_ROLE, "Consignor Manager", STORE_MANAGER_ROLE)
APPROVER_ROLES = ("Consignor Manager", STORE_MANAGER_ROLE, STORE_STAFF_ROLE, "System Manager")
LEGACY_SCRIPTS = ("Quantity Increase", "Quantity Decrease")
FLAG = "dropoff_posts_stock"
OUTLET_GROUP = "Retail"  # the group warehouse that holds the stores, also in the Retail app


def _setting(fieldname):
	if not frappe.db.exists("DocType", "Consignor Settings"):
		return None
	return frappe.db.get_single_value("Consignor Settings", fieldname)


def get_company(required=True):
	"""Consignor Settings -> site config -> global default -> the only company."""
	company = _setting("company") or frappe.conf.get("consignor_company")
	if not company:
		company = frappe.db.get_single_value("Global Defaults", "default_company")
	if not company:
		companies = frappe.get_all("Company", pluck="name", order_by="creation asc", limit_page_length=2)
		if len(companies) == 1:
			company = companies[0]
	if company and not frappe.db.exists("Company", company):
		if required:
			frappe.throw(_("Company {0} does not exist. Select a Company in Consignor Settings.").format(company))
		return None
	if not company and required:
		frappe.throw(
			_("No company is configured for consignment. Create a Company, then select it in Consignor Settings.")
		)
	return company or None


def get_company_abbr(company=None):
	company = company or get_company()
	return frappe.db.get_value("Company", company, "abbr")


def get_allowed_warehouses(company=None):
	"""The stores: enabled, non-group warehouses of the company in the outlet group of Consignor
	Settings, or listed there, or under the group named Retail. Other warehouses never count."""
	company = company or get_company(required=False)
	if not company:
		return []
	rows = frappe.get_all(
		"Warehouse",
		filters={"company": company, "is_group": 0, "disabled": 0},
		fields=["name"],
		order_by="name asc",
	)
	group = _setting("outlet_warehouse_group")
	if group:
		inside = get_group_warehouses(group)
		return [r.name for r in rows if r.name in inside]
	restricted = []
	if frappe.db.exists("DocType", "Consignor Settings Warehouse"):
		restricted = frappe.get_all(
			"Consignor Settings Warehouse",
			filters={"parent": "Consignor Settings", "parenttype": "Consignor Settings"},
			pluck="warehouse",
		)
	if restricted:
		return [r.name for r in rows if r.name in restricted]
	retail = frappe.db.get_value(
		"Warehouse", {"warehouse_name": OUTLET_GROUP, "company": company, "is_group": 1, "disabled": 0}, "name"
	)
	inside = get_group_warehouses(retail) if retail else []
	return [r.name for r in rows if r.name in inside]


def no_stores_message():
	if "System Manager" not in frappe.get_roles():
		return _("There are no stores yet. Ask an administrator to set up the stores.")
	return _("There are no stores yet. Use Set Up Stores in the Store Outlets list, or add each store under the {0} group in the Warehouse tree.").format(
		_setting("outlet_warehouse_group") or OUTLET_GROUP
	)


def get_group_warehouses(group):
	"""Everything below a group warehouse, at any depth."""
	bounds = frappe.db.get_value("Warehouse", group, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return []
	return frappe.get_all(
		"Warehouse", filters={"lft": [">", bounds.lft], "rgt": ["<", bounds.rgt]}, pluck="name", limit_page_length=0
	)


def clearing_account_name(company=None):
	"""Return the clearing account for the company if it exists, else None."""
	company = company or get_company()
	configured = _setting("clearing_account")
	if configured:
		return configured
	return frappe.db.get_value(
		"Account", {"company": company, "account_name": CLEARING_ACCOUNT_NAME}, "name"
	)


def posting_enabled():
	"""Enabled by Consignor Settings or site_config.json dropoff_posts_stock (default off)."""
	return bool(cint(frappe.conf.get(FLAG))) or bool(cint(_setting("enable_stock_posting")))


# ---------------------------------------------------------------------------
# Staff store warehouse default
# ---------------------------------------------------------------------------


@frappe.whitelist()
def get_default_store_warehouse(user=None):
	"""Return the default consignment warehouse for a staff user, or None.

	Resolution order:
	1. User Permission on Warehouse (preferring is_default=1).
	2. User default for Warehouse.
	3. Assigned POS Profile warehouse (preferring default=1).
	4. Active Employee.branch matching a warehouse name.
	5. Consignor Settings default warehouse.
		6. The only allowed warehouse, if there is just one.
	"""
	current = frappe.session.user
	user = user or current
	if not user or user == "Guest" or current == "Guest":
		return None
	if user != current and not frappe.has_permission("Consignor Settings", "read"):
		frappe.throw(_("Not permitted to read another user's default warehouse."), frappe.PermissionError)
	if frappe.db.get_value("User", user, "user_type") != "System User":
		return None

	company = get_company(required=False)
	if not company:
		return None
	allowed = get_allowed_warehouses(company)
	if not allowed:
		return None

	perms = frappe.get_all(
		"User Permission",
		filters={"user": user, "allow": "Warehouse", "for_value": ["in", allowed]},
		fields=["for_value", "is_default"],
		order_by="is_default desc, creation asc",
	)
	if perms:
		return perms[0].for_value

	default_wh = frappe.defaults.get_user_default("Warehouse", user=user)
	if default_wh in allowed:
		return default_wh

	pos_rows = frappe.db.sql(
		"""
		select pp.warehouse
		from `tabPOS Profile User` ppu
		join `tabPOS Profile` pp on pp.name = ppu.parent
		where ppu.user = %s and pp.company = %s and pp.disabled = 0
		order by ppu.`default` desc, pp.creation asc
		""",
		(user, company),
		as_dict=True,
	)
	for row in pos_rows:
		if row.warehouse in allowed:
			return row.warehouse

	branch = frappe.db.get_value("Employee", {"user_id": user, "status": "Active"}, "branch")
	if branch:
		mapping = frappe.conf.get("consignor_branch_warehouses") or {}
		if isinstance(mapping, dict) and mapping.get(branch) in allowed:
			return mapping[branch]
		for wh in allowed:
			if frappe.db.get_value("Warehouse", wh, "warehouse_name") == branch:
				return wh

	for candidate in (_setting("default_warehouse"),):
		if candidate in allowed:
			return candidate

	if len(allowed) == 1:
		return allowed[0]
	return None


@frappe.whitelist()
def get_warehouse_options():
	"""Warehouse choices for the Desk forms."""
	if frappe.session.user == "Guest" or frappe.db.get_value(
		"User", frappe.session.user, "user_type"
	) != "System User":
		return {"company": None, "warehouses": []}
	company = get_company(required=False)
	return {"company": company, "warehouses": get_allowed_warehouses(company) if company else []}


def _is_editable(doc):
	"""A draft, or a draft being approved: consignors can't choose a warehouse, so staff may not have."""
	return doc.docstatus == 0 or getattr(doc, "_action", None) == "submit"


def check_store(doc, fieldname, label):
	"""Refuse a warehouse that isn't a store when the form is saved, not only on approval."""
	if _is_editable(doc) and doc.get(fieldname) and posting_enabled() and not is_historical(doc):
		_validate_warehouse(doc.get(fieldname), label, doc.name, get_company())


def set_default_dropoff_warehouse(doc, method=None):
	"""Hook: Consignor Dropoff before_validate. Prefill Receiving Warehouse for staff."""
	if _is_editable(doc) and not doc.get("custom_target_warehouse"):
		wh = get_default_store_warehouse()
		if wh:
			doc.custom_target_warehouse = wh
	check_store(doc, "custom_target_warehouse", _("Receiving Store"))


def set_default_adjustment_warehouse(doc, method=None):
	"""Hook: Consignor Adjustment before_validate. Prefill Return Warehouse for staff."""
	if _is_editable(doc) and not doc.get("custom_source_warehouse"):
		wh = get_default_store_warehouse()
		if wh:
			doc.custom_source_warehouse = wh
	check_store(doc, "custom_source_warehouse", _("Return From Store"))


# ---------------------------------------------------------------------------
# Idempotent setup
# ---------------------------------------------------------------------------


def _clearing_parent(company):
	for name in ("Stock Liabilities", "Current Liabilities"):
		parent = frappe.db.get_value(
			"Account",
			{"company": company, "account_name": name, "is_group": 1, "root_type": "Liability"},
			"name",
		)
		if parent:
			return parent
	roots = frappe.get_all(
		"Account",
		filters={"company": company, "is_group": 1, "root_type": "Liability"},
		pluck="name",
		order_by="lft asc",
		limit_page_length=1,
	)
	return roots[0] if roots else None


def ensure_clearing_account(company=None, required=True):
	"""Create the company's Consignment Stock Clearing account if missing."""
	company = company or get_company(required=required)
	if not company:
		return None, False, "no company configured"
	existing = clearing_account_name(company)
	if existing:
		return existing, False, "already existed"

	parent = _clearing_parent(company)
	if not parent:
		if required:
			frappe.throw(
				_("Company {0} has no liability group account. Create a chart of accounts or select a clearing account in Consignor Settings.").format(company)
			)
		return None, False, "no liability group account"

	number_taken = frappe.db.exists(
		"Account", {"company": company, "account_number": CLEARING_PREFERRED_NUMBER}
	)
	number = "" if number_taken else CLEARING_PREFERRED_NUMBER

	acc = frappe.get_doc(
		{
			"doctype": "Account",
			"account_name": CLEARING_ACCOUNT_NAME,
			"account_number": number,
			"company": company,
			"parent_account": parent,
			"root_type": "Liability",
			"report_type": "Balance Sheet",
			"is_group": 0,
			"account_currency": frappe.db.get_value("Company", company, "default_currency"),
		}
	)
	# Keep a single clearing account on the selected company, even if it is a child company.
	acc.flags.ignore_root_company_validation = True
	acc.insert(ignore_permissions=True)
	return acc.name, True, ("2220 was free" if number else "2220 taken, left unnumbered")


def ensure_custom_fields():
	"""Ensure the warehouse and Stock Entry link fields exist (also shipped as fixtures)."""
	import json

	with open(frappe.get_app_path("retail_consignor_management", "fixtures", "custom_field.json"), encoding="utf-8") as f:
		records = json.load(f)
	fields = {}
	for record in records:
		if record["fieldname"] not in (
			"custom_target_warehouse",
			"custom_source_warehouse",
			"custom_stock_entry",
			"custom_dropoff",
			"custom_consignor_adjustment",
		):
			continue
		df = {k: v for k, v in record.items() if k not in ("doctype", "name", "dt")}
		fields.setdefault(record["dt"], []).append(df)
	create_custom_fields(fields, ignore_validate=True, update=False)


def ensure_dropoff_permissions():
	"""Give store staff read access to warehouses, products and items.

	Permissions on Consignor Dropoff and Consignor Adjustment are defined in
	their DocTypes. Existing custom permissions are preserved.
	"""
	from frappe.permissions import add_permission, update_permission_property

	for dt, roles in (
		("Warehouse", (STORE_STAFF_ROLE, STORE_MANAGER_ROLE, "Consignor Manager")),
		("Consignor Product", (STORE_STAFF_ROLE, STORE_MANAGER_ROLE)),
		# Approving a variant creates its Item, and ERPNext then checks that the approver can read the template.
		("Item", (STORE_MANAGER_ROLE, "Consignor Manager")),
		("Brand", (STORE_MANAGER_ROLE, "Consignor Manager")),
	):
		for role in roles:
			if not frappe.db.exists("Custom DocPerm", {"parent": dt, "role": role, "permlevel": 0}):
				add_permission(dt, role, 0)
			update_permission_property(dt, role, 0, "read", 1)
			update_permission_property(dt, role, 0, "select", 1)

	# Frappe opens the Consignor Inventory report only with this right. Sales Associates get no other
	# right on products: even looking them up would show the consignors' email addresses.
	rule = {"parent": "Consignor Product", "role": SALES_ROLE, "permlevel": 0}
	if not frappe.db.exists("Custom DocPerm", rule):
		add_permission("Consignor Product", SALES_ROLE, 0, "report")
		for ptype in ("read", "export", "print", "email", "share"):  # Frappe turns these on in a new rule
			update_permission_property("Consignor Product", SALES_ROLE, 0, ptype, 0)
	if not frappe.db.get_value("Custom DocPerm", rule, "read"):  # a rule with read was made by an administrator
		update_permission_property("Consignor Product", SALES_ROLE, 0, "select", 0)
	for role in (STORE_STAFF_ROLE, SALES_ROLE):
		update_permission_property("Consignor Product", role, 0, "report", 1)


WORKFLOWS = (
	{
		"name": "Consignor Dropoff Workflow",
		"doctype": "Consignor Dropoff",
		"initial": "Created",
		"editors": DRAFT_EDITOR_ROLES,
		"approvers": APPROVER_ROLES,
		"states": (
			("Created", "0", "Created"),
			("Sent", "0", "Sent"),
			("On Hold", "0", "On Hold"),
			("Received", "1", "Received"),
			("Received Adjusted", "1", "Received Adjusted"),
			("Rejected", "1", "Rejected"),
			# Internal state only: Frappe needs a cancelled workflow state.
			("Cancelled", "2", "Rejected"),
		),
		"transitions": (
			("Send", "Created", "Sent"),
			("Receive", "Sent", "Received"),
			("Receive Adjusted", "Sent", "Received Adjusted"),
			("Put On Hold", "Sent", "On Hold"),
			("Reject", "Sent", "Rejected"),
			("Receive", "On Hold", "Received"),
			("Receive Adjusted", "On Hold", "Received Adjusted"),
			("Reject", "On Hold", "Rejected"),
			("Cancel", "Received", "Cancelled"),
			("Cancel", "Received Adjusted", "Cancelled"),
		),
	},
	{
		"name": "Consignor Return Workflow",
		"doctype": "Consignor Adjustment",
		"initial": "Prepared",
		"editors": ("Consignor Manager",),
		"approvers": ("Consignor Manager", "System Manager"),
		"states": (
			("Prepared", "0", "Prepared"),
			("Approved", "1", "Approved"),
			("Cancelled", "2", "Cancelled"),
		),
		"transitions": (
			("Approve", "Prepared", "Approved"),
			("Cancel", "Approved", "Cancelled"),
		),
	},
)


def ensure_workflows():
	"""Create approval workflows if the DocType has no workflow yet."""
	styles = {
		"Created": "",
		"Sent": "Primary",
		"On Hold": "Warning",
		"Received": "Success",
		"Received Adjusted": "Success",
		"Prepared": "",
		"Approved": "Success",
		"Rejected": "Danger",
		"Cancelled": "Danger",
	}
	for spec in WORKFLOWS:
		if frappe.db.exists("Workflow", spec["name"]) or frappe.db.exists(
			"Workflow", {"document_type": spec["doctype"]}
		):
			continue
		for state, _docstatus, _status in spec["states"]:
			if not frappe.db.exists("Workflow State", state):
				frappe.get_doc(
					{"doctype": "Workflow State", "workflow_state_name": state, "style": styles[state]}
				).insert(ignore_permissions=True)
		for action, _state, _next in spec["transitions"]:
			if not frappe.db.exists("Workflow Action Master", action):
				frappe.get_doc(
					{"doctype": "Workflow Action Master", "workflow_action_name": action}
				).insert(ignore_permissions=True)

		transitions = []
		for action, state, nxt in spec["transitions"]:
			roles = spec["approvers"]
			if spec["doctype"] == "Consignor Dropoff":
				# Consignors may only send; the controller keeps stock changes with managers.
				if nxt == "Sent":
					roles = tuple(spec["approvers"]) + ("Consignor", "Consignor User")
			for role in roles:
				transitions.append(
					{
						"state": state,
						"action": action,
						"next_state": nxt,
						"allowed": role,
						"allow_self_approval": 1,
					}
				)
		frappe.get_doc(
			{
				"doctype": "Workflow",
				"workflow_name": spec["name"],
				"document_type": spec["doctype"],
				"is_active": 1,
				"override_status": 0,
				"send_email_alert": 0,
				"workflow_state_field": "workflow_state",
				"states": [
					{
						"state": state,
						"doc_status": docstatus,
						"allow_edit": role,
						"update_field": "status",
						"update_value": status,
						"send_email": 0,
					}
					for state, docstatus, status in spec["states"]
					# Frappe allows one editing role per row, so drafts get a row for each role.
					for role in (
						tuple(spec["editors"]) + ("Consignor", "Consignor User")
						if spec["doctype"] == "Consignor Dropoff" and state == "Created"
						else (spec["editors"] if docstatus == "0" else ("Consignor Manager",))
						)
				],
				"transitions": transitions,
			}
		).insert(ignore_permissions=True)


def replace_dropoff_workflow():
	"""Replace this app's drop-off workflow with the Created -> Sent -> review workflow."""
	name = "Consignor Dropoff Workflow"
	if not frappe.db.exists("Workflow", name):
		ensure_workflows()
		return
	old = frappe.get_doc("Workflow", name)

	spec = WORKFLOWS[0]
	styles = {
		"Created": "",
		"Sent": "Primary",
		"On Hold": "Warning",
		"Received": "Success",
		"Received Adjusted": "Success",
		"Rejected": "Danger",
		"Cancelled": "Danger",
	}
	states, transitions = [], []
	for state, docstatus, status in spec["states"]:
		if not frappe.db.exists("Workflow State", state):
			frappe.get_doc(
				{"doctype": "Workflow State", "workflow_state_name": state, "style": styles[state]}
			).insert(ignore_permissions=True)
		if docstatus == "0":
			editors = tuple(spec["editors"])
			if state == "Created":
				editors += ("Consignor", "Consignor User")
		else:
			editors = ("Consignor Manager",)
		for role in editors:
			states.append({
				"state": state,
				"doc_status": docstatus,
				"allow_edit": role,
				"update_field": "status",
				"update_value": status,
				"send_email": 0,
			})
	for action, state, nxt in spec["transitions"]:
		if not frappe.db.exists("Workflow Action Master", action):
			frappe.get_doc(
				{"doctype": "Workflow Action Master", "workflow_action_name": action}
			).insert(ignore_permissions=True)
		roles = tuple(spec["approvers"])
		if nxt == "Sent":
			roles += ("Consignor", "Consignor User")
		for role in roles:
			transitions.append({
				"state": state,
				"action": action,
				"next_state": nxt,
				"allowed": role,
				"allow_self_approval": 1,
			})
	old.set("states", states)
	old.set("transitions", transitions)
	old.save(ignore_permissions=True)


def update_workflow_roles():
	"""Bring the roles on workflows this app created earlier up to date.

	Roles this app doesn't manage, and other workflows, are left alone.
	"""
	managed = set(APPROVER_ROLES)
	for spec in WORKFLOWS:
		if not frappe.db.exists("Workflow", spec["name"]):
			continue
		workflow = frappe.get_doc("Workflow", spec["name"])
		draft = next((s for s in workflow.states if s.state == spec["initial"]), None)
		if not draft:
			continue
		draft = {
			f: draft.get(f)
			for f in ("state", "doc_status", "update_field", "update_value", "send_email")
		}
		before = _workflow_roles(workflow)

		def removed(role, allowed):
			return role in managed and role not in allowed

		states = [
			s for s in workflow.states
			if not (s.state == spec["initial"] and removed(s.allow_edit, spec["editors"]))
		]
		transitions = [t for t in workflow.transitions if not removed(t.allowed, spec["approvers"])]
		workflow.set("states", states)
		workflow.set("transitions", transitions)
		editors = {s.allow_edit for s in states if s.state == spec["initial"]}
		wanted_editors = tuple(spec["editors"])
		if spec["doctype"] == "Consignor Dropoff":
			wanted_editors += ("Consignor", "Consignor User")
		for role in wanted_editors:
			if role not in editors:
				workflow.append("states", {**draft, "allow_edit": role})
		# Frappe starts new documents in the first state listed.
		workflow.states.sort(key=lambda s: s.state != spec["initial"])
		for idx, state in enumerate(workflow.states, 1):
			state.idx = idx
		existing = {(t.state, t.action, t.next_state, t.allowed) for t in transitions}
		for t in [t for t in transitions if t.allowed == "Consignor Manager"]:
			for role in spec["approvers"]:
				if (t.state, t.action, t.next_state, role) not in existing:
					workflow.append(
						"transitions",
						{
							"state": t.state,
							"action": t.action,
							"next_state": t.next_state,
							"allowed": role,
							"allow_self_approval": t.allow_self_approval,
							"condition": t.condition,
						},
					)
		if _workflow_roles(workflow) != before:
			workflow.save(ignore_permissions=True)


def _workflow_roles(workflow):
	return (
		workflow.states[0].state if workflow.states else None,
		{(s.state, s.allow_edit) for s in workflow.states},
		{(t.state, t.action, t.next_state, t.allowed) for t in workflow.transitions},
	)


def ensure_store_staff_role(assign_users=False):
	"""Create Store Associate. Optionally grant it to enabled staff managers.

	Users are never assigned automatically during install or migration.
	"""
	if not frappe.db.exists("Role", STORE_STAFF_ROLE):
		frappe.get_doc(
			{"doctype": "Role", "role_name": STORE_STAFF_ROLE, "desk_access": 1}
		).insert(ignore_permissions=True)
	changed = []
	if not assign_users:
		return changed
	users = frappe.get_all(
		"Has Role",
		filters={"role": "Consignor Manager", "parenttype": "User"},
		pluck="parent",
	)
	for user in sorted(set(users)):
		if user in ("Administrator", "Guest"):
			continue
		u = frappe.get_doc("User", user)
		if not u.enabled or u.user_type != "System User":
			continue
		if STORE_STAFF_ROLE not in [r.role for r in u.roles]:
			u.add_roles(STORE_STAFF_ROLE)
			changed.append(user)
	return changed


def install_consignment_setup():
	"""Install/migrate hook. Safe before the setup wizard has created a company."""
	from retail_consignor_management.variants import ensure_variant_options

	ensure_custom_fields()
	ensure_store_staff_role(assign_users=False)
	ensure_dropoff_permissions()
	ensure_workflows()
	ensure_variant_options()
	company = get_company(required=False)
	if company:
		ensure_clearing_account(company, required=False)


def setup_stage3(assign_users=0, disable_legacy_script=0):
	"""Manual idempotent setup.

	bench --site <site> execute retail_consignor_management.consignment_dropoff.setup_stage3
	"""
	account, created, note = ensure_clearing_account()
	ensure_custom_fields()
	assigned = ensure_store_staff_role(assign_users=cint(assign_users))
	ensure_dropoff_permissions()
	ensure_workflows()

	disabled = []
	if cint(disable_legacy_script):
		for script_name in LEGACY_SCRIPTS:
			if frappe.db.exists("Server Script", script_name) and not frappe.db.get_value(
				"Server Script", script_name, "disabled"
			):
				ss = frappe.get_doc("Server Script", script_name)
				ss.disabled = 1
				ss.save(ignore_permissions=True)
				disabled.append(script_name)
		if disabled:
			frappe.cache.delete_value("server_script_map")

	return {
		"company": get_company(),
		"clearing_account": account,
		"account_created": created,
		"account_number": note,
		"store_associate_granted_to": assigned,
		"legacy_scripts_disabled": disabled,
		"stock_posting_enabled": posting_enabled(),
	}


# ---------------------------------------------------------------------------
# Pricing helpers
# ---------------------------------------------------------------------------


def _normalise_rate(rate):
	"""Rates are stored as percent (50 = 50%). A few rows hold a fraction (0.5)."""
	rate = flt(rate)
	if 0 < rate <= 1:
		rate = rate * 100
	return rate


def get_consignor_rate(product):
	"""Consignor rate in percent for a Consignor Product.

	Order: product-level rate if > 0; for a variant, then the rate of its main
	product; otherwise the Store Consignor rate, so a
	consignor explicitly kept at 0% stays 0%; otherwise the 50% default.
	"""
	product_rate = _normalise_rate(product.get("consignor_rate"))
	if product_rate > 0:
		return product_rate

	if product.get("variant_of"):
		main_rate = _normalise_rate(frappe.db.get_value("Consignor Product", product.variant_of, "consignor_rate"))
		if main_rate > 0:
			return main_rate

	if product.get("email_id") and frappe.db.exists("Store Consignor", product.email_id):
		consignor_rate = frappe.db.get_value("Store Consignor", product.email_id, "consignor_rate")
		if flt(consignor_rate) == 0:
			return 0.0  # explicit 0% consignor (disabled/test)
		return _normalise_rate(consignor_rate)
	return DEFAULT_CONSIGNOR_RATE


def get_retail_price(product, item_code):
	"""Retail price: Consignor Product sell price, else Standard Selling Item Price."""
	price = flt(product.get("product_sell_price"))
	if price > 0:
		return price
	return flt(
		frappe.db.get_value(
			"Item Price",
			{"item_code": item_code, "price_list": "Standard Selling", "selling": 1},
			"price_list_rate",
		)
	)


def get_paid_price(product, item_code):
	"""The price the consignor's share is worked out from. The store's own discounts don't lower it."""
	from retail_consignor_management.pricing import get_consignor_price

	return get_consignor_price(product) or get_retail_price(product, item_code)


def resolve_item_code(product):
	"""Map a Consignor Product to its ERPNext Item (link field, product_id, then SKU)."""
	if product.get("item") and frappe.db.exists("Item", product.item):
		return product.item
	# Item.product_id belongs to retail_store; skip this match if the field is absent.
	if product.get("product_id") and frappe.db.has_column("Item", "product_id"):
		item = frappe.db.get_value("Item", {"product_id": product.product_id}, "name")
		if item:
			return item
	if product.get("product_sku") and frappe.db.exists("Item", product.product_sku):
		return product.product_sku
	if frappe.db.exists("Item", product.name):
		return product.name
	frappe.throw(
		_("Line {0}: no ERPNext Item is linked to this Consignor Product.").format(
			frappe.bold(product.name)
		)
	)


# ---------------------------------------------------------------------------
# Shared warehouse & Stock Entry helpers
# ---------------------------------------------------------------------------


def _validate_warehouse(wh, label, doc_name, company):
	if not wh:
		frappe.throw(_("Set the {0} on {1} before approving it.").format(label, doc_name))
	allowed = get_allowed_warehouses(company)
	if not allowed:
		frappe.throw(
			no_stores_message()
		)
	if wh not in allowed:
		frappe.throw(
			_("{0}: {1} is not one of the stores. Choose a warehouse under the {2} group.").format(
				label, wh, _setting("outlet_warehouse_group") or OUTLET_GROUP
			)
		)
	return wh


def _require_clearing_account(company):
	account = clearing_account_name(company)
	if not account:
		account, _created, _note = ensure_clearing_account(company)
	details = frappe.db.get_value(
		"Account", account, ["company", "is_group", "root_type", "disabled"], as_dict=True
	) if account else None
	if (
		not details
		or details.company != company
		or details.is_group
		or details.root_type != "Liability"
		or details.disabled
	):
		frappe.throw(
			_("Select an enabled liability ledger account of company {0} as the clearing account in Consignor Settings.").format(company)
		)
	return account


def dropoff_lines(doc):
	"""Return (Consignor Product, quantity) pairs from either drop-off item table."""
	if doc.get("items_section"):
		return [(row.get("product"), row.get("quantity")) for row in doc.get("items_section")]
	return [(row.get("product_name"), row.get("quantity")) for row in (doc.get("product_name") or [])]


def _load_product(name, doc):
	if not name:
		frappe.throw(_("{0} has a line without a Consignor Product.").format(doc.name))
	product = frappe.get_doc("Consignor Product", name)
	if doc.get("consignor") and product.get("email_id") != doc.get("consignor"):
		frappe.throw(
			_("Product {0} does not belong to consignor {1}.").format(name, doc.get("consignor"))
		)
	return product


# ---------------------------------------------------------------------------
# Drop-off receiving (Material Receipt)
# ---------------------------------------------------------------------------


def _existing_submitted_stock_entry(dropoff_name):
	return frappe.db.get_value("Stock Entry", {"custom_dropoff": dropoff_name, "docstatus": 1}, "name")


def build_stock_entry(doc):
	"""Build (not insert) the Material Receipt for an approved drop-off."""
	company = get_company()
	warehouse = _validate_warehouse(doc.get("custom_target_warehouse"), "Receiving Store", doc.name, company)
	account = _require_clearing_account(company)

	se = frappe.new_doc("Stock Entry")
	se.stock_entry_type = "Material Receipt"
	se.purpose = "Material Receipt"
	se.company = company
	se.custom_dropoff = doc.name
	# Post on the approval day: drop-off dates can be old and stock may already
	# have been reconciled after them.
	se.set_posting_time = 1
	se.posting_date = frappe.utils.nowdate()
	se.posting_time = nowtime()
	se.remarks = _("Consignor Stock Drop-off {0} from {1}").format(doc.name, doc.consignor or "")

	cost_center = frappe.db.get_value("Company", company, "cost_center")
	for product_name, quantity in dropoff_lines(doc):
		qty = flt(quantity)
		if qty <= 0:
			continue
		product = _load_product(product_name, doc)
		item_code = resolve_item_code(product)
		retail = get_paid_price(product, item_code)
		rate = get_consignor_rate(product)
		supply_price = flt(retail * rate / 100.0, 6)
		se.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				"t_warehouse": warehouse,
				"basic_rate": supply_price,
				# keep our supply price; do not let ERPNext replace it with a valuation rate
				"set_basic_rate_manually": 1,
				# 0% consignors legitimately receive stock at zero value
				"allow_zero_valuation_rate": 1 if supply_price == 0 else 0,
				# Difference Account = credit side of the receipt
				"expense_account": account,
				"cost_center": cost_center,
			},
		)

	if not se.items:
		frappe.throw(_("Consignor Stock Drop-off {0} has no line with a quantity above zero.").format(doc.name))
	return se


def post_dropoff_stock(doc, method=None):
	"""Hook: Consignor Dropoff on_submit. Posts stock only for Received drop-offs."""
	state = doc.get("workflow_state")
	received = state in ("Received", "Received Adjusted", "Approved") or (
		not state and doc.get("status") in ("Received", "Received Adjusted")
	)
	if not received:
		return  # Rejected drop-offs are submitted too, but must not post stock
	# Historical documents are archived without creating ERPNext stock movements.
	if is_historical(doc):
		return
	if not posting_enabled():
		return

	# Serialise concurrent approvals of the same drop-off.
	frappe.db.sql("select name from `tabConsignor Dropoff` where name=%s for update", doc.name)

	existing = _existing_submitted_stock_entry(doc.name)
	if existing:
		if doc.get("custom_stock_entry") != existing:
			doc.db_set("custom_stock_entry", existing, update_modified=False)
		return existing

	se = build_stock_entry(doc)
	se.flags.ignore_permissions = True
	se.insert(ignore_permissions=True)  # approval right is enforced by the workflow
	se.submit()
	doc.db_set("custom_stock_entry", se.name, update_modified=False)
	return se.name


def reverse_dropoff_stock(doc, method=None):
	"""Hook: Consignor Dropoff on_cancel. Cancels the linked Material Receipt."""
	entries = set(
		frappe.get_all("Stock Entry", filters={"custom_dropoff": doc.name, "docstatus": 1}, pluck="name")
	)
	linked = doc.get("custom_stock_entry")
	if linked and frappe.db.get_value("Stock Entry", linked, "docstatus") == 1:
		entries.add(linked)

	for name in sorted(entries):
		se = frappe.get_doc("Stock Entry", name)
		se.flags.ignore_permissions = True
		se.flags.ignore_links = True
		se.cancel()

	if entries:
		doc.db_set("custom_stock_entry", None, update_modified=False)


@frappe.whitelist()
def repost_dropoff_stock(dropoff):
	"""Manual, idempotent re-trigger for managers (e.g. approved while flag was off)."""
	frappe.only_for(["System Manager", "Consignor Manager", "Stock Manager"])
	doc = frappe.get_doc("Consignor Dropoff", dropoff)
	if doc.docstatus != 1:
		frappe.throw(_("Consignor Stock Drop-off {0} is not approved.").format(dropoff))
	return post_dropoff_stock(doc)


# ---------------------------------------------------------------------------
# Consignor returns / decreases (Consignor Adjustment -> Material Issue)
# ---------------------------------------------------------------------------


def _existing_submitted_return_entry(adjustment_name):
	return frappe.db.get_value(
		"Stock Entry", {"custom_consignor_adjustment": adjustment_name, "docstatus": 1}, "name"
	)


def build_return_stock_entry(doc):
	"""Build (not insert) the stock entry: a Material Issue, or a Material Receipt for extra pieces a count found."""
	company = get_company()
	warehouse = _validate_warehouse(doc.get("custom_source_warehouse"), "Return From Store", doc.name, company)
	account = _require_clearing_account(company)

	se = frappe.new_doc("Stock Entry")
	adds = doc.get("stock_change") == "Add"
	se.stock_entry_type = se.purpose = "Material Receipt" if adds else "Material Issue"
	se.company = company
	se.custom_consignor_adjustment = doc.name
	se.set_posting_time = 1
	se.posting_date = frappe.utils.nowdate()
	se.posting_time = nowtime()
	title = _("Inventory count adjustment {0} for {1}") if doc.get("inventory_count") else _("Consignor Stock Return {0} for {1}")
	se.remarks = title.format(doc.name, doc.consignor or "")

	cost_center = frappe.db.get_value("Company", company, "cost_center")
	for row in doc.products:
		qty = flt(row.quantity)
		if qty <= 0:
			continue
		product = frappe.get_doc("Consignor Product", row.product_name)
		item_code = resolve_item_code(product)
		retail = get_paid_price(product, item_code)
		rate = get_consignor_rate(product)
		supply_price = flt(retail * rate / 100.0, 6)
		se.append(
			"items",
			{
				"item_code": item_code,
				"qty": qty,
				**({"t_warehouse": warehouse, "basic_rate": supply_price, "set_basic_rate_manually": 1} if adds else {"s_warehouse": warehouse}),
				# 0% consignors legitimately issue stock at zero value
				"allow_zero_valuation_rate": 1 if supply_price == 0 else 0,
				# Difference Account = debit side of the Material Issue (reverses
				# Consignment Stock Clearing against the stock account).
				"expense_account": account,
				"cost_center": cost_center,
			},
		)

	if not se.items:
		frappe.throw(_("Consignor Adjustment {0} has no line with a quantity above zero.").format(doc.name))
	return se


def post_adjustment_stock(doc, method=None):
	"""Hook: Consignor Adjustment on_submit. Issues stock out for Approved returns."""
	if doc.get("workflow_state") != "Approved":
		return
	# Historical documents are archived without creating ERPNext stock movements.
	if is_historical(doc):
		return
	if not posting_enabled():
		return

	# Serialise concurrent approvals of the same return.
	frappe.db.sql("select name from `tabConsignor Adjustment` where name=%s for update", doc.name)

	existing = _existing_submitted_return_entry(doc.name)
	if existing:
		if doc.get("custom_stock_entry") != existing:
			doc.db_set("custom_stock_entry", existing, update_modified=False)
		return existing

	se = build_return_stock_entry(doc)
	se.flags.ignore_permissions = True
	se.insert(ignore_permissions=True)  # approval right is enforced by the workflow
	se.submit()
	doc.db_set("custom_stock_entry", se.name, update_modified=False)
	return se.name


def reverse_adjustment_stock(doc, method=None):
	"""Hook: Consignor Adjustment on_cancel. Cancels the linked Material Issue."""
	entries = set(
		frappe.get_all(
			"Stock Entry", filters={"custom_consignor_adjustment": doc.name, "docstatus": 1}, pluck="name"
		)
	)
	linked = doc.get("custom_stock_entry")
	if linked and frappe.db.get_value("Stock Entry", linked, "docstatus") == 1:
		entries.add(linked)

	for name in sorted(entries):
		se = frappe.get_doc("Stock Entry", name)
		se.flags.ignore_permissions = True
		se.flags.ignore_links = True
		se.cancel()

	if entries:
		doc.db_set("custom_stock_entry", None, update_modified=False)


@frappe.whitelist()
def repost_adjustment_stock(adjustment):
	"""Manual, idempotent re-trigger for managers (e.g. approved while flag was off)."""
	frappe.only_for(["System Manager", "Consignor Manager", "Stock Manager"])
	doc = frappe.get_doc("Consignor Adjustment", adjustment)
	if doc.docstatus != 1:
		frappe.throw(_("Consignor Adjustment {0} is not approved.").format(adjustment))
	return post_adjustment_stock(doc)


# ---------------------------------------------------------------------------
# Portal adjustments, inventory counts and opening stock
# ---------------------------------------------------------------------------


def post_quantity_changes(changes, warehouse=None, remarks=None):
	"""Post (Consignor Product, quantity change) pairs to the warehouse, when stock posting is on.

	Increases become one Material Receipt and decreases one Material Issue. An error
	stops the whole request, so the consignor's stock and the warehouse stay equal.
	"""
	changes = [(product, flt(qty)) for product, qty in changes if flt(qty)]
	if not changes or not posting_enabled():
		return []
	company = get_company()
	warehouse = warehouse or get_default_store_warehouse()
	if not warehouse:
		frappe.throw(_("Choose the store whose stock changes."))
	_validate_warehouse(warehouse, _("Store"), _("this adjustment"), company)
	account = _require_clearing_account(company)
	cost_center = frappe.db.get_value("Company", company, "cost_center")

	entries = []
	for purpose, sign, warehouse_field in (
		("Material Receipt", 1, "t_warehouse"),
		("Material Issue", -1, "s_warehouse"),
	):
		lines = [(product, qty * sign) for product, qty in changes if qty * sign > 0]
		if not lines:
			continue
		se = frappe.new_doc("Stock Entry")
		se.stock_entry_type = se.purpose = purpose
		se.company = company
		se.set_posting_time = 1
		se.posting_date = frappe.utils.nowdate()
		se.posting_time = nowtime()
		se.remarks = remarks
		for product, qty in lines:
			item_code = resolve_item_code(product)
			supply_price = flt(get_paid_price(product, item_code) * get_consignor_rate(product) / 100.0, 6)
			line = {
				"item_code": item_code,
				"qty": qty,
				warehouse_field: warehouse,
				"allow_zero_valuation_rate": 1 if supply_price == 0 else 0,
				"expense_account": account,
				"cost_center": cost_center,
			}
			if sign > 0:
				line.update({"basic_rate": supply_price, "set_basic_rate_manually": 1})
			se.append("items", line)
		se.flags.ignore_permissions = True
		se.insert(ignore_permissions=True)  # the caller checks the role
		se.submit()
		entries.append(se.name)
	return entries


OPENING_BATCH = 200  # lines in one Stock Entry


@frappe.whitelist(methods=["POST"])
def post_opening_stock(warehouse=None, preview=0):
	"""Receive stock that consignors already hold here but that no warehouse has yet.

	Run once after turning on stock posting. Running it again posts only what is
	still missing. Quantity Per Outlet on the product says which store holds what;
	products without it go to the given warehouse or the default outlet. Nothing is
	posted for products under "check", where the quantities or the Item don't fit.
	Products with more in the warehouses than on the consignor's record are returned,
	not changed: sales at a till that is still open look like that.
	"""
	frappe.only_for(["System Manager", "Consignor Manager"])
	if not posting_enabled():
		frappe.throw(_("Turn on stock posting in Consignor Settings first."))
	warehouses = get_allowed_warehouses(get_company())
	stores = {}
	for name in warehouses:
		stores[name.lower()] = stores[(frappe.db.get_value("Warehouse", name, "warehouse_name") or name).lower()] = name
	products = frappe.get_all(
		"Consignor Product",
		filters={"item": ["is", "set"]},
		fields=["name", "item", "qty_on_hand", "has_variants"],
		limit_page_length=0,
	)
	in_warehouses = {}
	for row in frappe.get_all(
		"Bin", filters={"warehouse": ["in", warehouses]}, fields=["item_code", "actual_qty"], limit_page_length=0
	):
		in_warehouses[row.item_code] = in_warehouses.get(row.item_code, 0) + flt(row.actual_qty)
	owners = {}
	for row in products:
		owners[row.item] = owners.get(row.item, 0) + 1

	changes, received, higher, check = {}, 0, [], []
	for row in products:
		difference = flt(row.qty_on_hand) - in_warehouses.get(row.item, 0)
		if row.has_variants or not difference:
			continue
		if difference < 0:
			higher.append({"product": row.name, "difference": difference})
			continue
		item = frappe.db.get_value("Item", row.item, ["disabled", "is_stock_item"], as_dict=True)
		if owners[row.item] > 1:
			reason = _("Two products use the same Item.")
		elif not item or item.disabled:
			reason = _("The Item is disabled.")
		elif not item.is_stock_item:
			reason = _("The Item doesn't keep stock.")
		else:
			product = frappe.get_doc("Consignor Product", row.name)
			held, reason = _split_by_store(product, difference, stores)
		if reason:
			check.append({"product": row.name, "difference": difference, "reason": reason})
			continue
		received += 1
		for store, qty in held.items():
			changes.setdefault(store or warehouse, []).append((product, qty))

	entries = []
	if not cint(preview):
		for store, lines in changes.items():
			for start in range(0, len(lines), OPENING_BATCH):
				entries += post_quantity_changes(
					lines[start : start + OPENING_BATCH], store, _("Consignment opening stock")
				)
	return {
		"stock_entries": entries,
		"received": received,
		"per_store": {store or "": sum(qty for _p, qty in lines) for store, lines in changes.items()},
		"higher_in_warehouses": higher,
		"check": check,
	}


def _split_by_store(product, quantity, stores):
	"""({warehouse: quantity}, None) from Quantity Per Outlet, or (None, why it can't be split)."""
	rows = [r for r in product.get("quantity_per_outlet") or [] if flt(r.quantity_in_stock)]
	if not rows:
		return {None: quantity}, None
	held = {}
	for row in rows:
		store = stores.get((row.outlet_id or "").strip().lower())
		if not store:
			return None, _("{0} is not one of the stores.").format(row.outlet_id)
		held[store] = held.get(store, 0) + flt(row.quantity_in_stock)
	if min(held.values()) < 0:
		return None, _("A store has a negative quantity.")
	if sum(held.values()) != quantity:
		return None, _("Quantity Per Outlet doesn't add up to the missing stock.")
	return held, None
