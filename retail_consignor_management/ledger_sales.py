"""Sale lines of the consignor ledger, the source of the monthly Consignor reports.

Every sale and sale return is posted to the Consignor Ledger Entry with the share and the
rate of that moment. The monthly report lists those entries, so its lines and totals always
agree with the ledger and the consignor's balance, even after the consignor's rate changes.

Where each kind of sale keeps its ledger entries:
- a sale or return made in ERPNext (POS Invoice or Sales Invoice): one entry per invoice line,
  referenced to the invoice; the remark names the line ("Sale of <item> x <qty>");
- a past sale imported from External POS: one entry referenced to its Consignor Product Sale.
"""

import re

import frappe
from frappe.utils import flt

SALE_TYPES = ("Sale", "Sale Return")
INVOICES = ("POS Invoice", "Sales Invoice")
IMPORTED_SALE = "Consignor Product Sale"
CANCELLED = "Cancelled: "
REMARK = re.compile(r"^(Sale return of|Sale of) (.+) x (-?[0-9.]+)\s*$")

LEDGER_FIELDS = [
	"name", "consignor", "posting_date", "posting_time", "creation", "entry_type", "qty", "amount",
	"consignor_rate", "outlet", "reference_doctype", "reference_name", "invoice_number", "original_invoice",
	"remarks",
]


def split_remark(remarks):
	"""(cancelled, item or SKU, quantity) of a sale remark, or (cancelled, None, None)."""
	text = remarks or ""
	cancelled = text.startswith(CANCELLED)
	if cancelled:
		text = text[len(CANCELLED):]
	# A note, such as a Consignor discount note, may follow the invoice-line reference.
	text = text.split(" | ", 1)[0]
	match = REMARK.match(text.strip())
	if not match:
		return cancelled, None, None
	try:
		qty = float(match.group(3))
	except ValueError:
		qty = None
	return cancelled, match.group(2), qty


def reference_kind(doctype):
	"""The invoice doctype a ledger reference points to, also when it points to an invoice line."""
	if doctype in INVOICES:
		return doctype
	for invoice in INVOICES:
		if doctype == invoice + " Item":
			return invoice
	return None


def get_ledger_entries(start=None, end=None, consignor=None, references=None):
	"""Sale and Sale Return ledger entries, by posting date or by the records they refer to."""
	filters = {"entry_type": ["in", list(SALE_TYPES)]}
	if start and end:
		filters["posting_date"] = ["between", [start, end]]
	if consignor:
		filters["consignor"] = consignor
	if references is not None:
		if not references:
			return []
		filters["reference_name"] = ["in", list(references)]
	fields = list(LEDGER_FIELDS)
	if frappe.db.has_column("Consignor Ledger Entry", "discount_source"):
		fields += ["list_price", "discount_amount", "discount_source"]
	return frappe.get_all(
		"Consignor Ledger Entry",
		filters=filters,
		fields=fields,
		order_by="posting_date asc, posting_time asc, creation asc",
		limit_page_length=0,
	)


def _products_by_item(item_codes):
	if not item_codes:
		return {}
	products = {}
	for product in frappe.get_all(
		"Consignor Product",
		filters={"item": ["in", list(item_codes)]},
		fields=["name", "item", "product_sku", "product_name", "email_id"],
		order_by="approval_status asc",
		limit_page_length=0,
	):
		products.setdefault(product.item, product)
	return products


def _products_by_name(names):
	names = [n for n in names if n]
	if not names:
		return {}
	return {
		p.name: p
		for p in frappe.get_all(
			"Consignor Product",
			filters={"name": ["in", names]},
			fields=["name", "item", "product_sku", "product_name", "email_id", "variant_of"],
			limit_page_length=0,
		)
	}


