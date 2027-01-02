"""Drop-offs, sales and payouts on a real site, including ERPNext stock and accounts.

bench --site <site> run-tests --module retail_consignor_management.tests.test_consignment_site

Everything is created in its own company and rolled back. Each test has its own consignor, who gets
60% of a product that sells for $20: $12 a piece.
"""

import frappe
from frappe.model.workflow import apply_workflow
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, now, today

COMPANY = "Consignment Test Co"
MANAGER, ASSOCIATE = "consignment-manager@example.com", "consignment-associate@example.com"


class ConsignmentTestCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.set_user("Administrator")
		frappe.get_doc(
			doctype="Company", company_name=COMPANY, abbr="CTC", default_currency="CAD", country="Canada"
		).insert()
		group = frappe.get_doc(
			doctype="Warehouse", warehouse_name="Consignment Test Stores", company=COMPANY, is_group=1
		).insert().name
		cls.store = frappe.get_doc(
			doctype="Warehouse", warehouse_name="Consignment Test Store", company=COMPANY, parent_warehouse=group
		).insert().name
		cls.cash = cls.find_account(account_type="Cash")
		cls.cost = frappe.db.get_value("Company", COMPANY, "default_expense_account")
		cls.bank = frappe.get_doc(
			doctype="Account", account_name="Consignment Test Bank", company=COMPANY, account_type="Bank",
			parent_account=frappe.db.get_value("Account", cls.cash, "parent_account"),
		).insert().name
		cls.tax = frappe.get_doc(
			doctype="Account", account_name="Consignment Test GST", company=COMPANY, account_type="Tax",
			parent_account=frappe.db.get_value(
				"Account", {"company": COMPANY, "account_name": "Duties and Taxes", "is_group": 1}
			),
		).insert().name
		mode = frappe.get_doc("Mode of Payment", "Cash")
		if not any(row.company == COMPANY for row in mode.accounts):
			mode.append("accounts", {"company": COMPANY, "default_account": cls.cash})
			mode.save()

		cls.settings = {
			"company": COMPANY, "enable_stock_posting": 1, "outlet_warehouse_group": group,
			"default_warehouse": cls.store, "clearing_account": None, "record_in_accounts": 1,
			"consignment_cost_account": cls.cost, "payout_bank_account": cls.bank, "payout_cash_account": cls.cash,
			"default_payout_bank_account": None, "enable_store_credit": 1, "store_credit_bonus_percent": 10,
		}
		cls.set_settings(**cls.settings)

		from retail_consignor_management.consignment_dropoff import ensure_clearing_account

		cls.clearing = ensure_clearing_account(COMPANY)[0]
		cls.customer = frappe.get_doc(
			doctype="Customer", customer_name="Consignment Test Shopper", customer_type="Individual"
		).insert().name
		for user, role in ((MANAGER, "Store Manager"), (ASSOCIATE, "Store Associate")):
			cls.make_user(user, role)

	def setUp(self):
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.set_settings(**self.settings)
		frappe.db.set_single_value("POS Settings", "invoice_type", "Sales Invoice")
		self.consignor = self.make_consignor()
		self.product = self.make_product(self.consignor)

	@staticmethod
	def set_settings(**values):
		frappe.db.set_single_value("Consignor Settings", values)

	@staticmethod
	def find_account(**filters):
		return frappe.db.get_value("Account", {"company": COMPANY, "is_group": 0, **filters})

	@staticmethod
	def make_user(email, role):
		user = frappe.get_doc(doctype="User", email=email, first_name=role, send_welcome_email=0)
		user.append("roles", {"role": role})
		user.insert(ignore_permissions=True)
		return user.name

	@classmethod
	def make_consignor(cls, **values):
		code = frappe.generate_hash(length=8)
		email = f"consignor-{code}@example.com"
		cls.make_user(email, "Consignor")
		brand = frappe.get_doc(doctype="Brand", brand=f"Maker {code}").insert().name
		letters = "".join(chr(ord("A") + int(c, 36) % 26) for c in code[:6])
		return frappe.get_doc({
			"doctype": "Store Consignor", "email_id": email, "portal_user": email, "brand_name": brand,
			"prefix": letters, "consignor_rate": 60, "payment_method": "e-transfer", "e_transfer_email": email, "first_name": "Test",
			"last_name": "Maker", "phone_number": "+1 403-555-0100", "address": "1 Test Street", "city": "Calgary",
			"province": "Alberta", "postal_code": "T2P 1J9", "brand_description": "Handmade things",
			"rent_plan": "No rent", "enabled": 1, **values,
		}).insert().name  # fmt: skip

	@staticmethod
	def make_product(consignor, approved=True, price=20, **values):
		product = frappe.get_doc({
			"doctype": "Consignor Product", "product_name": "Mug", "product_sku": frappe.generate_hash(length=8),
			"product_sell_price": price, "email_id": consignor, "product_description": "A mug",
			"brand": frappe.db.get_value("Store Consignor", consignor, "brand_name"), **values,
		}).insert()  # fmt: skip
		if approved:
			product.approval_status = "Approved"
			product.save()
		return product.name

	# What happens in the store

	def new_dropoff(self, qty, product=None, consignor=None):
		return frappe.get_doc({
			"doctype": "Consignor Dropoff", "consignor": consignor or self.consignor, "delivery_date": today(),
			"items_section": [{"product": product or self.product, "item_description": "Mug", "quantity": qty}],
		}).insert()  # fmt: skip

	def drop_off(self, qty, **values):
		doc = apply_workflow(self.new_dropoff(qty, **values), "Send")
		return apply_workflow(doc, "Receive")

	def sale(self, qty=1, product=None, doctype="Sales Invoice", rate=20, **values):
		doc = frappe.new_doc(doctype)
		doc.update({
			"company": COMPANY, "customer": self.customer, "currency": "CAD", "update_stock": 1,
			"set_warehouse": self.store, "due_date": today(), **values,
		})  # fmt: skip
		doc.append("items", {
			"item_code": self.item(product), "qty": qty, "rate": rate, "price_list_rate": 20, "warehouse": self.store,
		})  # fmt: skip
		doc.insert()
		doc.submit()
		return doc

	def payout(self, amount, method="e-Transfer", **values):
		doc = frappe.get_doc({
			"doctype": "Consignor Payout", "consignor": self.consignor, "payout_date": today(),
			"payout_amount": amount, "payment_method": method, **values,
		}).insert()  # fmt: skip
		doc.submit()
		return doc

	# What it should lead to

	def item(self, product=None):
		return frappe.db.get_value("Consignor Product", product or self.product, "item")

	def balance(self, consignor=None):
		return flt(frappe.db.get_value("Store Consignor", consignor or self.consignor, "account_balance"), 2)

	def assertStock(self, qty, erpnext=None):
		"""Pieces on the consignor's product, and in the store in ERPNext."""
		self.assertEqual(frappe.db.get_value("Consignor Product", self.product, "qty_on_hand"), qty)
		stock = frappe.db.get_value("Bin", {"item_code": self.item(), "warehouse": self.store}, "actual_qty")
		self.assertEqual(flt(stock), qty if erpnext is None else erpnext)

	def ledger(self):
		"""The consignor's ledger, oldest first: what happened, pieces and amount."""
		rows = frappe.get_all(
			"Consignor Ledger Entry", filters={"consignor": self.consignor},
			fields=["entry_type", "qty", "amount"], order_by="name asc",
		)
		return [(row.entry_type, flt(row.qty), flt(row.amount, 2)) for row in rows]

	def accounts(self, *vouchers):
		"""Debit less credit by account over the given documents, without accounts that come to zero."""
		totals = {}
		for voucher in vouchers:
			for row in frappe.get_all(
				"GL Entry", filters={"voucher_no": voucher, "is_cancelled": 0}, fields=["account", "debit", "credit"]
			):
				totals[row.account] = flt(totals.get(row.account, 0) + row.debit - row.credit, 2)
		return {account: amount for account, amount in totals.items() if amount}


