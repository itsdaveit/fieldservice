# Copyright (c) 2026, itsdave GmbH and contributors
# For license information, please see license.txt

import unittest

import frappe

from fieldservice.discounts import (
	apply_work_discount,
	build_discount_note,
	check_work_discount,
	get_work_discount,
	normalize_work_discount,
)

FULL = "_Test Discount Full"
HALF = "_Test Discount Half"
OFF = "_Test Discount Off"


def make_reason(title, percentage, enabled=1, print_text=None):
	if frappe.db.exists("Service Report Discount Reason", title):
		frappe.delete_doc("Service Report Discount Reason", title, force=1)
	return frappe.get_doc(
		{
			"doctype": "Service Report Discount Reason",
			"title": title,
			"default_percentage": percentage,
			"enabled": enabled,
			"print_text": print_text,
		}
	).insert(ignore_permissions=True)


def work_row(idx=1, **kwargs):
	return frappe._dict(idx=idx, name=f"row{idx}", **kwargs)


class TestServiceReportDiscountReason(unittest.TestCase):
	def setUp(self):
		frappe.db.savepoint("discount_test")
		make_reason(FULL, 100, print_text="Included in the contract")
		make_reason(HALF, 50)
		make_reason(OFF, 100, enabled=0)

	def tearDown(self):
		frappe.db.rollback(save_point="discount_test")

	def test_reason_percentage_range(self):
		for value in (0, 120):
			with self.assertRaises(frappe.ValidationError):
				make_reason("_Test Discount Invalid", value)

	def test_normalize_takes_default_percentage(self):
		doc = frappe._dict(work=[work_row(discount=1, discount_reason=HALF, discount_percentage=0)])
		normalize_work_discount(doc)
		self.assertEqual(doc.work[0].discount_percentage, 50)
		self.assertTrue(doc.work[0].discount_note)

	def test_normalize_keeps_own_percentage(self):
		doc = frappe._dict(work=[work_row(discount=1, discount_reason=HALF, discount_percentage=30)])
		normalize_work_discount(doc)
		self.assertEqual(doc.work[0].discount_percentage, 30)

	def test_normalize_clears_fields_without_discount(self):
		row = work_row(discount=0, discount_reason=FULL, discount_percentage=100, discount_remark="x", discount_note="y")
		normalize_work_discount(frappe._dict(work=[row]))
		self.assertEqual((row.discount_percentage, row.discount_reason, row.discount_remark, row.discount_note), (0, None, None, None))

	def test_note_uses_print_text_and_remark(self):
		full = build_discount_note(work_row(discount=1, discount_reason=FULL, discount_percentage=100, discount_remark="March"))
		half = build_discount_note(work_row(discount=1, discount_reason=HALF, discount_percentage=50))
		self.assertTrue(full.endswith(": Included in the contract - March"))
		self.assertTrue(half.endswith(": " + HALF))
		self.assertIn("50", half)
		self.assertNotEqual(full.split(":")[0], half.split(":")[0])

	def test_check_requires_valid_reason_and_percentage(self):
		doc = frappe._dict(
			work=[
				work_row(1, discount=1, discount_reason=None, discount_percentage=100),
				work_row(2, discount=1, discount_reason=OFF, discount_percentage=100),
				work_row(3, discount=1, discount_reason=HALF, discount_percentage=150),
				work_row(4, discount=1, discount_reason=HALF, discount_percentage=50),
				work_row(5, discount=0),
			]
		)
		errors = check_work_discount(doc)
		self.assertEqual(len(errors), 3)

	def test_apply_full_discount_on_delivery_note_item(self):
		wp = work_row(discount=1, discount_reason=FULL, discount_percentage=100, discount_note="Free: contract")
		dn_item = frappe._dict(item_code=None, description="Work", ignore_surcharges=0)
		apply_work_discount(dn_item, wp)
		self.assertEqual(dn_item.discount_percentage, 100)
		self.assertEqual(dn_item.service_report_discount_reason, FULL)
		self.assertEqual(dn_item.ignore_surcharges, 1)
		self.assertEqual(dn_item.description, "Work<br><b>Free: contract</b>")
		self.assertIsNone(dn_item.get("rate"))

	def test_apply_partial_discount_keeps_surcharges(self):
		wp = work_row(discount=1, discount_reason=HALF, discount_percentage=50, discount_note="Discount 50 %")
		dn_item = frappe._dict(item_code=None, description="Work", ignore_surcharges=0)
		apply_work_discount(dn_item, wp)
		self.assertEqual(dn_item.discount_percentage, 50)
		self.assertEqual(dn_item.ignore_surcharges, 0)

	def test_no_discount_leaves_item_untouched(self):
		dn_item = frappe._dict(item_code=None, description="Work", ignore_surcharges=0)
		apply_work_discount(dn_item, work_row(discount=0))
		self.assertEqual(dn_item, frappe._dict(item_code=None, description="Work", ignore_surcharges=0))
		self.assertEqual(get_work_discount(None), 0)