class _InvoiceLines:
	"""Invoice lines, loaded once per invoice, handed out one ledger entry at a time."""

	def __init__(self):
		self.lines = {}  # (invoice doctype, invoice) -> [lines]
		self.headers = {}  # (invoice doctype, invoice) -> header
		self.by_child = {}  # (invoice doctype, child name) -> line

	def load(self, wanted):
		for doctype in INVOICES:
			names = sorted({name for dt, name in wanted if dt == doctype and (dt, name) not in self.lines})
			if not names:
				continue
			for name in names:
				self.lines[(doctype, name)] = []
			for header in frappe.get_all(
				doctype,
				filters={"name": ["in", names]},
				fields=["name", "docstatus", "posting_date"],
				limit_page_length=0,
			):
				self.headers[(doctype, header.name)] = header
			for line in frappe.get_all(
				doctype + " Item",
				filters={"parent": ["in", names], "parenttype": doctype},
				fields=["name", "parent", "idx", "item_code", "qty", "rate", "net_rate", "amount", "net_amount", "warehouse"],
				order_by="parent asc, idx asc",
				limit_page_length=0,
			):
				line.doctype = doctype
				line.used = False
				self.lines[(doctype, line.parent)].append(line)
				self.by_child[(doctype, line.name)] = line

	def take(self, doctype, invoice, child, item_code, qty):
		"""The invoice line of a ledger entry, or None."""
		if child:
			line = self.by_child.get((doctype, child))
			if line:
				line.used = True
				return line
		all_lines = self.lines.get((doctype, invoice), [])
		candidates = [l for l in all_lines if not l.used]
		if item_code and not any(l.item_code == item_code for l in candidates):
			# A cancellation posts the same line again, after the sale already took it.
			candidates = [l for l in all_lines if l.item_code == item_code]
		if item_code:
			same_item = [l for l in candidates if l.item_code == item_code]
			if qty is not None:
				exact = [l for l in same_item if abs(flt(l.qty) - abs(flt(qty))) < 0.0001]
				same_item = exact or same_item
			candidates = same_item
		if not candidates:
			return None
		candidates[0].used = True
		return candidates[0]


def _imported_sales(names):
	names = [n for n in names if n]
	if not names:
		return {}
	return {
		s.name: s
		for s in frappe.get_all(
			IMPORTED_SALE,
			filters={"name": ["in", names]},
			fields=[
				"name", "sale_date", "consignor_external_id", "external_product_id", "sku", "product_name",
				"quantity", "unit_price", "outlet_external_id", "outlet_name", "sale_receipt_number",
			],
			limit_page_length=0,
		)
	}


def _line(**values):
	row = frappe._dict(
		sku=None, product_name=None, product=None, quantity=0, unit_price=0, retail_amount=0,
		consignor_share=0, consignor_rate=0, invoice=None, invoice_number=None, sale_doctype=None,
		sale_record=None, outlet=None, outlet_name=None, ledger_entry=None, missing_source=False,
		missing_ledger=False,
	)
	row.update(values)
	row.store_share = flt(flt(row.retail_amount) - flt(row.consignor_share), 2)
	return row