class TestDropoffs(ConsignmentTestCase):
	def test_consignor_sends_and_store_manager_receives(self):
		frappe.set_user(self.consignor)
		doc = apply_workflow(self.new_dropoff(5), "Send")
		self.assertEqual(doc.status, "Sent")
		self.assertStock(0)

		frappe.set_user(MANAGER)
		doc = apply_workflow(frappe.get_doc("Consignor Dropoff", doc.name), "Receive")
		self.assertEqual((doc.docstatus, doc.status, doc.received_by), (1, "Received", MANAGER))
		self.assertStock(5)
		self.assertEqual(self.ledger(), [("Drop-off", 5, 0)])
		self.assertEqual(self.balance(), 0)  # nothing is owed until it sells

	def test_receiving_posts_stock_at_the_consignors_share(self):
		entry = frappe.get_doc("Stock Entry", self.drop_off(5).custom_stock_entry)
		self.assertEqual((entry.docstatus, entry.stock_entry_type), (1, "Material Receipt"))
		self.assertEqual((entry.items[0].t_warehouse, entry.items[0].basic_rate), (self.store, 12))
		self.assertEqual(self.accounts(entry.name)[self.clearing], -60)

	def test_consignor_and_associate_cannot_receive(self):
		doc = apply_workflow(self.new_dropoff(5), "Send")
		for user in (self.consignor, ASSOCIATE):
			with self.subTest(user=user):
				frappe.set_user(user)
				with self.assertRaises((frappe.PermissionError, frappe.ValidationError)):
					apply_workflow(frappe.get_doc("Consignor Dropoff", doc.name), "Receive")
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Consignor Dropoff", doc.name, "docstatus"), 0)
		self.assertStock(0)

	def test_on_hold_and_rejected_move_no_stock(self):
		doc = apply_workflow(self.new_dropoff(5), "Send")
		doc = apply_workflow(doc, "Put On Hold")
		self.assertStock(0)
		doc = apply_workflow(doc, "Reject")
		self.assertEqual((doc.docstatus, doc.status), (1, "Rejected"))
		self.assertStock(0)
		self.assertEqual(self.ledger(), [])
		self.assertFalse(frappe.db.exists("Stock Entry", {"custom_dropoff": doc.name}))

	def test_cancelling_takes_the_stock_back(self):
		doc = self.drop_off(5)
		entry = doc.custom_stock_entry
		apply_workflow(doc, "Cancel")
		self.assertStock(0)
		self.assertEqual(frappe.db.get_value("Stock Entry", entry, "docstatus"), 2)
		self.assertEqual(self.ledger(), [("Drop-off", 5, 0), ("Drop-off", -5, 0)])

	def test_refuses_products_that_are_not_approved_or_not_theirs(self):
		waiting = self.make_product(self.consignor, approved=False)
		other = self.make_product(self.make_consignor())
		for product, message in ((waiting, "Only Approved products"), (other, "does not belong to this consignor")):
			with self.subTest(message), self.assertRaisesRegex(frappe.ValidationError, message):
				self.new_dropoff(1, product=product)

	def test_without_stock_posting_only_the_consignors_count_changes(self):
		self.set_settings(enable_stock_posting=0)
		doc = self.drop_off(5)
		self.assertFalse(doc.custom_stock_entry)
		self.assertStock(5, erpnext=0)


