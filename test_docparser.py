import unittest

from docparser import DocParser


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