def build_ledger_lines(entries):
	"""One report line per ledger entry, with the product and price of the record it refers to.

	Returns (lines, entries without a matching sale record)."""
	invoice_refs = set()
	imported_refs = set()
	for entry in entries:
		kind = reference_kind(entry.reference_doctype)
		if kind and entry.reference_name:
			if entry.reference_doctype == kind:
				invoice_refs.add((kind, entry.reference_name))
		elif entry.reference_doctype == IMPORTED_SALE and entry.reference_name:
			imported_refs.add(entry.reference_name)

	invoices = _InvoiceLines()
	# References to an invoice line: find the invoice of each line first.
	child_parent = {}
	for doctype in INVOICES:
		children = sorted({
			e.reference_name for e in entries
			if e.reference_doctype == doctype + " Item" and e.reference_name
		})
		if children:
			for line in frappe.get_all(
				doctype + " Item",
				filters={"name": ["in", children]},
				fields=["name", "parent"],
				limit_page_length=0,
			):
				child_parent[(doctype, line.name)] = line.parent
				invoice_refs.add((doctype, line.parent))
	invoices.load(invoice_refs)
	imported = _imported_sales(imported_refs)
	products_by_item = _products_by_item({
		l.item_code for lines in invoices.lines.values() for l in lines if l.item_code
	})
	products_by_name = _products_by_name(
		[s.external_product_id for s in imported.values()] + [s.sku for s in imported.values()]
	)

	lines, unmatched = [], []
	for entry in entries:
		cancelled, item_code, remark_qty = split_remark(entry.remarks)
		quantity = -flt(entry.qty)  # the ledger counts sold pieces as stock leaving, so a sale is negative
		share = flt(entry.amount, 2)
		rate = flt(entry.consignor_rate)
		kind = reference_kind(entry.reference_doctype)
		common = dict(
			consignor=entry.consignor, sale_date=entry.posting_date, consignor_share=share,
			consignor_rate=rate, quantity=quantity, ledger_entry=entry.name, outlet=entry.outlet,
			cancelled=cancelled,
		)
		if kind and entry.reference_name:
			child = entry.reference_name if entry.reference_doctype != kind else None
			invoice = child_parent.get((kind, child)) if child else entry.reference_name
			line = invoices.take(kind, invoice, child, item_code, remark_qty) if invoice else None
			if line:
				product = products_by_item.get(line.item_code)
				unit_price = flt(line.net_rate) if line.net_rate is not None else flt(line.rate)
				lines.append(_line(
					**common,
					sku=(product.product_sku or product.name) if product else line.item_code,
					product_name=product.product_name if product else line.item_code,
					product=product.name if product else None,
					unit_price=unit_price,
					retail_amount=flt(quantity * unit_price, 2),
					invoice=invoice,
					invoice_number=entry.invoice_number or invoice,
					sale_doctype=kind,
					sale_record=invoice,
					docstatus=(invoices.headers.get((kind, invoice)) or {}).get("docstatus"),
				))
				continue
			unmatched.append(entry)
		elif entry.reference_doctype == IMPORTED_SALE and entry.reference_name in imported:
			sale = imported[entry.reference_name]
			product = products_by_name.get(sale.external_product_id) or products_by_name.get(sale.sku)
			unit_price = flt(sale.unit_price)
			lines.append(_line(
				**{**common, "outlet": sale.outlet_external_id or entry.outlet},
				sku=sale.sku,
				product_name=sale.product_name,
				product=product.name if product else (sale.external_product_id or sale.sku),
				unit_price=unit_price,
				retail_amount=flt(quantity * unit_price, 2),
				invoice=sale.name,
				invoice_number=entry.invoice_number or sale.sale_receipt_number or sale.name,
				sale_doctype=IMPORTED_SALE,
				sale_record=sale.name,
				outlet_name=sale.outlet_name,
			))
			continue
		else:
			unmatched.append(entry)

		# No sale record found: keep the ledger entry, with what its remark tells.
		sku = item_code
		lines.append(_line(
			**common,
			sku=sku,
			product_name=sku,
			retail_amount=0,
			invoice=entry.reference_name,
			invoice_number=entry.invoice_number or entry.reference_name,
			sale_doctype=entry.reference_doctype,
			sale_record=entry.reference_name,
			missing_source=True,
		))
	return lines, unmatched