class TestSales(ConsignmentTestCase):
	def setUp(self):
		super().setUp()
		self.drop_off(5)

	def test_sale_credits_the_consignor(self):
		invoice = self.sale(2)
		self.assertStock(3)
		self.assertEqual(self.balance(), 24)
		self.assertEqual(self.ledger()[1:], [("Sale", -2, 24)])
		self.assertEqual(self.accounts(invoice.name)[self.cost], 24)

	def test_store_pays_for_its_own_discount(self):
		self.sale(1, rate=15)
		self.assertEqual(self.balance(), 12)

	def test_tax_is_not_shared(self):
		for included, share in ((0, 12), (1, 11.43)):  # 20 / 1.05 = 19.05 before tax
			with self.subTest(included=included):
				before = self.balance()
				self.sale(1, taxes=[{
					"charge_type": "On Net Total", "account_head": self.tax, "description": "GST", "rate": 5,
					"included_in_print_rate": included,
				}])  # fmt: skip
				self.assertEqual(flt(self.balance() - before, 2), share)

	def test_product_with_its_own_rate(self):
		product = self.make_product(self.consignor, consignor_rate=75)
		self.drop_off(1, product=product)
		self.sale(1, product=product)
		self.assertEqual(self.balance(), 15)

	def test_return_takes_back_what_the_sale_gave(self):
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

		invoice = self.sale(2)
		# A later change of the rate must not change what the return takes back.
		frappe.db.set_value("Store Consignor", self.consignor, "consignor_rate", 50)
		doc = make_sales_return(invoice.name)
		doc.items[0].qty = -1
		doc.insert()
		doc.submit()
		self.assertStock(4)
		self.assertEqual(self.balance(), 12)
		self.assertEqual(self.ledger()[1:], [("Sale", -2, 24), ("Sale Return", 1, -12)])

	def test_cancelling_a_sale_undoes_it(self):
		self.sale(2).cancel()
		self.assertStock(5)
		self.assertEqual(self.balance(), 0)
		self.assertEqual(self.ledger()[1:], [("Sale", -2, 24), ("Sale", 2, -24)])

	def test_closing_the_till_does_not_credit_a_sale_twice(self):
		from erpnext.accounts.doctype.pos_closing_entry.pos_closing_entry import make_closing_entry_from_opening

		frappe.db.set_single_value("POS Settings", "invoice_type", "POS Invoice")
		profile = frappe.get_doc(
			doctype="POS Profile", __newname="Consignment Test Till", company=COMPANY, customer=self.customer,
			currency="CAD", selling_price_list="Standard Selling", warehouse=self.store,
			write_off_account=self.cost, write_off_cost_center=frappe.db.get_value("Company", COMPANY, "cost_center"),
			account_for_change_amount=self.cash, payments=[{"mode_of_payment": "Cash", "default": 1}],
		).insert().name
		opening = frappe.get_doc(
			doctype="POS Opening Entry", company=COMPANY, pos_profile=profile, user=frappe.session.user,
			period_start_date=now(), posting_date=today(),
			balance_details=[{"mode_of_payment": "Cash", "opening_amount": 0}],
		).insert()
		opening.submit()
		sale = self.sale(
			2, doctype="POS Invoice", is_pos=1, pos_profile=profile, payments=[{"mode_of_payment": "Cash", "amount": 40}]
		)
		self.assertEqual(self.balance(), 24)

		closing = make_closing_entry_from_opening(opening)
		for row in closing.payment_reconciliation:
			row.closing_amount = row.expected_amount
		closing.insert()
		closing.submit()
		self.assertTrue(frappe.db.get_value("POS Invoice", sale.name, "consolidated_invoice"))
		self.assertEqual(self.balance(), 24)
		self.assertEqual(self.ledger()[1:], [("Sale", -2, 24)])
		self.assertStock(3)


