# Copyright (c) 2026, itsdave GmbH and contributors
# For license information, please see license.txt

import unittest

import frappe

from fieldservice.api import apply_tax_template


class TestApplyTaxTemplate(unittest.TestCase):
	def setUp(self):
		frappe.db.savepoint("tax_template_test")
		self.company = frappe.db.get_value("Company", {}, "name")
		self.accounts = frappe.get_all(
			"Account", {"company": self.company, "account_type": "Tax", "is_group": 0}, pluck="name", limit=3
		)
		if len(self.accounts) < 3:
			self.skipTest("Needs a company with three tax accounts")
		self.template = frappe.get_doc(
			{
				"doctype": "Sales Taxes and Charges Template",
				"title": frappe.generate_hash(length=8),
				"company": self.company,
				"taxes": [self.row(self.accounts[0], 19)],
			}
		).insert(ignore_permissions=True)

	def tearDown(self):
		frappe.db.rollback(save_point="tax_template_test")

	def row(self, account, rate, **kwargs):
		return {
			"charge_type": "On Net Total",
			"account_head": account,
			"rate": rate,
			"description": account,
			**kwargs,
		}

	def note(self, taxes=(), item_tax_rate=None, template=True):
		return frappe.get_doc(
			{
				"doctype": "Delivery Note",
				"company": self.company,
				"taxes_and_charges": self.template.name if template else None,
				"items": [{"item_code": "X", "item_tax_rate": frappe.as_json(item_tax_rate or {})}],
				"taxes": list(taxes),
			}
		)

	def rows(self, doc):
		return [(row.account_head, row.rate) for row in doc.taxes]

	def test_empty_table_is_filled(self):
		doc = self.note()
		self.assertTrue(apply_tax_template(doc))
		self.assertEqual(self.rows(doc), [(self.accounts[0], 19)])

	def test_rows_of_item_templates_are_replaced(self):
		doc = self.note([self.row(self.accounts[0], 0, set_by_item_tax_template=1)], {self.accounts[0]: 19})
		self.assertTrue(apply_tax_template(doc))
		self.assertEqual(self.rows(doc), [(self.accounts[0], 19)])

	def test_further_accounts_of_item_templates_stay(self):
		doc = self.note([self.row(self.accounts[1], 0, set_by_item_tax_template=1)], {self.accounts[1]: 7})
		before = frappe.db.get_single_value("Accounts Settings", "add_taxes_from_item_tax_template")
		frappe.db.set_single_value("Accounts Settings", "add_taxes_from_item_tax_template", 1)
		self.addCleanup(
			frappe.db.set_single_value, "Accounts Settings", "add_taxes_from_item_tax_template", before
		)
		self.assertTrue(apply_tax_template(doc))
		self.assertEqual(self.rows(doc), [(self.accounts[0], 19), (self.accounts[1], 0)])

	def test_shipping_row_stays(self):
		shipping = self.row(self.accounts[2], 0, charge_type="Actual", tax_amount=0)
		doc = self.note([shipping])
		self.assertTrue(apply_tax_template(doc))
		self.assertEqual(self.rows(doc), [(self.accounts[2], 0), (self.accounts[0], 19)])

	def test_applied_template_is_left_alone(self):
		doc = self.note([self.row(self.accounts[0], 19)])
		self.assertFalse(apply_tax_template(doc))
		self.assertEqual(self.rows(doc), [(self.accounts[0], 19)])

	def test_without_template(self):
		doc = self.note(template=False)
		self.assertFalse(apply_tax_template(doc))
		self.assertEqual(doc.taxes, [])