def _sales_without_ledger(start, end, consignor, entries_by_reference):
	"""Sale records of the period that have no ledger entry at all."""
	missing = []
	# Imported External POS sales
	filters = {"sale_date": ["between", [start, end]]}
	if consignor:
		filters["consignor_external_id"] = consignor
	imported = frappe.get_all(
		IMPORTED_SALE,
		filters=filters,
		fields=[
			"name", "sale_date", "consignor_external_id", "external_product_id", "sku", "product_name",
			"quantity", "unit_price", "outlet_external_id", "outlet_name", "sale_receipt_number", "docstatus",
		],
		limit_page_length=0,
	)
	imported = [s for s in imported if s.get("docstatus") != 2]
	posted = _references_with_ledger([s.name for s in imported], [IMPORTED_SALE])
	for sale in imported:
		if sale.name in posted or not sale.consignor_external_id:
			continue
		missing.append(_line(
			consignor=sale.consignor_external_id, sale_date=sale.sale_date, sku=sale.sku,
			product_name=sale.product_name, product=sale.external_product_id or sale.sku,
			quantity=flt(sale.quantity), unit_price=flt(sale.unit_price),
			retail_amount=flt(flt(sale.quantity) * flt(sale.unit_price), 2),
			invoice=sale.name, invoice_number=sale.sale_receipt_number or sale.name,
			sale_doctype=IMPORTED_SALE, sale_record=sale.name, outlet=sale.outlet_external_id,
			outlet_name=sale.outlet_name, missing_ledger=True,
		))

	# Sales made in ERPNext
	for doctype in INVOICES:
		inv_filters = {"docstatus": 1, "posting_date": ["between", [start, end]]}
		fields = ["name", "posting_date", "docstatus", "set_warehouse"]
		headers = frappe.get_all(doctype, filters=inv_filters, fields=fields, limit_page_length=0)
		if doctype == "Sales Invoice" and headers:
			skip = ["is_consolidated"]
			if frappe.db.has_column("Sales Invoice", "is_backfilled_sale"):
				skip.append("is_backfilled_sale")
			flags = {
				h.name: h
				for h in frappe.get_all(
					doctype, filters={"name": ["in", [h.name for h in headers]]}, fields=["name", *skip],
					limit_page_length=0,
				)
			}
			headers = [h for h in headers if not any(flags.get(h.name, {}).get(f) for f in skip)]
		if not headers:
			continue
		by_name = {h.name: h for h in headers}
		items = frappe.get_all(
			doctype + " Item",
			filters={"parent": ["in", list(by_name)], "parenttype": doctype},
			fields=["name", "parent", "idx", "item_code", "qty", "rate", "net_rate", "warehouse"],
			order_by="parent asc, idx asc",
			limit_page_length=0,
		)
		products = _products_by_item({i.item_code for i in items if i.item_code})
		posted = _ledger_for_invoices(doctype, list(by_name))
		for item in items:
			product = products.get(item.item_code)
			if not product or not product.email_id:
				continue
			if consignor and product.email_id != consignor:
				continue
			if _invoice_line_posted(posted.get(by_name[item.parent].name, []), item):
				continue
			header = by_name[item.parent]
			unit_price = flt(item.net_rate) if item.net_rate is not None else flt(item.rate)
			missing.append(_line(
				consignor=product.email_id, sale_date=header.posting_date,
				sku=product.product_sku or product.name, product_name=product.product_name, product=product.name,
				quantity=flt(item.qty), unit_price=unit_price, retail_amount=flt(flt(item.qty) * unit_price, 2),
				invoice=header.name, invoice_number=header.name, sale_doctype=doctype, sale_record=header.name,
				outlet=item.warehouse or header.get("set_warehouse"), missing_ledger=True,
			))
	return missing


def _references_with_ledger(names, doctypes):
	if not names:
		return set()
	return set(frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"entry_type": ["in", list(SALE_TYPES)],
			"reference_doctype": ["in", doctypes],
			"reference_name": ["in", names],
		},
		pluck="reference_name",
		limit_page_length=0,
	))


def _ledger_for_invoices(doctype, names):
	"""Ledger entries of these invoices, by invoice, whenever they were posted."""
	if not names:
		return {}
	children = {
		c.name: c.parent
		for c in frappe.get_all(
			doctype + " Item", filters={"parent": ["in", names], "parenttype": doctype},
			fields=["name", "parent"], limit_page_length=0,
		)
	}
	found = {}
	for entry in frappe.get_all(
		"Consignor Ledger Entry",
		filters={
			"entry_type": ["in", list(SALE_TYPES)],
			"reference_doctype": ["in", [doctype, doctype + " Item"]],
			"reference_name": ["in", names + list(children)],
		},
		fields=["reference_doctype", "reference_name", "remarks"],
		limit_page_length=0,
	):
		invoice = children.get(entry.reference_name) if entry.reference_doctype != doctype else entry.reference_name
		found.setdefault(invoice, []).append(entry)
	return found


def _invoice_line_posted(entries, item):
	"""Whether a ledger entry of the invoice belongs to this line."""
	for entry in entries:
		if entry.reference_doctype.endswith(" Item"):
			if entry.reference_name == item.name:
				return True
			continue
		_cancelled, code, _qty = split_remark(entry.remarks)
		if code is None or code == item.item_code:
			return True
	return False