class TestPayouts(ConsignmentTestCase):
	def setUp(self):
		super().setUp()
		self.dropoff = self.drop_off(5)
		self.invoice = self.sale(5)  # owed $60

	def credit(self):
		"""Store credit that the consignor can spend at the till."""
		from retail_store.store_credit import get_balance

		customer = frappe.db.get_value("Store Consignor", self.consignor, "customer")
		return flt(get_balance(customer, COMPANY)) if customer else 0

	def set_up_store_credit(self):
		"""Returns the account with what the store owes in store credit."""
		from retail_store.store_credit_setup import set_up_store_credit

		frappe.db.set_single_value(
			"Retail Store Settings", {"store_credit_mode_of_payment": None, "store_credit_offset_account": None}
		)
		return set_up_store_credit(COMPANY)["account"]

	def owed_on(self, account):
		rows = frappe.get_all("GL Entry", filters={"account": account, "is_cancelled": 0}, fields=["debit", "credit"])
		return flt(sum(row.credit - row.debit for row in rows), 2)

	def test_payout_by_bank_and_by_cash(self):
		for method, account, left in (("e-Transfer", self.bank, 40), ("Cash", self.cash, 20)):
			with self.subTest(method):
				doc = self.payout(20, method)
				self.assertEqual(frappe.db.get_value("Consignor Payout", doc.name, "status"), "Paid")
				self.assertEqual(self.balance(), left)
				self.assertEqual(self.ledger()[-1], ("Payout", 0, -20))
				self.assertEqual(self.accounts(doc.journal_entry), {self.clearing: 20, account: -20})

	def test_nothing_stays_owed_after_everything_sold_is_paid(self):
		doc = self.payout(60)
		self.assertEqual(self.balance(), 0)
		vouchers = (self.dropoff.custom_stock_entry, self.invoice.name, doc.journal_entry)
		self.assertNotIn(self.clearing, self.accounts(*vouchers))

	def test_refuses_more_than_owed_zero_and_negative(self):
		for amount in (60.01, 0, -5):
			with self.subTest(amount), self.assertRaisesRegex(frappe.ValidationError, "Payout refused"):
				self.payout(amount)
		self.assertEqual(self.balance(), 60)

	def test_cancelling_a_payout_undoes_it(self):
		doc = self.payout(60)
		doc.reload()
		doc.cancel()
		self.assertEqual(self.balance(), 60)
		self.assertEqual(self.ledger()[-2:], [("Payout", 0, -60), ("Payout", 0, 60)])
		self.assertEqual(frappe.db.get_value("Journal Entry", doc.journal_entry, "docstatus"), 2)

	def test_store_credit_gets_the_bonus(self):
		liability = self.set_up_store_credit()
		before = self.owed_on(liability)
		doc = self.payout(60, "Store Credit")
		self.assertEqual((self.balance(), self.credit()), (0, 66))
		self.assertEqual(self.owed_on(liability) - before, 66)
		self.assertEqual(self.accounts(doc.journal_entry), {self.cost: 6, self.clearing: -6})

		doc.reload()
		doc.cancel()
		self.assertEqual((self.balance(), self.credit()), (60, 0))
		self.assertEqual(self.owed_on(liability), before)

	def test_half_as_store_credit(self):
		self.set_up_store_credit()
		doc = self.payout(60, store_credit_percent=50)
		self.assertEqual((doc.money_amount, doc.store_credit_amount, doc.store_credit_bonus), (30, 30, 3))
		self.assertEqual((self.balance(), self.credit()), (0, 33))
		self.assertEqual(self.accounts(doc.journal_entry)[self.bank], -30)

	def test_batch_payout_pays_each_consignor(self):
		first = self.consignor
		self.consignor = self.make_consignor(payment_method="Cash")
		self.product = self.make_product(self.consignor)
		self.drop_off(1)
		self.sale(1)
		second = self.consignor

		batch = frappe.get_doc(
			doctype="Consignor Batch Payout", posting_date=today(),
			consignors=[{"consignor": first, "payout_amount": 60}, {"consignor": second, "payout_amount": 12}],
		).insert()
		batch.submit()
		self.assertEqual((batch.total_consignors, batch.total_payout_amount), (2, 72))
		self.assertEqual((self.balance(first), self.balance(second)), (0, 0))
		methods = frappe.get_all(
			"Consignor Payout", filters={"batch_payout": batch.name, "docstatus": 1}, fields=["consignor", "payment_method"]
		)
		self.assertEqual({row.consignor: row.payment_method for row in methods}, {first: "e-Transfer", second: "Cash"})

		batch.reload()
		batch.cancel()
		self.assertEqual((self.balance(first), self.balance(second)), (60, 12))
