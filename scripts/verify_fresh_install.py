#!/usr/bin/env python3
"""Offline checks for a fresh Consignor install.

Usage: python3 scripts/verify_fresh_install.py [--retail /path/to/retail]
No Frappe site or database is required.
"""

import argparse
import ast
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
APP = ROOT / "retail_consignor_management"
MODULE = "Retail Consignor Management"

# DocTypes provided by Frappe and ERPNext that this app links to.
CORE_DOCTYPES = {
	"Account", "Address", "Bank Account", "Brand", "Company", "Country", "DocType", "Email Account", "Item",
	"Item Price", "Journal Entry", "Role", "Stock Entry", "Store Inventory Count", "UOM", "User", "Warehouse", "Workflow State",
	"Cost Center", "Supplier", "Customer", "Mode of Payment", "Branch", "Employee",
}
STANDARD_ROLES = {"System Manager", "Administrator", "All", "Guest", "Desk User"}
ALLOWED_FIXTURES = {"Custom Field", "Property Setter", "Notification", "Role", "Workspace Link", "Email Template"}
LAYOUT = {"Section Break", "Column Break", "Tab Break", "HTML", "Button", "Fold", "Heading"}


def load_hooks(path):
	"""Read literal hook assignments without importing Frappe."""
	tree = ast.parse(path.read_text(encoding="utf-8"))
	hooks = {}
	for node in tree.body:
		if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
			try:
				hooks[node.targets[0].id] = ast.literal_eval(node.value)
			except (ValueError, TypeError):
				pass
	return hooks


def files(pattern):
	for p in ROOT.rglob(pattern):
		if ".git" not in p.parts and "__pycache__" not in p.parts and p.is_file():
			yield p


def seeded_records():
	"""Records this app creates on install, keyed by DocType name."""
	records = {}
	status_tree = ast.parse((APP / "statuses.py").read_text(encoding="utf-8"))
	for node in status_tree.body:
		if isinstance(node, ast.Assign) and any(
			isinstance(target, ast.Name) and target.id == "DEFAULT_STATUSES" for target in node.targets
		):
			records["Consignor Status"] = set(ast.literal_eval(node.value))
	return records


def resolve(dotted):
	"""Return True if a dotted consignor.* path refers to an existing attribute."""
	parts = dotted.split(".")
	for i in range(len(parts) - 1, 0, -1):
		base = ROOT.joinpath(*parts[:i])
		for candidate in (base.with_suffix(".py"), base / "__init__.py"):
			if candidate.is_file():
				tree = ast.parse(candidate.read_text(encoding="utf-8"))
				names = set()
				for node in ast.walk(tree):
					if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
						names.add(node.name)
					elif isinstance(node, (ast.Import, ast.ImportFrom)):
						for alias in node.names:
							names.add(alias.asname or alias.name.split(".")[0])
					elif isinstance(node, ast.Assign):
						for t in node.targets:
							if isinstance(t, ast.Name):
								names.add(t.id)
				return i == len(parts) - 1 and parts[i] in names
	return False


