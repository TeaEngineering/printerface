import unittest

from docparser import DocParser


def put(lines, row, col, text):
	for i, part in enumerate(text.split('\n')):
		line = lines[row + i]
		lines[row + i] = line[:col] + part + line[col + len(part):]


def make_quotation(number='366909', acc='BRA132', net='+547.68', gross='+657.21'):
	"""A synthetic quotation print, laid out as the stock system prints one: the stationery area is 48 lines of
	masked text, then a page of 48 lines. Unlike an invoice its number is on the second line below the date, the
	descriptions start at column 18, amounts have a + and the only totals are one line at the bottom."""
	lines = [' ' * 130 for _ in range(96)]
	put(lines, 48, 0, 'QUOTATION')
	put(lines, 48, 54, 'ACME WINES LTD')
	put(lines, 48, 95, '01/01/27')
	put(lines, 50, 101, '1')
	put(lines, 52, 99, '3/')
	put(lines, 53, 97, number)
	put(lines, 56, 12, 'ANN EXAMPLE\n1 HIGH STREET\nLONDON')
	put(lines, 56, 66, 'ANN EXAMPLE\n2 LOW ROAD\nLEEDS')
	put(lines, 63, 84, 'MUST BE DELIVERED BY')
	put(lines, 64, 0, acc)
	put(lines, 64, 21, '%s 31/12/26 99 PRIVATE CLIENT' % number)
	put(lines, 67, 0, 'B0321026\nB0308206')
	put(lines, 67, 18, 'BAUCHET Origine Brut        NV\nDRAPPIER Carte D\'Or')
	put(lines, 67, 58, '24\n6')
	put(lines, 67, 67, '22.82\n10.00')
	put(lines, 67, 75, 'BOTT\nBOTT')
	put(lines, 67, 94, '+547.68\n+60.00')
	put(lines, 67, 104, '1\n1')
	put(lines, 89, 6, 'TOTAL INCLUSIVE OF VAT AT')
	put(lines, 90, 6, 'CURRENT RATE IS')
	put(lines, 90, 27, gross)
	put(lines, 90, 79, 'NET TOTAL')
	put(lines, 90, 94, net)
	return '\r\n'.join(lines) + '\r\n'


class TestQuotation(unittest.TestCase):
	def parse(self, **kw):
		plain = make_quotation(**kw).replace('\r\n', '\n')
		fields, data = DocParser().parse(dict(templ='quotation', plain=plain))
		return data

	def test_header_addresses_and_references(self):
		data = self.parse()
		self.assertEqual(['BRA132'], list(data))
		(page,) = data['BRA132']
		self.assertEqual('QUOTATION', page['doctype'])
		self.assertEqual(('01/01/27', '1'), (page['date'], page['page']))
		self.assertEqual('366909', page['doc_num'])                       # not the '3/' on the line above
		self.assertEqual('366909', page['ourref'])
		self.assertEqual(('31/12/26', 'PRIVATE CLIENT'), (page['ord_date'], page['salesperson']))
		self.assertEqual('ANN EXAMPLE\n1 HIGH STREET\nLONDON\n\n\n', page['addr_invoice'])
		self.assertEqual('ANN EXAMPLE\n2 LOW ROAD\nLEEDS\n\n\n', page['addr_delivery'])
		self.assertEqual('MUST BE DELIVERED BY', page['instructions'].strip())

	def test_product_lines_keep_their_first_letter_and_lose_the_plus(self):
		(page,) = self.parse()['BRA132']
		self.assertEqual(['B0321026', 'B0308206'], page['prod_code'].split('\n')[:2])
		self.assertEqual(['BAUCHET Origine Brut        NV', "DRAPPIER Carte D'Or"], page['prod_desc'].split('\n')[:2])
		self.assertEqual(['24', '6'], page['prod_qty'].split('\n')[:2])
		self.assertEqual(['22.82', '10.00'], page['prod_price'].split('\n')[:2])
		self.assertEqual(['BOTT', 'BOTT'], page['prod_unit'].split('\n')[:2])
		self.assertEqual(['547.68', '60.00'], page['prod_net'].split('\n')[:2])

	def test_the_vat_is_the_difference_of_the_two_totals(self):
		(page,) = self.parse()['BRA132']
		self.assertEqual(('547.68', '109.53', '657.21'), (page['tot_net'], page['tot_vat'], page['tot_due']))
		(page,) = self.parse(net='+0.10', gross='+0.12')['BRA132']
		self.assertEqual('0.02', page['tot_vat'])

	def test_totals_that_are_missing_or_not_numbers_leave_the_vat_blank(self):
		(page,) = self.parse(net='', gross='')['BRA132']
		self.assertEqual(('', '', ''), (page['tot_net'], page['tot_vat'], page['tot_due']))
		(page,) = self.parse(net='+12.00', gross='TBA')['BRA132']
		self.assertEqual('', page['tot_vat'])


def page(summary=False, rows=12):
	lines = [''] * rows
	lines[2] = ' ' * 40 + 'STOCK TO BE PICKED' + ('  (SUMMARY)' if summary else '')
	return '\n'.join(lines) + '\n\f'


class TestPicklist(unittest.TestCase):
	def parse(self, plain):
		return DocParser().parse(dict(templ='picklist', plain=plain))[1]

	def test_summary_pages_are_skipped(self):
		self.assertEqual(2, len(self.parse(page() + page() + page(summary=True))['all']))

	def test_a_form_feed_with_less_than_a_page_after_it_is_not_a_page(self):
		# a stray form feed in the last couple of lines used to raise IndexError
		self.assertEqual(1, len(self.parse(page() + '\n\f')['all']))


if __name__ == '__main__':
	unittest.main()
