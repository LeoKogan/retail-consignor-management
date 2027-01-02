"""Offline tests: cancelling fees and payouts reverses only what they posted."""

import importlib
import sys
import types
from unittest import mock

from test_offline import Doc, OfflineTest


class CancellationReversalTests(OfflineTest):
	def setUp(self):
		super().setUp()
		self.Fee = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_fee.consignor_fee"
		).ConsignorFee
		self.Payout = importlib.import_module(
			"retail_consignor_management.retail_consignor_management.doctype.consignor_payout.consignor_payout"
		).ConsignorPayout
		self.consignor = self.s.add(
			"Store Consignor", name="CONS-1", brand_name="Fern", email_id="fern@example.com",
			customer="Fern Customer", account_balance=100, store_credit=0,
		)
		self.other = self.s.add("Store Consignor", name="CONS-2", account_balance=500)
		settings = types.SimpleNamespace(enable_store_credit=1, store_credit_bonus_percent=10)
		self.f.get_single = lambda dt: settings

		def add_credit(customer, amount, company=None, **values):
			return self.s.add(
				"Store Credit Entry", customer=customer, amount=amount, docstatus=1,
				entry_type="Added" if amount > 0 else "Removed", company="C", **values,
			).name

		retail = types.ModuleType("retail_store")
		retail.store_credit = types.SimpleNamespace(add_credit=add_credit)
		patcher = mock.patch.dict(sys.modules, {"retail_store": retail})
		patcher.start()
		self.addCleanup(patcher.stop)
		self.errors = mock.Mock()
		self.f.log_error = self.errors

	def tearDown(self):
		self.errors.assert_not_called()
		super().tearDown()

	def bind(self, doc, cls, methods):
		for name in methods:
			object.__setattr__(doc, name, types.MethodType(getattr(cls, name), doc))
		return doc

	def fee(self, submitted=False, **values):
		data = dict(
			consignor="CONS-1", fee_type="Other", posting_date="2026-12-01", gst_percent=0,
			items=[{"description": "Label printing", "qty": 1, "rate": 30}],
			docstatus=1 if submitted else 0,
		)
		data.update(values)
		doc = self.s.add("Consignor Fee", **data)
		self.bind(doc, self.Fee, ("set_totals", "create_ledger_entry", "get_description"))
		self.Fee.validate(doc)
		if not submitted:
			doc.docstatus = 1
			self.Fee.on_submit(doc)
		return doc

	def payout(self, historical=False, **values):
		data = dict(
			consignor="CONS-1", payout_amount=30, payment_method="Cheque",
			payout_date="2026-12-01", docstatus=1 if historical else 0,
		)
		data.update(values)
		doc = self.s.add("Consignor Payout", **data)
		self.bind(doc, self.Payout, ("calculate_store_credit", "create_ledger_entry"))
		self.Payout.validate(doc)
		if not historical:
			doc.docstatus = 1
			self.Payout.on_submit(doc)
		return doc

	def ledger(self, doc):
		return self.s.find("Consignor Ledger Entry", {"reference_doctype": doc.doctype, "reference_name": doc.name})

	def add_posting(self, doc, amount, entry_type="Fee", consignor="CONS-1"):
		self.consignor_for(consignor).account_balance += amount
		self.stock.create_ledger_entry(
			consignor=consignor, entry_type=entry_type, amount=amount,
			reference_doctype=doc.doctype, reference_name=doc.name, remarks="Imported posting",
		)

	def consignor_for(self, name):
		return self.s.find("Store Consignor", name)[0]

	def credit(self):
		return sum(e.amount for e in self.s.find("Store Credit Entry"))

	def test_fee_submit_and_cancel_restores_balance(self):
		fee = self.fee(gst_percent=5)
		self.assertEqual(self.consignor.account_balance, 68.5)
		self.Fee.on_cancel(fee)
		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual([e.amount for e in self.ledger(fee)], [-31.5, 31.5])
		self.assertTrue(self.ledger(fee)[1].remarks.startswith("Cancelled:"))

	def test_historical_fee_without_ledger_cancels_without_changing_balance(self):
		historical = self.fee(submitted=True, name="HIST-FEE-1")
		other = self.fee()  # An unrelated posted fee must not be reversed.
		# Another doctype with the same name must not be reversed either.
		self.s.add("Consignor Ledger Entry", consignor="CONS-1", entry_type="Payout", amount=-10,
		           reference_doctype="Consignor Payout", reference_name=historical.name)
		before = len(self.s.find("Consignor Ledger Entry"))

		self.Fee.on_cancel(historical)
		self.Fee.on_cancel(historical)

		self.assertEqual(self.consignor.account_balance, 70)
		self.assertEqual(len(self.s.find("Consignor Ledger Entry")), before)
		self.assertEqual([e.amount for e in self.ledger(other)], [-30])

	def test_fee_cancel_twice_is_safe(self):
		fee = self.fee()
		self.Fee.on_cancel(fee)
		self.Fee.on_cancel(fee)
		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual([e.amount for e in self.ledger(fee)], [-30, 30])

	def test_partial_fee_posting_reverses_only_the_remaining_amount(self):
		fee = self.fee(submitted=True)
		self.add_posting(fee, -20)
		self.add_posting(fee, 5)
		self.add_posting(fee, -7, consignor="CONS-2")
		self.Fee.on_cancel(fee)
		self.Fee.on_cancel(fee)
		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual(self.other.account_balance, 500)
		self.assertEqual([(e.consignor, e.amount) for e in self.ledger(fee)[3:]], [("CONS-1", 15), ("CONS-2", 7)])

	def test_fee_reversal_uses_posted_amount_when_document_differs(self):
		fee = self.fee()
		fee.total_amount = 90
		self.Fee.on_cancel(fee)
		self.assertEqual(self.consignor.account_balance, 100)

	def test_payout_submit_and_cancel_twice_restores_once(self):
		payout = self.payout()
		self.assertEqual(self.consignor.account_balance, 70)
		self.Payout.on_cancel(payout)
		self.Payout.on_cancel(payout)
		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual([e.amount for e in self.ledger(payout)], [-30, 30])
		self.assertEqual(payout.status, "Cancelled")

	def test_historical_payout_without_ledger_changes_neither_balance(self):
		payout = self.payout(historical=True)
		credit = self.payout(historical=True, payment_method="Store Credit")
		self.Payout.on_cancel(payout)
		self.Payout.on_cancel(credit)
		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual(self.s.find("Consignor Ledger Entry"), [])
		self.assertEqual(self.s.find("Store Credit Entry"), [])

	def test_store_credit_payout_cancel_twice_takes_credit_back_once(self):
		payout = self.payout(payment_method="Store Credit")
		self.assertEqual(self.credit(), 33)
		self.Payout.on_cancel(payout)
		self.Payout.on_cancel(payout)
		self.assertEqual(self.credit(), 0)
		self.assertEqual(self.consignor.account_balance, 100)

	def test_partial_split_payout_reverses_only_recorded_part(self):
		payout = self.payout(payout_amount=50, store_credit_percent=40)
		# Simulate an import that kept only the money part of the payout.
		rows = self.s.rows["Consignor Ledger Entry"]
		for row in list(rows):
			if row.reference_name == payout.name and row.entry_type == "Store Credit":
				rows.remove(row)
		self.consignor.account_balance += 20

		self.Payout.on_cancel(payout)
		self.Payout.on_cancel(payout)

		self.assertEqual(self.consignor.account_balance, 100)
		self.assertEqual([(e.entry_type, e.amount) for e in self.ledger(payout)], [("Payout", -30), ("Payout", 30)])
		self.assertEqual(self.credit(), 22)

	def test_fee_cancellation_cancels_linked_journal_once(self):
		journal = self.s.add("Journal Entry", name="JV-1", docstatus=1)
		fee = self.fee()
		fee.journal_entry = journal.name
		with mock.patch.object(Doc, "cancel", autospec=True, side_effect=lambda doc: setattr(doc, "docstatus", 2)) as cancel:
			self.Fee.on_cancel(fee)
			self.Fee.on_cancel(fee)
		self.assertEqual(journal.docstatus, 2)
		self.assertEqual(cancel.call_count, 1)