def add_discount_details(lines, entries):
	"""Show the list price, the discount and who gave it on each line, and the Consignor discount note."""
	from retail_consignor_management.sale_discount import imported_sale_discount

	by_name = {e.name: e for e in entries}
	imported_names = [l.sale_record for l in lines if l.sale_doctype == IMPORTED_SALE and l.sale_record]
	imported = {}
	if imported_names:
		imported = {
			s.name: s
			for s in frappe.get_all(
				IMPORTED_SALE,
				filters={"name": ["in", imported_names]},
				fields=["name", "quantity", "unit_price", "store_discount"],
				limit_page_length=0,
			)
		}
	invoice_lines = {}
	for doctype in INVOICES:
		names = sorted({l.sale_record for l in lines if l.sale_doctype == doctype and l.sale_record})
		if not names:
			continue
		for item in frappe.get_all(
			doctype + " Item",
			filters={"parent": ["in", names], "parenttype": doctype},
			fields=["parent", "item_code", "qty", "price_list_rate", "net_rate", "rate"],
			limit_page_length=0,
		):
			invoice_lines.setdefault((doctype, item.parent), []).append(item)

	for line in lines:
		entry = by_name.get(line.ledger_entry)
		remarks = (entry.remarks if entry else "") or ""
		parts = remarks.split(" | ", 1)
		line.discount_note = parts[1] if len(parts) == 2 else ""
		if entry and entry.get("discount_source") is not None and (entry.get("discount_source") or flt(entry.get("list_price"))):
			line.list_price = flt(entry.get("list_price"), 2)
			line.discount_amount = flt(entry.get("discount_amount"), 2)
			line.discount_source = entry.get("discount_source") or ""
			continue
		# Older entries: work the discount out from the sale record.
		line.list_price, line.discount_amount, line.discount_source = flt(line.unit_price, 2), 0, ""
		if line.sale_doctype == IMPORTED_SALE and line.sale_record in imported:
			sale = imported[line.sale_record]
			info = imported_sale_discount(sale)
			if flt(info.discount):
				line.list_price = flt(info.list_price, 2)
				line.discount_amount = flt(abs(flt(info.discount)) * (-1 if flt(line.quantity) < 0 else 1), 2)
				line.discount_source = info.discount_source
		elif line.sale_doctype in INVOICES:
			_cancelled, code, _qty = split_remark(remarks)
			candidates = invoice_lines.get((line.sale_doctype, line.sale_record), [])
			match = [i for i in candidates if i.item_code == code] or candidates
			if match and flt(match[0].price_list_rate) > flt(line.unit_price) + 0.005:
				from retail_consignor_management.sale_discount import UNKNOWN

				line.list_price = flt(match[0].price_list_rate, 2)
				line.discount_amount = flt((flt(match[0].price_list_rate) - flt(line.unit_price)) * flt(line.quantity), 2)
				line.discount_source = UNKNOWN

def get_ledger_sales(start, end, consignor=None, include_unposted=True):
	"""The period's sale lines from the ledger: {consignor: [lines]}, and the problems found."""
	entries = get_ledger_entries(start, end, consignor)
	lines, unmatched = build_ledger_lines(entries)
	missing = _sales_without_ledger(start, end, consignor, None) if include_unposted else []
	add_discount_details(lines, entries)
	sales = {}
	for line in sorted(lines + missing, key=lambda r: (str(r.sale_date), str(r.sku or ""))):
		if line.consignor:
			sales.setdefault(line.consignor, []).append(line)
	return sales, {"missing_source": unmatched, "missing_ledger": missing}


def log_problems(month, problems):
	"""Record sales that the ledger and the sale records disagree on. Returns a short summary."""
	notes = []
	if problems["missing_source"]:
		notes.append(
			"Ledger entries with no matching sale line:\n"
			+ "\n".join(
				f"{e.name}: {e.consignor}, {e.posting_date}, {e.reference_doctype} {e.reference_name}, {e.remarks}"
				for e in problems["missing_source"]
			)
		)
	if problems["missing_ledger"]:
		notes.append(
			"Sales with no ledger entry (listed with a consignor share of 0):\n"
			+ "\n".join(
				f"{r.sale_doctype} {r.sale_record}: {r.consignor}, {r.sale_date}, {r.sku} x {r.quantity}"
				for r in problems["missing_ledger"]
			)
		)
	if notes:
		logger = getattr(frappe, "logger", None)
		if logger:
			logger("retail_consignor_management").warning(
				f"Monthly Consignor reports {month}: " + "\n\n".join(notes)
			)
	return notes
