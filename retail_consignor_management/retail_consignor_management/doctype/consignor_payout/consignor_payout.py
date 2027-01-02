
import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import flt

from retail_consignor_management.accounting import cancel_entry, record_payout
from retail_consignor_management.retail_consignor_management.doctype.consignor_fee.consignor_fee import (
    get_fees_since_last_payout,
)
from retail_consignor_management.stock import create_ledger_entry, reverse_balance_postings
from retail_consignor_management.store_credit import (
    add_payout,
    get_credit_part,
    get_money_part,
    get_split,
    set_choice,
    take_back_payout,
)


def validate_payout_allowed(consignor, amount, already_in_batch=0):
    """Refuse a payout that is not real money owed to the consignor (issue #40).

    A payout must be more than $0 and no more than what the consignor is owed now.
    Before this check, a payout of -$19.20 to a disabled consignor whose balance was -$19.20
    passed the "balance can't go below 0" check on submit and reset the balance to $0.
    That was a silent write-off. Nothing is ever written off automatically: a negative balance
    stays on the account until the accountant settles it by hand.

    A disabled consignor, or one who has left (Ended or Terminated), can still get a final
    payout of a positive balance. The amount rules alone prevent a negative balance from
    being cleared by a payout.

    already_in_batch: amounts of earlier rows of the same batch for this consignor, so two
    hand-added rows together can't pay more than the balance.
    """
    amount = flt(amount, 2)
    record = frappe.db.get_value(
        "Store Consignor", consignor,
        ["brand_name", "account_balance"],
        as_dict=True,
    ) if consignor else None
    if not record:
        frappe.throw(_("Choose a consignor for the payout."))
    name = record.brand_name or consignor

    if amount <= 0:
        frappe.throw(_("Payout refused: the payout amount for {0} is {1}. A payout must be more than $0. A negative balance is never cleared by a payout.").format(name, money(amount)))

    balance = flt(record.account_balance, 2)
    available = flt(balance - flt(already_in_batch), 2)
    # Historical backfills import payouts already made, which can exceed the recorded balance
    # (for example, GST or differences between old reports). Only those imports skip this limit.
    if amount > available and not frappe.flags.get("consignor_backfill"):
        frappe.throw(_("Payout refused: {0} is owed {1}, but the payout is {2}. A payout can't be more than the balance.").format(name, money(available), money(amount)))


def money(amount):
    """-$19.20 rather than $-19.20."""
    amount = flt(amount, 2)
    return ("-$" if amount < 0 else "$") + f"{abs(amount):.2f}"


class ConsignorPayout(Document):
    def validate(self):
        # Checked on every save and again on submit, for single payouts and for the payouts a batch creates.
        validate_payout_allowed(self.consignor, self.payout_amount)
        set_choice(self)
        self.calculate_store_credit()
        self.fees_deducted = get_fees_since_last_payout(self.consignor, self.name)
        self.amount_before_fees = flt(flt(self.payout_amount) + self.fees_deducted, 2)

    def calculate_store_credit(self):
        """Calculate store credit bonus if applicable."""
        settings = frappe.get_single("Consignor Settings")
        if self.store_credit_percent and not settings.enable_store_credit:
            frappe.throw(_("Store credit payouts are not enabled in Consignor Settings"))

        self.store_credit_amount, self.store_credit_bonus = get_split(
            self.payout_amount, self.store_credit_percent, settings.store_credit_bonus_percent
        )
        self.money_amount = get_money_part(self)
        self.total_credit_applied = flt(self.store_credit_amount + self.store_credit_bonus, 2)

    def on_submit(self):
        """Process the payout and update consignor balance."""
        self.status = "Pending"

        # Deduct from consignor account balance
        consignor = frappe.get_doc("Store Consignor", self.consignor)
        new_balance = flt(consignor.account_balance) - flt(self.payout_amount)

        # Last line of defence: a payout must be positive, so it can never raise a negative balance towards 0.
        # Historical backfills may take the recorded balance below 0; zero and negative payouts stay refused.
        if flt(self.payout_amount) <= 0 or (new_balance < 0 and not frappe.flags.get("consignor_backfill")):
            frappe.throw(_("Insufficient balance. Consignor has ${0} but payout is ${1}").format(
                consignor.account_balance, self.payout_amount
            ))

        frappe.db.set_value("Store Consignor", self.consignor, "account_balance", new_balance)

        if get_credit_part(self) > 0:
            add_payout(self)

        # Create ledger entry
        self.create_ledger_entry()
        record_payout(self)

        self.status = "Paid"
        frappe.db.set_value("Consignor Payout", self.name, "status", "Paid")

    def create_ledger_entry(self, cancelled=False):
        """Record the payout, or its cancellation, in the consignor's ledger. Each part has its own line."""
        credit, money = get_credit_part(self), get_money_part(self)
        parts = []
        if money or not credit:
            parts.append(("Payout", money, f"Payout via {self.payment_method}"))
        if credit:
            parts.append(("Store Credit", credit, f"Payout via Store Credit (plus ${flt(self.store_credit_bonus):.2f} bonus)"))
        for entry_type, amount, remarks in parts:
            create_ledger_entry(
                consignor=self.consignor,
                entry_type=entry_type,
                amount=amount if cancelled else -amount,
                reference_doctype=self.doctype,
                reference_name=self.name,
                remarks=f"Cancelled: {remarks}" if cancelled else remarks,
                posting_date=None if cancelled else self.payout_date,
            )

    def on_cancel(self):
        """Reverse only the payout amounts recorded in the consignor ledger."""
        def remarks(entry_type):
            if entry_type == "Store Credit":
                return f"Cancelled: Payout via Store Credit (plus ${flt(self.store_credit_bonus):.2f} bonus)"
            return f"Cancelled: Payout via {self.payment_method}"

        # Keep the money and store credit parts on separate lines.
        reversed_rows = reverse_balance_postings(self, remarks, separate_types=True)
        credit_restored = flt(sum(r["amount"] for r in reversed_rows if r["entry_type"] == "Store Credit"), 2)
        credit = get_credit_part(self)
        if credit > 0 and credit_restored > 0:
            # Store credit includes its bonus. Take back only the share that was still posted.
            if credit_restored == credit:
                take_back_payout(self)
            else:
                take_back_payout(self, amount=flt(flt(self.total_credit_applied) * credit_restored / credit, 2))

        cancel_entry(self)

        self.status = "Cancelled"
        frappe.db.set_value("Consignor Payout", self.name, "status", "Cancelled")


@frappe.whitelist()
def download_payment_file(names, kind):
	"""Old export entry point, kept for compatibility. It now builds the file with the payout export formats."""
	from retail_consignor_management import payout_export

	payout_export.require_system_manager()
	if kind not in payout_export.LEGACY_KINDS:
		frappe.throw("Unknown file type.")
	names = payout_export._names(names)
	filename, content = payout_export.build_export(
		names, payout_export.LEGACY_KINDS[kind], confirm=True, strict_methods=True
	)
	if hasattr(frappe.db, "commit"):
		frappe.db.commit()
	payout_export._download(filename, content)