def main():
	parser = argparse.ArgumentParser()
	parser.add_argument("--retail", type=Path)
	args = parser.parse_args()
	errors = []

	def check(cond, msg):
		if not cond:
			errors.append(msg)

	docs = {}
	others = []
	json_count = 0
	for p in files("*.json"):
		json_count += 1
		try:
			d = json.loads(p.read_text(encoding="utf-8"))
		except Exception as e:
			errors.append(f"{p.relative_to(ROOT)}: invalid JSON: {e}")
			continue
		if isinstance(d, dict) and d.get("doctype") == "DocType":
			check(d["name"] not in docs, f"duplicate DocType {d['name']}")
			docs[d["name"]] = d
		elif isinstance(d, dict):
			others.append((p, d))

	hooks = load_hooks(APP / "hooks.py")
	check(hooks.get("required_apps") == ["frappe", "erpnext", "retail_store"], "required_apps must be frappe, erpnext and retail_store")

	registered = {}
	for spec in hooks.get("fixtures", []):
		dt = spec["dt"] if isinstance(spec, dict) else spec
		names = set()
		if isinstance(spec, dict):
			for flt in spec.get("filters", []):
				if len(flt) == 3 and flt[0] == "name" and flt[1] == "in":
					names.update(flt[2])
				elif len(flt) == 3 and flt[0] == "name" and flt[1] == "=":
					names.add(flt[2])
		registered[dt] = names

	fixtures = []
	seen = set()
	for p in sorted((APP / "fixtures").glob("*.json")):
		records = json.loads(p.read_text(encoding="utf-8"))
		check(isinstance(records, list), f"{p.name}: fixture must be a list")
		for r in records:
			dt, name = r.get("doctype"), r.get("name")
			check(dt in ALLOWED_FIXTURES, f"{p.name}: fixture type {dt} is not configuration")
			check(dt in registered and name in registered.get(dt, set()), f"{p.name}: {dt} {name} is not registered in hooks.py")
			check((dt, name) not in seen, f"duplicate fixture {dt} {name}")
			seen.add((dt, name))
			fixtures.append(r)
	for dt, names in registered.items():
		for name in names:
			check((dt, name) in seen, f"hooks.py registers missing fixture {dt} {name}")

	custom = {}
	for r in fixtures:
		if r["doctype"] == "Custom Field":
			custom.setdefault(r["dt"], {})[r["fieldname"]] = r
			check(r.get("module") == MODULE, f"custom field {r['name']} module is not {MODULE}")
			check(r["dt"] in docs or r["dt"] in CORE_DOCTYPES, f"custom field {r['name']} targets unknown DocType {r['dt']}")
			if r.get("fieldtype") == "Link":
				check(r.get("options") in docs or r.get("options") in CORE_DOCTYPES,
				      f"custom field {r['name']} links to unknown DocType {r.get('options')}")

	def field_names(dt):
		names = {"name", "owner", "creation", "modified", "modified_by", "docstatus", "idx", "parent"}
		names.update(f["fieldname"] for f in docs.get(dt, {}).get("fields", []))
		names.update(custom.get(dt, {}))
		return names

	# Roles created before DocType sync.
	install_tree = ast.parse((APP / "install.py").read_text(encoding="utf-8"))
	roles = set(STANDARD_ROLES)
	for node in install_tree.body:
		if isinstance(node, ast.Assign) and any(isinstance(t, ast.Name) and t.id == "ROLES" for t in node.targets):
			roles.update(ast.literal_eval(node.value))

	# Link defaults must point at records that exist after a fresh install.
	known_records = seeded_records()
	for _path, record in others:
		doctype, name = record.get("doctype"), record.get("name")
		if doctype and name:
			known_records.setdefault(doctype, set()).add(name)
	for record in fixtures:
		doctype, name = record.get("doctype"), record.get("name")
		if doctype and name:
			known_records.setdefault(doctype, set()).add(name)

	for name, d in docs.items():
		check(d.get("module") == MODULE, f"{name}: module is {d.get('module')}")
		fs = [f["fieldname"] for f in d.get("fields", [])]
		check(len(fs) == len(set(fs)), f"{name}: duplicate fields")
		if "field_order" in d:
			check(set(d["field_order"]) == set(fs), f"{name}: field_order does not match fields")
		for f in d.get("fields", []):
			ft = f.get("fieldtype")
			if ft in ("Link", "Table", "Table MultiSelect"):
				target = f.get("options")
				check(target in docs or target in CORE_DOCTYPES, f"{name}.{f['fieldname']}: unknown link target {target}")
				if ft in ("Table", "Table MultiSelect") and target in docs:
					check(docs[target].get("istable"), f"{name}.{f['fieldname']}: {target} is not a child table")
				if ft == "Link" and f.get("default") and target in docs:
					check(
						f["default"] in known_records.get(target, set()),
						f"{name}.{f['fieldname']}: default links to missing {target} record {f['default']}",
					)
			if ft == "Select" and f.get("default") not in (None, ""):
				check(str(f["default"]) in (f.get("options") or "").split("\n"),
				      f"{name}.{f['fieldname']}: invalid Select default")
			if f.get("fetch_from") and not f["fetch_from"].startswith("doc."):
				link, _, remote = f["fetch_from"].partition(".")
				lf = next((x for x in d["fields"] if x["fieldname"] == link), None)
				if lf and lf.get("options") in docs:
					check(remote in field_names(lf["options"]), f"{name}.{f['fieldname']}: invalid fetch_from {f['fetch_from']}")
		for p in d.get("permissions", []):
			check(p.get("role") in roles, f"{name}: role {p.get('role')} is not created before install")
		for sf in (d.get("search_fields") or "").split(","):
			if sf.strip():
				check(sf.strip() in field_names(name), f"{name}: unknown search field {sf.strip()}")
		folder = APP / "retail_consignor_management" / "doctype" / name.lower().replace(" ", "_").replace("-", "_")
		check((folder / (folder.name + ".py")).is_file(), f"{name}: missing controller")

	for r in fixtures:
		if r["doctype"] == "Property Setter":
			check(r.get("module") == MODULE, f"property setter {r['name']} module is not {MODULE}")
			dt = r["doc_type"]
			check(dt in docs or dt in CORE_DOCTYPES, f"property setter {r['name']}: unknown DocType {dt}")
			if dt in docs and r.get("field_name"):
				check(r["field_name"] in field_names(dt), f"property setter {r['name']}: unknown field")
		elif r["doctype"] == "Notification":
			dt = r.get("document_type")
			check(dt in docs or dt in CORE_DOCTYPES, f"notification {r['name']}: unknown DocType {dt}")
			check(not r.get("sender") and not r.get("sender_email"), f"notification {r['name']}: hardcoded sender")
			for rec in r.get("recipients", []):
				if rec.get("receiver_by_role"):
					check(rec["receiver_by_role"] in roles, f"notification {r['name']}: missing role")
				if rec.get("receiver_by_document_field"):
					check(rec["receiver_by_document_field"] in field_names(dt), f"notification {r['name']}: missing recipient field")
				check(not rec.get("receiver_by_email") and not rec.get("cc"), f"notification {r['name']}: hardcoded recipient")

	for p, d in others:
		if d.get("doctype") == "Workspace":
			for link in d.get("links", []) + d.get("shortcuts", []):
				if link.get("type") != "Card Break" and (link.get("link_type") == "DocType" or link.get("type") == "DocType"):
					check(link.get("link_to") in docs or link.get("link_to") in CORE_DOCTYPES,
					      f"{p.name}: workspace links to {link.get('link_to')}")
		if d.get("doctype") == "Report":
			check(d.get("ref_doctype") in docs or d.get("ref_doctype") in CORE_DOCTYPES,
			      f"report {d.get('name')}: unknown DocType {d.get('ref_doctype')}")
			for role in d.get("roles", []):
				check(role.get("role") in roles, f"report {d.get('name')}: missing role {role.get('role')}")

	def walk_strings(value):
		if isinstance(value, str):
			yield value
		elif isinstance(value, dict):
			for v in value.values():
				yield from walk_strings(v)
		elif isinstance(value, (list, tuple)):
			for v in value:
				yield from walk_strings(v)

	for key in ("before_install", "before_migrate", "after_install", "after_sync", "after_migrate",
	            "doc_events", "permission_query_conditions", "has_permission", "update_website_context",
	            "scheduler_events", "get_website_user_home_page"):
		for value in walk_strings(hooks.get(key)):
			check(resolve(value), f"hooks.py {key}: cannot resolve {value}")

	for dt, path in (hooks.get("doctype_js") or {}).items():
		for script in [path] if isinstance(path, str) else path:
			check((APP / script).is_file(), f"doctype_js {dt}: missing {script}")
	for key in ("web_include_css", "web_include_js", "app_include_css", "app_include_js"):
		for value in walk_strings(hooks.get(key)):
			if value.startswith("/assets/retail_consignor_management/"):
				check((APP / "public" / value[len("/assets/retail_consignor_management/"):].split("?")[0]).is_file(), f"{key}: missing {value}")

	def routes(app):
		out = set()
		www = app / "www"
		if www.exists():
			for p in www.rglob("*.html"):
				rel = p.relative_to(www).with_suffix("").as_posix()
				out.add(rel.replace("_", "-"))
		return out

	own_routes = routes(APP)
	for rule in hooks.get("website_route_rules", []):
		target = rule["to_route"]
		check((APP / "www" / (target + ".html")).is_file(), f"route {rule['from_route']}: missing {target}")
		check(not rule["from_route"].strip("/").startswith(("staff", "clock", "manage-shifts")),
		      f"Consignor must not own staff route {rule['from_route']}")

	for p in APP.rglob("*.html"):
		for inc in re.findall(r'{%s*includes+"([^"]+)"', p.read_text(encoding="utf-8")):
			check((APP / "templates" / inc).is_file(), f"{p.relative_to(ROOT)}: missing template {inc}")

	forbidden = re.compile(r"2AL|KORA PROJECTS|/workspace/|/home/nardo")
	email = re.compile(r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+.[A-Za-z]{2,}")
	for p in APP.rglob("*"):
		if not p.is_file() or "__pycache__" in p.parts:
			continue
		try:
			text = p.read_text(encoding="utf-8")
		except UnicodeDecodeError:
			continue
		rel = p.relative_to(ROOT)
		for i, line in enumerate(text.splitlines(), 1):
			if forbidden.search(line):
				errors.append(f"{rel}:{i}: site-specific value: {line.strip()[:120]}")
			for addr in email.findall(line):
				# The app publisher's public contact is package metadata.
				if (
					line.strip().startswith("app_email")
					or addr.endswith("@example.com")
					or addr == "shop@craftedgoods.ca"
				):
					continue
				if re.search(r"\.[A-Za-z]{2,}$", addr):
					errors.append(f"{rel}:{i}: email address {addr}")
		if p.suffix == ".py":
			tree = ast.parse(text, filename=str(p))
			for node in ast.walk(tree):
				if isinstance(node, ast.ImportFrom) and node.module:
					check(node.module.split(".")[0] not in ("retail", "retail_employee"),
					      f"{rel}:{node.lineno}: imports optional app {node.module}")
				elif isinstance(node, ast.Import):
					for alias in node.names:
						check(alias.name.split(".")[0] not in ("retail", "retail_employee"),
						      f"{rel}:{node.lineno}: imports optional app {alias.name}")

	if args.retail:
		retail = args.retail.resolve()
		rhooks = load_hooks(retail / "retail_store" / "hooks.py")
		retail_docs = set()
		for p in (retail / "retail_store").rglob("*.json"):
			try:
				d = json.loads(p.read_text(encoding="utf-8"))
			except Exception:
				continue
			if isinstance(d, dict) and d.get("doctype") == "DocType":
				retail_docs.add(d["name"])
		for name in sorted(set(docs) & retail_docs):
			errors.append(f"DocType {name} is defined by both Consignor and retail")
		for route in sorted(own_routes & routes(retail / "retail_store")):
			errors.append(f"website route /{route} exists in both apps")
		r_rules = {r["from_route"] for r in rhooks.get("website_route_rules", [])}
		for rule in hooks.get("website_route_rules", []):
			check(rule["from_route"] not in r_rules, f"route rule {rule['from_route']} conflicts with retail")
		for role in set(hooks.get("role_home_page", {})) & set(rhooks.get("role_home_page", {})):
			errors.append(f"role_home_page for {role} conflicts with retail")
		for p in (retail / "retail_store" / "fixtures").glob("*.json"):
			for r in json.loads(p.read_text(encoding="utf-8")):
				if (r.get("doctype"), r.get("name")) in seen:
					errors.append(f"fixture {r.get('doctype')} {r.get('name')} also exists in retail")
		for dt in set(hooks.get("doctype_js", {})) & set(rhooks.get("doctype_js", {})):
			errors.append(f"doctype_js for {dt} exists in both apps")
		for dt in set(hooks.get("doc_events", {})) & set(rhooks.get("doc_events", {})):
			shared = set(hooks["doc_events"][dt]) & set(rhooks["doc_events"][dt])
			if shared:
				errors.append(f"doc_events for {dt} overlap with retail: {sorted(shared)}")

	if errors:
		print("\n".join("ERROR: " + e for e in errors))
		print(f"{len(errors)} error(s)")
		return 1
	print(f"OK: {json_count} JSON files, {len(docs)} DocTypes, {len(fixtures)} fixtures"
	      + (", no conflicts with retail" if args.retail else ""))
	return 0


if __name__ == "__main__":
	sys.exit(main())
